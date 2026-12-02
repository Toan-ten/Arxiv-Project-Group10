"""Kiểm định M1 chỉ đọc và sinh bảng làm việc/chính thức tách biệt."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Callable

from src.m1.common import log_progress
from src.m1.runtime.cohort import cohort_pairs
from src.m1.runtime.cohort_runner import FastProductionRunner
from src.m1.storage.layout import DriveLayout
from src.m1.runtime.sessions import SessionBudget, finish_session_envelope, observe_stage
from src.m1.storage.corpus import _atomic_json
from src.m1.config import M1Config
from .arxiv import _kaggle_source_provenance_issue, _source_state_manifest
from .benchmark_summary import _member_benchmark_summary
from .checkpoint import (_member_writer_lock, _persist_selection, _read_json,
                         _record_session, _session_start, _write_json)
from .common import PHASE_SCHEMA_VERSION, M1PhaseError, build_member_selection
from .s2_evidence import (_cohort_s2_paths, _load_s2_manifest, _read_s2_paper,
                          _validate_s2_cohort)


VALIDATION_RULES_VERSION = "m1-validation-v2"
# Trạng thái source được chấp nhận là ngoại lệ có ghi chú (Q&A 23.2): lỗi đã
# thử lại dưới chính sách hiện hành và không thể sửa bằng thử lại thêm.
PERMANENT_SOURCE_FAILURES = {"http_error_404_unverified", "unsupported_source",
                             "size_limit", "unsafe_archive"}


def _code_commit() -> str | None:
    """Commit runtime (xem ``src.m1.runtime.provenance.runtime_commit``)."""
    from src.m1.runtime.provenance import runtime_commit
    return runtime_commit()


def _evidence_fingerprint(runner: FastProductionRunner, phase_root: Path, selection: dict) -> dict:
    """Gắn báo cáo với đúng checkpoint S2 và manifest archive đang có.

    Validation, normalization và official export cùng ghi giá trị này; export
    chính thức chỉ chạy khi hai giá trị trùng nhau, nên bảng công bố không thể
    đến từ một trạng thái khác với trạng thái đã được kiểm định.
    """
    import hashlib
    from .checkpoint import _sha256_file

    def digest(path: Path) -> str | None:
        return _sha256_file(path) if path.is_file() and not path.is_symlink() else None

    per_cohort = {}
    for cohort in selection["cohorts"]:
        _, checkpoint = _cohort_s2_paths(phase_root, cohort)
        manifest = runner.archives_dir / f"cohort_{cohort:04d}_corpus.manifest.json"
        per_cohort[str(cohort)] = {"s2_checkpoint_sha256": digest(checkpoint),
                                   "archive_manifest_sha256": digest(manifest)}
    payload = json.dumps({"selection": selection["fingerprint"], "cohorts": per_cohort},
                         sort_keys=True, separators=(",", ":")).encode()
    return {"sha256": hashlib.sha256(payload).hexdigest(), "cohorts": per_cohort}


def _source_exception(manifest: dict | None) -> dict | None:
    """Mô tả bài ``source_incomplete`` chỉ còn lỗi vĩnh viễn; ``None`` nếu còn thử được."""
    from src.m1.storage.corpus import SOURCE_EXTRACTION_POLICY, TERMINAL
    versions = (manifest or {}).get("versions") or {}
    failed = {name: record for name, record in versions.items() if record.get("status") not in TERMINAL}
    if not failed:
        return None
    for record in failed.values():
        status = record.get("status")
        if status in {"http_error", "http_error_404_unverified"}:
            if record.get("http_status") != 404:
                return None
        elif status in PERMANENT_SOURCE_FAILURES:
            if record.get("extraction_policy") != SOURCE_EXTRACTION_POLICY:
                return None
        else:
            return None
    return {name: {"status": record.get("status"), "http_status": record.get("http_status"),
                   "error": (record.get("error") or {}).get("message")}
            for name, record in sorted(failed.items())}


def _s2_checkpoint_sha256(phase_root: Path, cohort: int) -> str | None:
    from .checkpoint import _sha256_file
    _, checkpoint = _cohort_s2_paths(phase_root, cohort)
    return _sha256_file(checkpoint) if checkpoint.is_file() and not checkpoint.is_symlink() else None


def _paper_validation_row(runner: FastProductionRunner, member: str, aid: str,
                          s2: tuple[dict, dict] | None) -> dict:
    """Một dòng kiểm định; ``metadata_status`` là trạng thái sau hợp nhất S2.

    ``corpus_metadata_status`` giữ trạng thái ghi trong corpus (thường là
    ``partial`` vì pha S2 không ghi ngược) để đối chiếu.
    """
    from src.m1.s2 import integration as s2_integration
    source_status, manifest = _validate_source_paper(runner, member, aid)
    corpus_status, effective_status, missing = "missing", "missing", None
    try:
        meta = runner.store.read_metadata(member, aid)
        corpus_status = meta.get("status", "invalid")
        effective = s2_integration.effective_metadata(meta, s2[0] if s2 else None)
        effective_status, missing = effective["status"], effective["missing_fields"]
    except Exception:
        effective_status = "invalid" if corpus_status != "missing" else "missing"
    row = {
        "source_status": source_status,
        "metadata_status": effective_status,
        "corpus_metadata_status": corpus_status,
        "metadata_missing_fields": missing,
        "s2_metadata_status": s2[0].get("status") if s2 else "missing",
        "references_status": s2[1].get("status") if s2 else "missing",
        "version_count": len((manifest or {}).get("versions") or {}),
    }
    if source_status == "source_incomplete":
        row["source_exception"] = _source_exception(manifest)
    return row


def _status_counts(papers: dict) -> dict:
    counts: dict[str, dict[str, int]] = {}
    for row in papers.values():
        for field in ("source_status", "metadata_status", "s2_metadata_status", "references_status"):
            bucket = counts.setdefault(field, {})
            bucket[str(row.get(field))] = bucket.get(str(row.get(field)), 0) + 1
    return counts


def _validate_source_paper(runner: FastProductionRunner, mssv: str, arxiv_id: str):
    from src.m1.validation.paper import audit_paper_integrity
    try:
        integrity = audit_paper_integrity(runner.store, mssv, arxiv_id)
        manifest = runner.store.read_manifest(mssv, arxiv_id)
    except Exception:
        return "missing_or_invalid", None
    if integrity.has_integrity_failure:
        return "integrity_failure", manifest
    if manifest.get("discovery_status") == "not_found" and manifest.get("status") == "not_found":
        return ("not_found", manifest) if manifest.get("versions") == {} else ("integrity_failure", manifest)
    return ("found_source_complete", manifest) if integrity.is_source_complete else ("source_incomplete", manifest)


def _verify_source_archive(runner: FastProductionRunner, cohort: int) -> dict:
    """Kiểm chứng kiểm đếm archive cho pha kiểm định mà không đòi hỏi trạng thái bàn giao M1."""
    from src.m1.storage.safe_io import _inspect_path, _read_bytes_safely

    archive = runner.archives_dir / f"cohort_{cohort:04d}_corpus.tar.gz"
    manifest_path = archive.with_name(archive.name.replace(".tar.gz", ".manifest.json"))
    sidecar_path = archive.with_name(archive.name + ".sha256")
    for path in (archive, sidecar_path):
        is_link, _, is_file = _inspect_path(path)
        if is_link or not is_file:
            raise ValueError(f"Archive evidence is not a regular file for cohort {cohort}: {path.name}.")
    manifest = _read_json(manifest_path)
    actual_sha = runner._compute_sha256(archive)
    sidecar = _read_bytes_safely(sidecar_path).decode("utf-8").strip().split()
    if (not sidecar or sidecar[0] != actual_sha
            or manifest.get("archive_sha256") != actual_sha
            or manifest.get("cohort_number") != cohort):
        raise ValueError(f"Archive accounting/checksum mismatch for cohort {cohort}.")

    expected_ids = {aid for _member, aid in cohort_pairs(cohort)}
    included_ids = manifest.get("included_ids")
    if (not isinstance(included_ids, list)
            or any(not isinstance(aid, str) for aid in included_ids)
            or len(included_ids) != len(set(included_ids))
            or not set(included_ids).issubset(expected_ids)
            or manifest.get("included_count") != len(included_ids)):
        raise ValueError(f"Invalid included ID accounting for cohort {cohort}.")

    archive_state = manifest.get("archive_state")
    if archive_state not in {"source_verified", "checkpoint_partial", "m1_handoff_verified", "handoff_verified"}:
        raise ValueError(f"Unsupported archive state for cohort {cohort}: {archive_state!r}.")
    if archive_state in {"source_verified", "m1_handoff_verified", "handoff_verified"} and set(included_ids) != expected_ids:
        raise ValueError(f"Archive state {archive_state!r} requires all assigned IDs for cohort {cohort}.")

    artifact_check = runner._validate_bbl_artifact_archive(
        cohort, manifest.get("bbl_artifact_archive"), restore=False,
    )
    current_bbl_state = runner._cohort_bbl_policy_state(cohort)
    if manifest.get("bbl_policy_state") == "complete" and current_bbl_state != "complete":
        raise ValueError(f"BBL policy mismatch for cohort {cohort}: {current_bbl_state}.")
    return {
        "status": "verified", "verification_scope": "source_archive",
        "archive_state": archive_state, "archive_sha256": actual_sha,
        "included_count": len(included_ids), "expected_count": len(expected_ids),
        "bbl_artifact_archive": artifact_check,
    }


def run_m1_validation_member(mssv: str, *, drive_root: str | Path,
                             local_root: str | Path, cohort_limit: int | None = None,
                             config: M1Config | None = None,
                             runner_factory: Callable[..., FastProductionRunner] = FastProductionRunner) -> dict:
    """Kiểm tra checkpoint arXiv và S2 rồi ghi báo cáo mà không hợp nhất hay xuất bảng."""
    config = config or M1Config()
    budget_seconds = config.session_budget_seconds
    from src.m1.validation.cohort import audit_cohort_integrity
    selection = build_member_selection(mssv, cohort_limit)
    drive, local = Path(drive_root).expanduser().resolve(), Path(local_root).expanduser().resolve()
    runner = runner_factory(local_root=local, drive_root=drive)
    budget = SessionBudget(budget_seconds)
    session_id, envelope, started = _session_start(runner, selection, "validation", config)
    phase_root = _persist_selection(drive, selection)
    progress_path = runner.layout.validation_report(selection)
    progress_path.parent.mkdir(parents=True, exist_ok=True)
    saved_progress = {}
    if progress_path.exists() or progress_path.is_symlink():
        candidate = _read_json(progress_path)
        if (candidate.get("selection_fingerprint") == selection["fingerprint"]
                and candidate.get("rules_version") == VALIDATION_RULES_VERSION
                and candidate.get("status") in {"running", "interrupted", "budget_exhausted"}):
            saved_progress = candidate
    if not saved_progress:
        _write_json(progress_path, {
            "schema_version": PHASE_SCHEMA_VERSION, "stage": "validation", "status": "running",
            "rules_version": VALIDATION_RULES_VERSION,
            "mssv": mssv, "selection_fingerprint": selection["fingerprint"],
            "expected_id_count": selection["expected_count"], "papers": {}, "cohorts": {},
            "issues": [], "completed_cohorts": [], "next_cohort_index": 1,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })

    def validate():
        papers = dict(saved_progress.get("papers") or {})
        s2_by_id, cohorts = {}, dict(saved_progress.get("cohorts") or {})
        issues = list(saved_progress.get("issues") or [])
        completed_cohorts = list(saved_progress.get("completed_cohorts") or [])
        run_status = "completed"
        total_cohorts = len(selection["cohorts"])
        report_path = progress_path
        log_progress(f"[M1/kiểm định] Bắt đầu: {selection['expected_count']} ID, {total_cohorts} lô; tiếp tục từ {len(completed_cohorts)} lô đã kiểm tra.")
        for cohort_index, cohort in enumerate(selection["cohorts"], start=1):
            previous_cohort = cohorts.get(str(cohort))
            previous_handoff = (previous_cohort or {}).get("handoff") or {}
            previous_sha = previous_handoff.get("archive_sha256")
            current_s2_sha = _s2_checkpoint_sha256(phase_root, cohort)
            if (cohort in completed_cohorts and previous_sha
                    and (previous_cohort or {}).get("s2_checkpoint_sha256") == current_s2_sha):
                try:
                    log_progress(f"[M1/kiểm định] Lô {cohort_index}/{total_cohorts}: xác minh archive đã lưu để tiếp tục.")
                    current_handoff = _verify_source_archive(runner, cohort)
                except KeyboardInterrupt:
                    run_status = "interrupted"
                    issues.append({"cohort": cohort, "issue": "validation_interrupted_verifying_saved_handoff"})
                    break
                except Exception:
                    current_handoff = None
                if current_handoff and current_handoff.get("archive_sha256") == previous_sha:
                    log_progress(f"[M1/kiểm định] Lô {cohort_index}/{total_cohorts}: archive không đổi; dùng kết quả đã lưu.")
                    try:
                        s2_manifest, evidence = _validate_s2_cohort(phase_root, selection, cohort)
                        s2_by_id.update(evidence)
                        previous_cohort["s2_status"] = s2_manifest.get("status")
                        previous_cohort["handoff"] = current_handoff
                    except Exception as exc:
                        issues.append({"cohort": cohort, "issue": "s2_checkpoint_invalid", "detail": str(exc)})
                        previous_cohort["s2_status"] = "invalid_or_incomplete"
                    cohorts[str(cohort)] = previous_cohort
                    _write_json(progress_path, {
                        "schema_version": PHASE_SCHEMA_VERSION, "stage": "validation", "status": "running",
                        "rules_version": VALIDATION_RULES_VERSION, "mssv": mssv, "selection_fingerprint": selection["fingerprint"],
                        "expected_id_count": selection["expected_count"], "papers": papers,
                        "cohorts": cohorts, "issues": issues, "completed_cohorts": completed_cohorts,
                        "next_cohort_index": cohort_index + 1,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    })
                    continue
            if budget.should_stop():
                run_status = "budget_exhausted"
                issues.append({"issue": "validation_budget_exhausted", "next_cohort": cohort})
                log_progress(f"[M1/kiểm định] Hết ngân sách trước lô {cohort_index}/{total_cohorts}; đã lưu tiến độ.")
                break
            log_progress(f"[M1/kiểm định] Lô {cohort_index}/{total_cohorts} (số {cohort}): kiểm tra nguồn.")
            state = _source_state_manifest(phase_root / "arxiv" / f"cohort_{cohort:04d}.json", selection, cohort)
            kaggle_issue = _kaggle_source_provenance_issue(runner, state, cohort)
            if kaggle_issue:
                issues.append(kaggle_issue)
            try:
                log_progress(f"[M1/kiểm định] Lô {cohort}: khôi phục an toàn và kiểm tra archive.")
                restored = runner.restore_cohort(
                    cohort, require_manifest=True, verify_bbl_artifacts=False,
                )
                log_progress(f"[M1/kiểm định] Lô {cohort}: khôi phục xong ({restored} thư mục bài).")
            except KeyboardInterrupt:
                run_status = "interrupted"
                issues.append({"cohort": cohort, "issue": "validation_interrupted_during_restore"})
                log_progress(f"[M1/kiểm định] Đã nhận yêu cầu dừng ở lô {cohort}; thao tác khôi phục có rollback an toàn.")
                break
            try:
                s2_manifest, evidence = _validate_s2_cohort(phase_root, selection, cohort)
                s2_by_id.update(evidence)
                s2_status = s2_manifest.get("status")
            except Exception as exc:
                s2_status = "invalid_or_incomplete"
                issues.append({"cohort": cohort, "issue": "s2_checkpoint_invalid", "detail": str(exc)})
            cohort_papers = [(member, aid) for member, aid in cohort_pairs(cohort) if member == mssv]
            log_progress(f"[M1/kiểm định] Lô {cohort}: kiểm tra {len(cohort_papers)} bài và checkpoint S2.")
            for paper_index, (member, aid) in enumerate(cohort_papers, start=1):
                if paper_index == 1 or paper_index % 10 == 0 or paper_index == len(cohort_papers):
                    log_progress(f"[M1/kiểm định] Lô {cohort}: bài {paper_index}/{len(cohort_papers)}.")
                papers[aid] = _paper_validation_row(runner, member, aid, s2_by_id.get(aid))
            integrity = audit_cohort_integrity(runner.store, cohort_papers, cohort_number=cohort)
            log_progress(f"[M1/kiểm định] Lô {cohort}: xác minh archive nguồn và tính toàn vẹn corpus.")
            handoff = _verify_source_archive(runner, cohort)
            cohorts[str(cohort)] = {"integrity": integrity.to_dict(), "handoff": handoff, "s2_status": s2_status,
                                    "s2_checkpoint_sha256": current_s2_sha}
            completed_cohorts.append(cohort)
            progress = {"schema_version": PHASE_SCHEMA_VERSION, "stage": "validation",
                        "rules_version": VALIDATION_RULES_VERSION,
                        "status": "running", "mssv": mssv,
                        "selection_fingerprint": selection["fingerprint"],
                        "expected_id_count": selection["expected_count"], "papers": papers,
                        "cohorts": cohorts, "issues": issues,
                        "completed_cohorts": completed_cohorts,
                        "next_cohort_index": cohort_index + 1,
                        "updated_at": datetime.now(timezone.utc).isoformat()}
            _write_json(report_path, progress)
            log_progress(f"[M1/kiểm định] Hoàn tất lô {cohort_index}/{total_cohorts}; đã lưu tiến độ.")
        ready_m2 = [aid for aid, row in papers.items() if row["source_status"] == "found_source_complete"]
        ready_m3 = [aid for aid, row in papers.items() if row["source_status"] == "found_source_complete"
                    and row["metadata_status"] == "complete"
                    and row["references_status"] in {"complete", "not_found"}]
        source_exceptions = {aid: row["source_exception"] for aid, row in papers.items()
                             if row["source_status"] == "source_incomplete" and row.get("source_exception")
                             and row["metadata_status"] == "complete"
                             and row["references_status"] in {"complete", "not_found"}}
        report = {"schema_version": PHASE_SCHEMA_VERSION, "stage": "validation", "status": run_status,
                  "rules_version": VALIDATION_RULES_VERSION, "mssv": mssv,
                  "selection_fingerprint": selection["fingerprint"], "scope": selection["scope"],
                  "expected_id_count": selection["expected_count"], "papers": papers,
                  "ready_for_m2": ready_m2, "ready_for_m3": ready_m3,
                  "source_exceptions": source_exceptions,
                  "status_counts": _status_counts(papers),
                  "evidence_fingerprint": _evidence_fingerprint(runner, phase_root, selection),
                  "code_commit": _code_commit(),
                  "cohorts": cohorts, "issues": issues, "completed_cohorts": completed_cohorts,
                  "updated_at": datetime.now(timezone.utc).isoformat()}
        _write_json(report_path, report)
        report["report_path"] = str(report_path)
        log_progress(f"[M1/kiểm định] Kết thúc: {run_status}; đã xử lý {len(completed_cohorts)}/{total_cohorts} lô.")
        return report

    try:
        with _member_writer_lock(drive, selection):
            _record_session(phase_root, selection, session_id, "validation")
            try:
                result = observe_stage(runner, "validation", 0, validate, session_id=session_id,
                                       configuration={"selection_fingerprint": selection["fingerprint"], "mssv": mssv})
            except KeyboardInterrupt:
                result = _read_json(progress_path)
                result["status"] = "interrupted"
                result.setdefault("issues", []).append({"issue": "validation_interrupted_by_user"})
                result["updated_at"] = datetime.now(timezone.utc).isoformat()
                _write_json(progress_path, result)
                log_progress("[M1/kiểm định] Đã lưu tiến độ. Chạy lại ô kiểm định với cùng phạm vi để tiếp tục.")
            finish_session_envelope(envelope, started_monotonic=started)
            result["benchmark"] = _member_benchmark_summary(runner, phase_root, selection, result)
            return result
    finally:
        if _read_json(envelope).get("status") == "running":
            finish_session_envelope(envelope, started_monotonic=started)


def _load_evidence(phase_root: Path, selection: dict) -> tuple[dict, dict]:
    """Đọc bằng chứng S2 và báo trạng thái từng cohort thay vì bỏ qua im lặng.

    Cohort hoàn tất được đọc qua ``_validate_s2_cohort`` (cùng quy tắc với kiểm
    định). Cohort chưa hoàn tất/hỏng vẫn được đọc từng bài để tạo bảng làm việc,
    nhưng được ghi vào báo cáo và chặn export chính thức.
    """
    evidence, cohorts = {}, {}
    for cohort in selection["cohorts"]:
        root, checkpoint = _cohort_s2_paths(phase_root, cohort)
        try:
            _, complete = _validate_s2_cohort(phase_root, selection, cohort)
        except Exception as exc:
            detail = str(exc)
        else:
            evidence.update(complete)
            cohorts[str(cohort)] = {"status": "complete", "papers_with_evidence": len(complete)}
            continue
        if not checkpoint.exists():
            cohorts[str(cohort)] = {"status": "missing", "detail": detail, "papers_with_evidence": 0}
            continue
        try:
            manifest = _load_s2_manifest(checkpoint, selection, cohort)
        except M1PhaseError as exc:
            cohorts[str(cohort)] = {"status": "invalid", "detail": str(exc), "papers_with_evidence": 0}
            continue
        found, unreadable = 0, []
        for aid in manifest["ids"]:
            try:
                metadata, references = _read_s2_paper(manifest, root, aid)
            except Exception:
                unreadable.append(aid)
                continue
            if metadata is not None and references is not None:
                evidence[aid] = (metadata, references)
                found += 1
        cohorts[str(cohort)] = {"status": "incomplete", "detail": detail,
                                "papers_with_evidence": found, "unreadable_ids": unreadable}
    return evidence, cohorts


def _kaggle_snapshot_path(drive: Path) -> tuple[Path | None, str | None]:
    """Snapshot Kaggle dùng chung mà pha arXiv đã tải (``shared/kaggle_snapshot``)."""
    root = DriveLayout(drive).shared_kaggle_snapshot
    snapshot = root / "arxiv-metadata-oai-snapshot.json"
    try:
        manifest = json.loads((root / "snapshot.manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, None
    sha = manifest.get("sha256") if isinstance(manifest, dict) else None
    if not snapshot.is_file() or not isinstance(sha, str):
        return None, None
    return snapshot, sha


def _load_venues(drive: Path, selection: dict) -> tuple[dict, dict]:
    """``journal-ref`` theo ID từ snapshot Kaggle; không có snapshot thì báo rõ."""
    from src.m1.arxiv.kaggle.index import reuse_or_build_venue_index
    snapshot, sha = _kaggle_snapshot_path(drive)
    if snapshot is None:
        return {}, {"status": "unavailable", "reason": "kaggle_snapshot_missing"}
    ids = [aid for _, aid in selection["pairs"]]
    try:
        result = reuse_or_build_venue_index(snapshot, ids, DriveLayout(drive).kaggle_indices, sha)
    except (OSError, ValueError) as exc:
        return {}, {"status": "unavailable", "reason": "venue_index_invalid", "detail": str(exc)}
    index = result["index"]
    return index["journal_refs"], {
        "status": "ready", "snapshot_sha256": sha, "index_path": result["index_path"],
        "index_sha256": result["index_sha256"], "reused": result["reused"],
        "missing_ids": len(index["diagnostics"]["missing_ids"]),
        "duplicate_ids": len(index["diagnostics"]["duplicate_ids"]),
    }


def _build_member_tables(runner: FastProductionRunner, selection: dict, evidence: dict,
                         journal_refs: dict) -> dict:
    """Dựng hàng ``papers``/``references`` và sổ độ phủ cho từng ID được giao.

    Mọi bài phát hiện được (``discovery_status == found``) có metadata hợp lệ
    đều vào ``papers`` (Q&A 23.2: phiên bản lỗi vẫn là phiên bản thật); trạng
    thái source nằm trong sổ độ phủ. ID không tồn tại hoặc không đọc được bị
    loại kèm lý do.
    """
    from src.m1.s2 import integration as s2_integration
    from src.m1.tables.projection import (
        paper_row,
        reference_rows,
        select_venue,
        text_needs_cleaning,
    )
    papers, references, coverage, conflicts = [], [], [], []
    cleaned = {"title": 0, "ref_title": 0}
    venue_sources: dict[str, int] = {}
    total = selection["expected_count"]
    for index, (member, aid) in enumerate(selection["pairs"], start=1):
        if index == 1 or index % 500 == 0 or index == total:
            log_progress(f"[M1/chuẩn hóa] Dựng bảng {index}/{total}.")
        source_status, manifest = _validate_source_paper(runner, member, aid)
        s2 = evidence.get(aid)
        entry = {"arxiv_id": aid, "source_status": source_status,
                 "discovery_status": (manifest or {}).get("discovery_status"),
                 "version_count": len((manifest or {}).get("versions") or {}),
                 "s2_metadata_status": s2[0].get("status") if s2 else "missing",
                 "references_status": s2[1].get("status") if s2 else "missing",
                 "in_papers": False, "metadata_status": None, "reference_rows": 0,
                 "venue_source": None, "excluded_reason": None}
        coverage.append(entry)
        if manifest is None or source_status in {"missing_or_invalid", "integrity_failure"}:
            entry["excluded_reason"] = source_status
            continue
        if source_status == "not_found" or manifest.get("discovery_status") != "found":
            entry["excluded_reason"] = "not_found" if source_status == "not_found" else "discovery_unresolved"
            continue
        try:
            effective = s2_integration.effective_metadata(runner.store.read_metadata(member, aid),
                                                          s2[0] if s2 else None)
            s2_paper = (s2[0].get("paper") if s2 and s2[0].get("status") == "found" else None)
            venue, venue_source = select_venue(journal_refs.get(aid), s2_paper)
            row = paper_row(effective, venue=venue)
        except Exception as exc:
            entry["excluded_reason"] = f"invalid_metadata: {type(exc).__name__}"
            continue
        cleaned["title"] += text_needs_cleaning(effective.get("title"))
        venue_sources[venue_source or "none"] = venue_sources.get(venue_source or "none", 0) + 1
        papers.append(row)
        entry.update(in_papers=True, metadata_status=effective["status"], venue_source=venue_source)
        if s2 and s2[1].get("status") == "complete":
            items = s2[1].get("items", [])
            cleaned["ref_title"] += sum(text_needs_cleaning(item.get("title")) for item in items
                                        if isinstance(item, dict) and item.get("arxiv_id"))
            try:
                rows = reference_rows(aid, items, conflicts=conflicts)
            except ValueError as exc:
                entry["excluded_reason"] = f"invalid_references: {exc}"
                continue
            references.extend(rows)
            entry["reference_rows"] = len(rows)
    return {"papers": papers, "references": references, "coverage": coverage,
            "conflicts": conflicts, "cleaned_rows": cleaned, "venue_sources": venue_sources}


def _write_coverage(rows: list[dict], path: Path) -> None:
    import csv
    columns = list(rows[0]) if rows else ["arxiv_id"]
    with open(path, "w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)


def run_m1_normalization_member(mssv: str, *, drive_root: str | Path,
                                local_root: str | Path, output_dir: str | Path | None = None,
                                cohort_limit: int | None = None) -> dict:
    """Tạo bảng M1 làm việc có nhãn rõ ràng từ bằng chứng arXiv và S2 riêng biệt."""
    from src.m1.tables.export import export_to_parquet
    from src.m1.tables.projection import TABLES_CONTRACT, file_sha256, validate_tables
    selection = build_member_selection(mssv, cohort_limit)
    drive, local = Path(drive_root).expanduser().resolve(), Path(local_root).expanduser().resolve()
    runner = FastProductionRunner(local_root=local, drive_root=drive)
    phase_root = _persist_selection(drive, selection)
    from src.m1.archive.bbl import audit_bbl_sources
    log_progress(f"[M1/chuẩn hóa] Bắt đầu: {selection['expected_count']} ID.")
    log_progress("[M1/chuẩn hóa] Kiểm tra chính sách BBL và tạo artifact thư mục dẫn xuất.")
    bbl_report = audit_bbl_sources(
        runner.store,
        selection["pairs"],
        output_dir=runner.layout.derived_bibliography(selection),
        report_path=runner.layout.bbl_handling_report(selection),
        session_id=selection["fingerprint"][:16],
    )
    fingerprint = _evidence_fingerprint(runner, phase_root, selection)
    evidence, s2_cohorts = _load_evidence(phase_root, selection)
    log_progress(f"[M1/chuẩn hóa] Đã đọc bằng chứng S2 cho {len(evidence)} ID.")
    incomplete = sorted(int(c) for c, info in s2_cohorts.items() if info["status"] != "complete")
    if incomplete:
        log_progress(f"[M1/chuẩn hóa] CẢNH BÁO: {len(incomplete)} lô S2 chưa hoàn tất: {incomplete}.")
    journal_refs, venue_report = _load_venues(drive, selection)
    log_progress(f"[M1/chuẩn hóa] Nguồn journal-ref Kaggle: {venue_report['status']}.")
    built = _build_member_tables(runner, selection, evidence, journal_refs)
    expected_ids = [aid for _, aid in selection["pairs"]]
    check = validate_tables(built["papers"], built["references"], expected_ids=expected_ids)
    out = Path(output_dir).resolve() if output_dir else runner.layout.tables_dir(selection) / "working"
    out.mkdir(parents=True, exist_ok=True)
    export_to_parquet(built["papers"], out / "papers.parquet")
    export_to_parquet(built["references"], out / "references.parquet")
    files = {name: {"bytes": (out / name).stat().st_size, "sha256": file_sha256(out / name)}
             for name in ("papers.parquet", "references.parquet")}
    _write_coverage(built["coverage"], out / "coverage.csv")
    _atomic_json(out / "reference_conflicts.json", built["conflicts"])
    excluded = {row["arxiv_id"]: row["excluded_reason"] for row in built["coverage"] if row["excluded_reason"]}
    report = {"stage": "normalization", "is_working_data": True, "tables_contract": TABLES_CONTRACT,
              "selection_fingerprint": selection["fingerprint"], "mssv": mssv,
              "code_commit": _code_commit(), "evidence_fingerprint": fingerprint,
              "created_at": datetime.now(timezone.utc).isoformat(),
              "papers_count": len(built["papers"]), "references_count": len(built["references"]),
              "output_dir": str(out), "files": files,
              "excluded_ids": sorted(set(expected_ids) - {r["arxiv_id"] for r in built["papers"]}),
              "excluded_reasons": excluded,
              "s2_cohorts": s2_cohorts, "s2_incomplete_cohorts": incomplete,
              "venue_index": venue_report, "venue_sources": built["venue_sources"],
              "cleaned_rows": built["cleaned_rows"],
              "reference_conflicts": len(built["conflicts"]),
              "table_validation": check, "bbl_audit": bbl_report}
    _atomic_json(out / "normalization_report.json", report)
    log_progress(f"[M1/chuẩn hóa] Hoàn tất: {len(built['papers'])} bài, {len(built['references'])} tài liệu "
          f"tham khảo; kiểm tra bảng {'đạt' if check['is_valid'] else 'CHƯA ĐẠT'}; lưu tại {out}.")
    return report


def _official_blockers(selection: dict, validation: dict, normalized: dict) -> list[str]:
    """Mọi lý do chặn export chính thức; danh sách rỗng mới được công bố."""
    blockers = []
    if validation.get("status") != "completed":
        blockers.append(f"validation_status={validation.get('status')}")
    if validation.get("rules_version") != VALIDATION_RULES_VERSION:
        blockers.append("validation_rules_outdated")
    ready = set(validation.get("ready_for_m3") or [])
    exceptions = set(validation.get("source_exceptions") or {})
    not_found = {aid for aid, row in (validation.get("papers") or {}).items()
                 if row["source_status"] == "not_found"}
    unresolved = set(aid for _, aid in selection["pairs"]) - ready - exceptions - not_found
    if unresolved:
        blockers.append(f"unresolved_ids={len(unresolved)} e.g. {sorted(unresolved)[:5]}")
    if normalized.get("s2_incomplete_cohorts"):
        blockers.append(f"s2_incomplete_cohorts={normalized['s2_incomplete_cohorts']}")
    if (validation.get("evidence_fingerprint") or {}).get("sha256") != \
            (normalized.get("evidence_fingerprint") or {}).get("sha256"):
        blockers.append("evidence_fingerprint_mismatch")
    if not normalized.get("table_validation", {}).get("is_valid"):
        blockers.append(f"table_validation={normalized.get('table_validation', {}).get('issue_counts')}")
    unexpected = set(normalized.get("excluded_ids") or []) - not_found
    if unexpected:
        blockers.append(f"excluded_existing_ids={sorted(unexpected)[:5]}")
    return blockers


def run_m1_official_export_member(mssv: str, *, drive_root: str | Path,
                                  local_root: str | Path, output_dir: str | Path | None = None,
                                  cohort_limit: int | None = None) -> dict:
    """Chỉ xuất bản bảng M1 chính thức khi mọi bài được giao đều đạt kiểm định."""
    import pyarrow.parquet as pq
    import shutil
    from src.m1.tables.export import validate_exported_tables
    from src.m1.tables.projection import TABLES_CONTRACT, write_table_shards
    selection = build_member_selection(mssv, cohort_limit)
    validation = run_m1_validation_member(mssv, drive_root=drive_root, local_root=local_root, cohort_limit=cohort_limit)
    normalized = run_m1_normalization_member(mssv, drive_root=drive_root, local_root=local_root,
                                             output_dir=output_dir, cohort_limit=cohort_limit)
    blockers = _official_blockers(selection, validation, normalized)
    if blockers:
        raise RuntimeError("Official M1 export blocked: " + "; ".join(blockers))
    out = Path(normalized["output_dir"])
    paper_rows = pq.read_table(out / "papers.parquet").to_pylist()
    ref_rows = pq.read_table(out / "references.parquet").to_pylist()
    check = validate_exported_tables(paper_rows, ref_rows)
    if not check["is_valid"]:
        raise RuntimeError(f"Official M1 export failed schema validation: {check['issues'][:5]}")
    official = out.parent / "official"
    if official.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        official.rename(out.parent / f"official_superseded_{stamp}")
    data_root = official / "data"
    shards = {"papers": write_table_shards(paper_rows, "papers", data_root),
              "references": write_table_shards(ref_rows, "references", data_root)}
    for name in ("coverage.csv", "normalization_report.json", "reference_conflicts.json"):
        shutil.copy2(out / name, official / name)
    manifest = {"status": "official", "tables_contract": TABLES_CONTRACT, "mssv": mssv,
                "selection_fingerprint": selection["fingerprint"],
                "evidence_fingerprint": normalized["evidence_fingerprint"]["sha256"],
                "code_commit": normalized["code_commit"],
                "validation_report": validation.get("report_path"),
                "source_exceptions": validation.get("source_exceptions") or {},
                "rows": {table: sum(s["rows"] for s in items) for table, items in shards.items()},
                "shards": shards, "created_at": datetime.now(timezone.utc).isoformat()}
    _atomic_json(official / "manifest.json", manifest)
    # Bản một tệp giữ tương thích với notebook/đọc nhanh; shard là bản công bố.
    shutil.copy2(out / "papers.parquet", official / "papers.parquet")
    shutil.copy2(out / "references.parquet", official / "references.parquet")
    return {"status": "exported", "output_dir": str(official), "validation": check, "manifest": manifest}
