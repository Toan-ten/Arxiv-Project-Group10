"""Xác minh bàn giao cohort: corpus local, archive Drive và manifest khớp nhau."""

from __future__ import annotations

import json

from src.m1.archive.inventory import audit_cohort_archive_payload
from src.m1.runtime.cohort import cohort_pairs
from src.m1.runtime.cohort_runner import FastProductionRunner
from src.m1.storage.safe_io import _inspect_path, _read_bytes_safely


def verify_cohort_handoff(
    runner: FastProductionRunner,
    number: int,
    *,
    inspect_members: bool = True,
) -> dict:
    """Kiểm chứng archive cohort đáp ứng đầy đủ điều kiện bàn giao cuối M1.

    Yêu cầu:
    1. Tệp `.tar.gz` tồn tại và là tệp thông thường.
    2. Sidecar `.sha256` tồn tại và khớp SHA-256 của archive.
    3. Sidecar `.manifest.json` tồn tại và khớp SHA-256.
    4. `archive_state` là `m1_handoff_verified` hoặc `handoff_verified`.
    5. `included_count` bằng đủ số bài của cohort (100 bài).
    6. Khi `inspect_members=True`:
       - Mọi entry trong tar đều an toàn (không đường dẫn tuyệt đối, không `../`, không symlink/device).
       - Mọi thư mục cấp cao nhất khớp đúng thư mục bài của cohort, không có ID ngoài phạm vi.
       - Kiểm chứng `manifest.json` của từng bài trong archive:
         - Bài tìm thấy phải có `status` thuộc `complete`/`complete_with_no_tex`/`complete_with_withdrawn`,
           `version_status` là `resolved`, `metadata_status` là `complete`, `references_status` là `complete`.
         - Bài `not_found` phải có `status` là `not_found`.
    """
    pairs = cohort_pairs(number)
    archive_path = runner.archives_dir / f"cohort_{number:04d}_corpus.tar.gz"
    sha_file = archive_path.with_name(archive_path.name + ".sha256")
    manifest_file = archive_path.with_name(f"cohort_{number:04d}_corpus.manifest.json")

    try:
        is_l, _, is_f = _inspect_path(archive_path)
        if is_l or not is_f:
            raise ValueError(f"Handoff archive not found or invalid: {archive_path}")
    except (FileNotFoundError, OSError) as e:
        raise ValueError(f"Handoff archive not found or invalid: {e}") from e

    actual_sha = runner._compute_sha256(archive_path)

    try:
        is_l_sha, _, is_f_sha = _inspect_path(sha_file)
        if is_l_sha or not is_f_sha:
            raise ValueError(f"Missing checksum sidecar file: {sha_file}")
    except (FileNotFoundError, OSError) as e:
        raise ValueError(f"Missing checksum sidecar file: {e}") from e
    expected_sha = _read_bytes_safely(sha_file).decode("utf-8").strip().split()[0]
    if expected_sha != actual_sha:
        raise ValueError(f"Checksum mismatch: expected {expected_sha}, got {actual_sha}")

    try:
        is_l_mf, _, is_f_mf = _inspect_path(manifest_file)
        if is_l_mf or not is_f_mf:
            raise ValueError(f"Missing accounting manifest: {manifest_file}")
    except (FileNotFoundError, OSError) as e:
        raise ValueError(f"Missing accounting manifest: {e}") from e
    m_payload = json.loads(_read_bytes_safely(manifest_file).decode("utf-8"))

    manifest_cohort = m_payload.get("cohort_number") if "cohort_number" in m_payload else m_payload.get("cohort_id")
    if manifest_cohort is not None and manifest_cohort != number:
        raise ValueError(f"Cohort number mismatch in manifest: expected {number}, got {manifest_cohort}")

    if m_payload.get("archive_sha256") != actual_sha:
        raise ValueError(f"Accounting manifest sha256 mismatch: {m_payload.get('archive_sha256')} vs {actual_sha}")
    if m_payload.get("archive_state") not in {"m1_handoff_verified", "handoff_verified"}:
        raise ValueError(
            f"Cohort {number} archive_state is '{m_payload.get('archive_state')}', expected 'm1_handoff_verified'"
        )
    if m_payload.get("included_count") != len(pairs):
        raise ValueError(f"Cohort {number} included_count is {m_payload.get('included_count')}, expected {len(pairs)}")

    inspected_count = 0
    if inspect_members:
        audit_res = audit_cohort_archive_payload(archive_path, number, require_full=True)
        inspected_count = audit_res["inspected_papers"]
    bbl_artifact_check = runner._validate_bbl_artifact_archive(
        number, m_payload.get("bbl_artifact_archive"), restore=False,
    )
    bbl_policy_state = runner._cohort_bbl_policy_state(number)
    recorded_bbl_state = m_payload.get("bbl_policy_state")
    if recorded_bbl_state == "complete" and bbl_policy_state != "complete":
        raise ValueError(
            f"BBL policy was recorded complete but currently audits as {bbl_policy_state}"
        )

    return {
        "cohort_number": number,
        "archive_path": str(archive_path),
        "archive_sha256": actual_sha,
        "archive_state": m_payload["archive_state"],
        "included_count": m_payload["included_count"],
        "expected_count": len(pairs),
        "verified": True,
        "inspected_papers": inspected_count,
        "bbl_policy_state": bbl_policy_state,
        "bbl_artifact_archive": bbl_artifact_check,
    }
