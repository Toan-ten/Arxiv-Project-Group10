"""Đối chiếu và sửa bằng chứng phiên bản withdrawn đã lưu trong corpus."""

from __future__ import annotations

from typing import Any, Dict, Optional

from src.m1.storage.contract import IntegrityError, TERMINAL, _version


def reconcile_withdrawn_version_evidence(
    store: Any,
    mssv: str,
    arxiv_id: str,
    version: str,
    evidence: Optional[Dict[str, Any]] = None,
    *,
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Safely reconcile a legacy HTTP 404 version into a confirmed withdrawn_version.

    Requires official author/arXiv withdrawal evidence with verifiable provenance.
    Enforces strict pre-flight checks and complete byte-identical preservation of v1.
    """
    from datetime import datetime, timezone
    from src.withdrawal_classifier import classify_version_outcome

    clean_v = _version(version)
    manifest = store.read_manifest(mssv, arxiv_id)
    if clean_v not in manifest.get("versions", {}):
        return {
            "status": "blocked",
            "dry_run": dry_run,
            "arxiv_id": arxiv_id,
            "version": clean_v,
            "reason": f"Version {clean_v} not found in manifest",
        }

    record = manifest["versions"][clean_v]
    current_status = record.get("status")

    if current_status in TERMINAL:
        return {
            "status": "skipped",
            "dry_run": dry_run,
            "arxiv_id": arxiv_id,
            "version": clean_v,
            "current_status": current_status,
            "reason": f"Version {clean_v} is already terminal ({current_status})",
        }

    if record.get("http_status") != 404 or current_status not in {"http_error", "http_error_404_unverified"}:
        return {
            "status": "blocked",
            "dry_run": dry_run,
            "arxiv_id": arxiv_id,
            "version": clean_v,
            "current_status": current_status,
            "http_status": record.get("http_status"),
            "reason": f"Version {clean_v} status {current_status} (http_status {record.get('http_status')}) is not an unverified HTTP 404",
        }

    destination = store._path(mssv, arxiv_id, clean_v)
    if destination.exists():
        files_on_disk = list(destination.iterdir())
        if bool(files_on_disk):
            return {
                "status": "blocked",
                "dry_run": dry_run,
                "arxiv_id": arxiv_id,
                "version": clean_v,
                "reason": f"Destination directory {destination} exists on disk and is not empty",
            }

    if bool(record.get("files")) or (record.get("kept_bytes") or 0) > 0:
        return {
            "status": "blocked",
            "dry_run": dry_run,
            "arxiv_id": arxiv_id,
            "version": clean_v,
            "reason": f"Manifest records non-empty source files or kept_bytes for version {clean_v}",
        }

    # Xác minh trước mọi phiên bản kết thúc khác (đặc biệt là v1).
    for other_v, other_rec in manifest["versions"].items():
        if other_v != clean_v and other_rec.get("status") in TERMINAL:
            try:
                store._verify_source(mssv, arxiv_id, other_v, other_rec)
            except IntegrityError as exc:
                raise IntegrityError(f"Pre-flight verification failed for {other_v}: {exc}") from exc

    # Đối chiếu bằng chứng.
    if evidence is not None and isinstance(evidence, dict):
        evidence_meta = evidence
    else:
        meta = store.read_metadata(mssv, arxiv_id)
        snap = (meta.get("provenance", {}) or {}).get("arxiv", {}).get("snapshot", {})
        evidence_meta = snap if bool(snap) else meta

    classification = classify_version_outcome(
        arxiv_id,
        clean_v,
        http_status=404,
        content_type=record.get("content_type"),
        discovery_metadata=evidence_meta,
        error_message=(record.get("error") or {}).get("message"),
        has_tex_files=False,
        file_list=[],
    )

    if classification["classification"] != "withdrawn_version":
        return {
            "status": "blocked",
            "dry_run": dry_run,
            "arxiv_id": arxiv_id,
            "version": clean_v,
            "classification": classification["classification"],
            "is_terminal": classification["is_terminal"],
            "reason": classification["reason"],
            "details": classification.get("details"),
        }

    if dry_run:
        return {
            "status": "ready_to_apply",
            "dry_run": True,
            "arxiv_id": arxiv_id,
            "version": clean_v,
            "current_status": current_status,
            "target_status": "withdrawn_version",
            "evidence_source": classification["evidence_source"],
            "reason": classification["reason"],
            "changes": {
                "status": "withdrawn_version",
                "source_status": "withdrawn_version",
                "error": None,
                "withdrawal_evidence": classification,
                "files": [],
                "file_checksums": {},
                "kept_bytes": 0,
            },
        }

    # Áp dụng.
    # Dọn thư mục đích rỗng nếu nó tồn tại.
    if destination.exists():
        destination.rmdir()

    now_iso = datetime.now(timezone.utc).isoformat()
    record.update(
        status="withdrawn_version",
        source_status="withdrawn_version",
        error=None,
        withdrawal_evidence=classification,
        completed_at=now_iso,
        files=[],
        file_checksums={},
        kept_bytes=0,
    )

    # Đồng thời cập nhật metadata nếu bằng chứng bổ sung comments/abstract còn thiếu.
    metadata = store.read_metadata(mssv, arxiv_id)
    arxiv_prov = (metadata.get("provenance", {}) or {}).get("arxiv")
    if arxiv_prov is not None and isinstance(arxiv_prov, dict):
        snap = arxiv_prov.get("snapshot")
        if snap is not None and isinstance(snap, dict):
            for fld in ("comments", "abstract", "is_withdrawn"):
                if fld in evidence_meta and fld not in snap:
                    snap[fld] = evidence_meta[fld]
            store.save_metadata(mssv, arxiv_id, metadata)

    manifest = store._commit(manifest)

    # Xác minh sau khi áp dụng trên mọi phiên bản (gồm v1 và clean_v).
    for other_v, other_rec in manifest["versions"].items():
        if other_rec.get("status") in TERMINAL:
            store._verify_source(mssv, arxiv_id, other_v, other_rec)

    return {
        "status": "reconciled",
        "dry_run": False,
        "arxiv_id": arxiv_id,
        "version": clean_v,
        "previous_status": current_status,
        "new_status": "withdrawn_version",
        "paper_status": manifest.get("status"),
        "evidence_source": classification["evidence_source"],
        "reason": classification["reason"],
    }
