#!/usr/bin/env python3
"""Kiểm tra mức độ sẵn sàng bàn giao M1 của một thành viên (chỉ đọc, ngoại tuyến).

Ví dụ::

    python -m scripts.m1_readiness --drive-root /drive --mssv 24120260 --json out.json
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import verify_m1_group_tables as group_verifier  # noqa: E402
from src.id_ranges import ConfigError, DEFAULT_CONFIG_PATH, load_config  # noqa: E402
from src.m1.phases.audit import VALIDATION_RULES_VERSION  # noqa: E402
from src.m1.phases.common import build_member_selection  # noqa: E402
from src.m1.storage.layout import DriveLayout, selection_label  # noqa: E402

SCHEMA_VERSION = 1
STATUS_PASS = "pass"
STATUS_FAIL = "fail"
STATUS_MISSING = "missing"

VERDICT_READY = "READY"
VERDICT_NOT_READY = "NOT_READY"
VERDICT_INCOMPLETE = "INCOMPLETE"

_MEMBER_LAYOUT_MARKERS = (
    "00_inputs",
    "01_archives",
    "02_bbl_artifacts",
    "03_sessions",
    "04_arxiv_batches",
    "05_checkpoints",
    "06_validation",
    "07_tables",
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _ratio(numerator: int, denominator: int, *, unit: str, base: str) -> dict[str, Any]:
    """Biểu diễn số đếm có tử số, mẫu số và tỷ lệ (mẫu số 0 -> None)."""
    return {
        "numerator": numerator,
        "denominator": denominator,
        "rate": None if denominator == 0 else numerator / denominator,
        "unit": unit,
        "base": base,
    }


def _read_json_dict(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Đọc tệp JSON dạng object; trả về ``(data, error_message)``."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return None, f"Không đọc được JSON {path.name}: {type(exc).__name__}: {exc}"
    if not isinstance(raw, dict):
        return None, f"Tệp JSON {path.name} không phải object."
    return raw, None


def _extract_fingerprint(value: object) -> str | None:
    """Trích chuỗi SHA-256 64 ký tự hex từ object hoặc chuỗi fingerprint."""
    raw = value.get("sha256") if isinstance(value, dict) else value
    return raw if isinstance(raw, str) and _SHA256_RE.fullmatch(raw) else None


def _latest_json_file(paths: list[Path], timestamp_field: str) -> Path:
    """Chọn tệp JSON mới nhất theo trường thời gian ISO UTC (fallback mtime)."""
    def sort_key(path: Path) -> tuple[float, str]:
        data, _ = _read_json_dict(path)
        if data is not None:
            raw_stamp = data.get(timestamp_field)
            if isinstance(raw_stamp, str):
                try:
                    parsed = datetime.fromisoformat(raw_stamp.replace("Z", "+00:00"))
                    if parsed.tzinfo is None:
                        parsed = parsed.replace(tzinfo=timezone.utc)
                    return parsed.timestamp(), str(path)
                except ValueError:
                    pass
        try:
            return path.stat().st_mtime, str(path)
        except OSError:
            return 0.0, str(path)

    return max(paths, key=sort_key)


def _resolve_member_root(drive_root: Path, mssv: str) -> tuple[Path, str]:
    """Xác định thư mục gốc của thành viên từ thư mục Drive nhóm hoặc cá nhân."""
    resolved = drive_root.expanduser().resolve()
    child = resolved / mssv
    if child.is_dir():
        return child, "group_drive_root"
    if resolved.name == mssv:
        return resolved, "member_drive_root"
    if any((resolved / marker).is_dir() for marker in _MEMBER_LAYOUT_MARKERS):
        return resolved, "member_drive_root"
    return child, "group_drive_root_member_missing"


def _find_latest_validation(layout: DriveLayout) -> Path | None:
    """Tìm ``validation_report.json`` mới nhất dưới ``06_validation/``."""
    if not layout.validation.is_dir():
        return None
    candidates = [p for p in layout.validation.glob("*/validation_report.json") if p.is_file()]
    direct = layout.validation / "validation_report.json"
    if not candidates and direct.is_file():
        candidates.append(direct)
    return _latest_json_file(candidates, "updated_at") if candidates else None


def _find_latest_normalization(layout: DriveLayout) -> Path | None:
    """Tìm ``normalization_report.json`` mới nhất dưới ``07_tables/``."""
    if not layout.tables.is_dir():
        return None
    candidates = [
        p for p in layout.tables.glob("*/working/normalization_report.json") if p.is_file()
    ]
    if not candidates:
        candidates = [
            p for p in layout.tables.glob("*/official/normalization_report.json") if p.is_file()
        ]
    return _latest_json_file(candidates, "created_at") if candidates else None


def _find_latest_official(layout: DriveLayout) -> Path | None:
    """Tìm ``official/manifest.json`` mới nhất dưới ``07_tables/`` (bỏ superseded)."""
    candidates: list[Path] = []
    if layout.tables.is_dir():
        candidates = [p for p in layout.tables.glob("*/official/manifest.json") if p.is_file()]
    direct = layout.root / "official" / "manifest.json"
    if not candidates and direct.is_file():
        candidates.append(direct)
    return _latest_json_file(candidates, "created_at") if candidates else None


def _blocked_paper_entry(arxiv_id: str, row: object) -> dict[str, Any]:
    """Tạo bản ghi ID bị chặn kèm lý do cụ thể từ dòng kiểm định."""
    if not isinstance(row, dict):
        return {
            "arxiv_id": arxiv_id,
            "reasons": ["missing_from_validation_report"],
            "source_status": None,
            "metadata_status": None,
            "metadata_missing_fields": None,
            "references_status": None,
        }
    reasons: list[str] = []
    source_status = row.get("source_status")
    metadata_status = row.get("metadata_status")
    missing_fields = row.get("metadata_missing_fields")
    references_status = row.get("references_status")

    if source_status != "found_source_complete":
        if source_status == "source_incomplete" and not row.get("source_exception"):
            reasons.append("source_incomplete_without_permanent_exception")
        else:
            reasons.append(f"source_status={source_status}")
    if metadata_status != "complete":
        reasons.append(f"metadata_status={metadata_status}")
        if isinstance(missing_fields, list) and missing_fields:
            reasons.append(
                "metadata_missing_fields=" + ",".join(str(field) for field in missing_fields)
            )
    if references_status not in {"complete", "not_found"}:
        reasons.append(f"references_status={references_status}")
    if not reasons:
        reasons.append("not_in_ready_for_m3")

    return {
        "arxiv_id": arxiv_id,
        "reasons": reasons,
        "source_status": source_status,
        "metadata_status": metadata_status,
        "metadata_missing_fields": missing_fields if isinstance(missing_fields, list) else None,
        "references_status": references_status,
    }


def _check_scope(
    mssv: str,
    *,
    config_path: Path = DEFAULT_CONFIG_PATH,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Mục 1: kiểm tra MSSV thuộc cấu hình nhóm và số cohort/ID mong đợi."""
    evidence = [str(config_path.resolve())]
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        return {
            "status": STATUS_FAIL,
            "counts": {
                "cohorts": _ratio(0, 0, unit="cohorts", base="member_assignment"),
                "assigned_ids": _ratio(0, 0, unit="ids", base="member_assignment"),
            },
            "evidence": evidence,
            "issues": [f"Lỗi đọc cấu hình phạm vi: {exc}"],
            "details": {},
        }, None

    if mssv not in config:
        return {
            "status": STATUS_FAIL,
            "counts": {
                "cohorts": _ratio(0, 0, unit="cohorts", base="member_assignment"),
                "assigned_ids": _ratio(0, 0, unit="ids", base="member_assignment"),
            },
            "evidence": evidence,
            "issues": [f"MSSV {mssv!r} không có trong {config_path.name}."],
            "details": {"known_members": sorted(config)},
        }, None

    assigned = config[mssv]
    selection = build_member_selection(mssv)
    expected_cohorts = len(selection["cohorts"])
    expected_ids = selection["expected_count"]
    return {
        "status": STATUS_PASS,
        "counts": {
            "cohorts": _ratio(
                expected_cohorts, expected_cohorts, unit="cohorts", base="member_assignment"
            ),
            "assigned_ids": _ratio(
                expected_ids, expected_ids, unit="ids", base="member_assignment"
            ),
        },
        "evidence": evidence,
        "issues": [],
        "details": {
            "mssv": mssv,
            "start_arxiv_id": assigned.start_arxiv_id,
            "end_arxiv_id": assigned.end_arxiv_id,
            "cohort_start": min(selection["cohorts"]),
            "cohort_end": max(selection["cohorts"]),
            "expected_cohorts": expected_cohorts,
            "expected_ids": expected_ids,
            "scope": selection["scope"],
            "selection_fingerprint": selection["fingerprint"],
            "selection_label": selection_label(selection),
        },
    }, selection


def _check_validation(
    layout: DriveLayout,
    mssv: str,
    selection: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any] | None, str | None]:
    """Mục 2: kiểm tra báo cáo validation mới nhất, phạm vi và danh sách ID bị chặn."""
    expected_total = selection["expected_count"] if selection else 0
    expected_cohorts = len(selection["cohorts"]) if selection else 0
    report_path = _find_latest_validation(layout)
    if report_path is None:
        return {
            "status": STATUS_MISSING,
            "counts": {
                "ready_for_m3": _ratio(0, expected_total, unit="papers", base="assigned_ids"),
                "ready_for_m2": _ratio(0, expected_total, unit="papers", base="assigned_ids"),
                "blocked": _ratio(0, expected_total, unit="papers", base="assigned_ids"),
                "completed_cohorts": _ratio(
                    0, expected_cohorts, unit="cohorts", base="member_assignment"
                ),
            },
            "evidence": [],
            "issues": ["Thiếu báo cáo kiểm định validation_report.json dưới 06_validation/."],
            "blocked_ids": [],
            "details": {},
        }, None, None

    evidence = [str(report_path)]
    report, err = _read_json_dict(report_path)
    if report is None:
        return {
            "status": STATUS_FAIL,
            "counts": {
                "ready_for_m3": _ratio(0, expected_total, unit="papers", base="assigned_ids"),
                "ready_for_m2": _ratio(0, expected_total, unit="papers", base="assigned_ids"),
                "blocked": _ratio(0, expected_total, unit="papers", base="assigned_ids"),
                "completed_cohorts": _ratio(
                    0, expected_cohorts, unit="cohorts", base="member_assignment"
                ),
            },
            "evidence": evidence,
            "issues": [err or "Không đọc được validation_report.json."],
            "blocked_ids": [],
            "details": {},
        }, None, None

    issues: list[str] = []
    if report.get("stage") != "validation":
        issues.append(f"Trường stage không hợp lệ: {report.get('stage')!r}.")
    if report.get("mssv") != mssv:
        issues.append(f"MSSV trong validation ({report.get('mssv')!r}) không khớp {mssv!r}.")
    if report.get("scope") != "member_full_assignment":
        issues.append(
            f"Phạm vi validation là {report.get('scope')!r}, cần 'member_full_assignment'."
        )
    if selection is not None:
        if report.get("selection_fingerprint") != selection["fingerprint"]:
            issues.append("selection_fingerprint trong validation không khớp phạm vi đầy đủ.")
        if report.get("expected_id_count") != selection["expected_count"]:
            issues.append(
                f"expected_id_count trong validation ({report.get('expected_id_count')}) "
                f"không khớp {selection['expected_count']}."
            )
    if report.get("status") != "completed":
        issues.append(f"Trạng thái validation là {report.get('status')!r}, chưa 'completed'.")
    if report.get("rules_version") != VALIDATION_RULES_VERSION:
        issues.append(
            f"rules_version là {report.get('rules_version')!r}, cần {VALIDATION_RULES_VERSION!r}."
        )
    report_issues = report.get("issues")
    if isinstance(report_issues, list) and report_issues:
        issues.append(f"Báo cáo validation còn {len(report_issues)} issue chưa xử lý.")

    papers_raw = report.get("papers")
    papers_map = papers_raw if isinstance(papers_raw, dict) else {}
    ready_m3_raw = report.get("ready_for_m3")
    ready_m2_raw = report.get("ready_for_m2")
    ready_m3 = set(ready_m3_raw) if isinstance(ready_m3_raw, list) else set()
    ready_m2 = set(ready_m2_raw) if isinstance(ready_m2_raw, list) else set()
    exceptions_raw = report.get("source_exceptions")
    exceptions = set(exceptions_raw) if isinstance(exceptions_raw, dict) else set()
    not_found = {
        aid
        for aid, row in papers_map.items()
        if isinstance(row, dict) and row.get("source_status") == "not_found"
    }

    expected_ids = (
        [aid for _, aid in selection["pairs"]]
        if selection is not None
        else sorted(papers_map)
    )
    denominator = len(expected_ids)
    expected_set = set(expected_ids)
    unresolved_ids = sorted(expected_set - ready_m3 - exceptions - not_found)
    blocked_entries = [
        _blocked_paper_entry(aid, papers_map.get(aid)) for aid in unresolved_ids
    ]
    if blocked_entries:
        sample = ", ".join(entry["arxiv_id"] for entry in blocked_entries[:5])
        issues.append(
            f"Có {len(blocked_entries)} ID bị chặn xuất chính thức (ví dụ: {sample})."
        )

    completed_cohorts_raw = report.get("completed_cohorts")
    completed_cohort_set = (
        set(completed_cohorts_raw) if isinstance(completed_cohorts_raw, list) else set()
    )
    completed_cohorts = len(completed_cohort_set)
    if selection is not None and completed_cohort_set != set(selection["cohorts"]):
        issues.append(
            f"completed_cohorts ({completed_cohorts}/{expected_cohorts}) chưa khớp toàn bộ lô được giao."
        )
    validation_fp = _extract_fingerprint(report.get("evidence_fingerprint"))
    if validation_fp is None:
        issues.append("Thiếu hoặc sai định dạng evidence_fingerprint trong validation_report.json.")

    counts = {
        "ready_for_m3": _ratio(
            len(ready_m3 & expected_set), denominator, unit="papers", base="assigned_ids"
        ),
        "ready_for_m2": _ratio(
            len(ready_m2 & expected_set), denominator, unit="papers", base="assigned_ids"
        ),
        "source_exceptions": _ratio(
            len(exceptions & expected_set), denominator, unit="papers", base="assigned_ids"
        ),
        "not_found": _ratio(
            len(not_found & expected_set), denominator, unit="papers", base="assigned_ids"
        ),
        "blocked": _ratio(
            len(blocked_entries), denominator, unit="papers", base="assigned_ids"
        ),
        "completed_cohorts": _ratio(
            completed_cohorts, expected_cohorts, unit="cohorts", base="member_assignment"
        ),
    }

    return {
        "status": STATUS_PASS if not issues else STATUS_FAIL,
        "counts": counts,
        "evidence": evidence,
        "issues": issues,
        "blocked_ids": blocked_entries,
        "details": {
            "report_status": report.get("status"),
            "rules_version": report.get("rules_version"),
            "scope": report.get("scope"),
            "updated_at": report.get("updated_at"),
            "code_commit": report.get("code_commit"),
            "evidence_fingerprint": validation_fp,
            "report_issues_count": len(report_issues) if isinstance(report_issues, list) else 0,
        },
    }, report, validation_fp


def _check_normalization_and_export(
    layout: DriveLayout,
    mssv: str,
    selection: dict[str, Any] | None,
    validation_fp: str | None,
) -> tuple[dict[str, Any], Path | None]:
    """Mục 3: kiểm tra normalization, official export và khớp evidence_fingerprint."""
    norm_path = _find_latest_normalization(layout)
    official_manifest_path = _find_latest_official(layout)
    official_dir = official_manifest_path.parent if official_manifest_path else None

    evidence: list[str] = []
    missing_artifacts: list[str] = []
    if norm_path is not None:
        evidence.append(str(norm_path))
    else:
        missing_artifacts.append("normalization_report.json")
    if official_manifest_path is not None:
        evidence.append(str(official_manifest_path))
    else:
        missing_artifacts.append("official/manifest.json")

    issues: list[str] = []
    norm_data: dict[str, Any] | None = None
    official_data: dict[str, Any] | None = None
    norm_fp: str | None = None
    official_fp: str | None = None

    if norm_path is not None:
        norm_data, err = _read_json_dict(norm_path)
        if norm_data is None:
            issues.append(err or "Không đọc được normalization_report.json.")
        else:
            if norm_data.get("mssv") != mssv:
                issues.append(
                    f"MSSV trong normalization ({norm_data.get('mssv')!r}) không khớp {mssv!r}."
                )
            if selection is not None and norm_data.get("selection_fingerprint") != selection["fingerprint"]:
                issues.append("selection_fingerprint trong normalization không khớp phạm vi đầy đủ.")
            incomplete_s2 = norm_data.get("s2_incomplete_cohorts") or []
            if incomplete_s2:
                issues.append(f"Normalization ghi nhận lô S2 chưa hoàn tất: {incomplete_s2}.")
            table_val = norm_data.get("table_validation")
            if not isinstance(table_val, dict) or table_val.get("is_valid") is not True:
                issues.append("table_validation trong normalization chưa đạt.")
            norm_fp = _extract_fingerprint(norm_data.get("evidence_fingerprint"))
            if norm_fp is None:
                issues.append("Thiếu hoặc sai định dạng evidence_fingerprint trong normalization.")

    if official_manifest_path is not None:
        official_data, err = _read_json_dict(official_manifest_path)
        if official_data is None:
            issues.append(err or "Không đọc được official/manifest.json.")
        else:
            if official_data.get("status") != "official":
                issues.append(
                    f"official/manifest.json có status={official_data.get('status')!r}, cần 'official'."
                )
            if official_data.get("mssv") != mssv:
                issues.append(
                    f"MSSV trong official/manifest.json ({official_data.get('mssv')!r}) không khớp {mssv!r}."
                )
            if (
                selection is not None
                and official_data.get("selection_fingerprint") is not None
                and official_data.get("selection_fingerprint") != selection["fingerprint"]
            ):
                issues.append("selection_fingerprint trong official/manifest.json không khớp phạm vi đầy đủ.")
            official_fp = _extract_fingerprint(official_data.get("evidence_fingerprint"))
            if official_fp is None:
                issues.append("Thiếu hoặc sai định dạng evidence_fingerprint trong official/manifest.json.")

    fp_val_norm_match: bool | None = None
    fp_norm_official_match: bool | None = None
    fp_matched_num = 0
    fp_matched_den = 0

    if validation_fp is not None and norm_fp is not None:
        fp_matched_den += 1
        fp_val_norm_match = validation_fp == norm_fp
        if fp_val_norm_match:
            fp_matched_num += 1
        else:
            issues.append(
                f"evidence_fingerprint lệch giữa validation ({validation_fp[:12]}...) "
                f"và normalization ({norm_fp[:12]}...)."
            )
    if norm_fp is not None and official_fp is not None:
        fp_matched_den += 1
        fp_norm_official_match = norm_fp == official_fp
        if fp_norm_official_match:
            fp_matched_num += 1
        else:
            issues.append(
                f"evidence_fingerprint lệch giữa normalization ({norm_fp[:12]}...) "
                f"và official ({official_fp[:12]}...)."
            )

    s2_cohorts_raw = (norm_data or {}).get("s2_cohorts")
    if isinstance(s2_cohorts_raw, dict):
        s2_total = len(s2_cohorts_raw)
        s2_complete = sum(
            1 for info in s2_cohorts_raw.values()
            if isinstance(info, dict) and info.get("status") == "complete"
        )
    else:
        s2_total = 0
        s2_complete = 0

    present_count = (1 if norm_path is not None else 0) + (
        1 if official_manifest_path is not None else 0
    )
    if issues:
        status = STATUS_FAIL
    elif missing_artifacts or validation_fp is None:
        status = STATUS_MISSING
        if missing_artifacts:
            issues.append("Thiếu artifact bắt buộc: " + ", ".join(missing_artifacts) + ".")
        if validation_fp is None:
            issues.append("Chưa đối chiếu được evidence_fingerprint vì thiếu validation hợp lệ.")
    else:
        status = STATUS_PASS

    return {
        "status": status,
        "counts": {
            "artifacts_present": _ratio(
                present_count, 2, unit="artifacts", base="normalization_and_official"
            ),
            "fingerprint_checks_passed": _ratio(
                fp_matched_num, fp_matched_den, unit="checks", base="comparable_fingerprints"
            ),
            "s2_complete_cohorts": _ratio(
                s2_complete, s2_total, unit="cohorts", base="normalization_s2_cohorts"
            ),
        },
        "evidence": evidence,
        "issues": issues,
        "details": {
            "missing_artifacts": missing_artifacts,
            "validation_evidence_fingerprint": validation_fp,
            "normalization_evidence_fingerprint": norm_fp,
            "official_evidence_fingerprint": official_fp,
            "validation_matches_normalization": fp_val_norm_match,
            "normalization_matches_official": fp_norm_official_match,
            "official_dir": str(official_dir) if official_dir else None,
        },
    }, official_dir


def _check_official_tables(
    mssv: str,
    official_dir: Path | None,
    selection: dict[str, Any] | None,
) -> dict[str, Any]:
    """Mục 4: gọi trực tiếp logic kiểm bảng của ``scripts/verify_m1_group_tables.py``."""
    assigned_count = selection["expected_count"] if selection else 0
    if official_dir is None or not (official_dir / "manifest.json").is_file():
        return {
            "status": STATUS_MISSING,
            "counts": {
                "papers_in_assigned": _ratio(0, assigned_count, unit="papers", base="assigned_ids"),
                "papers_with_venue": _ratio(0, 0, unit="papers", base="exported_papers"),
                "shards_verified": _ratio(0, 0, unit="shards", base="official_manifest_shards"),
            },
            "evidence": [],
            "issues": ["Thiếu thư mục official/ để kiểm tra bảng."],
            "details": {},
        }

    manifest_path = official_dir / "manifest.json"
    evidence = [str(manifest_path)]
    problems: list[str] = []

    try:
        manifest, rows, member_problems = group_verifier._read_member(mssv, official_dir)
    except (OSError, ValueError, KeyError) as exc:
        return {
            "status": STATUS_FAIL,
            "counts": {
                "papers_in_assigned": _ratio(0, assigned_count, unit="papers", base="assigned_ids"),
                "papers_with_venue": _ratio(0, 0, unit="papers", base="exported_papers"),
                "shards_verified": _ratio(0, 0, unit="shards", base="official_manifest_shards"),
            },
            "evidence": evidence,
            "issues": [f"Không đọc được bộ official ({type(exc).__name__}: {exc})."],
            "details": {},
        }

    problems.extend(member_problems)
    if manifest.get("tables_contract") != group_verifier.TABLES_CONTRACT:
        problems.append(
            f"tables_contract là {manifest.get('tables_contract')!r}, "
            f"cần {group_verifier.TABLES_CONTRACT!r}."
        )

    total_shards = 0
    verified_shards = 0
    shards_map = manifest.get("shards") if isinstance(manifest.get("shards"), dict) else {}
    for table in group_verifier.TABLES:
        entries = shards_map.get(table) or []
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                    continue
                total_shards += 1
                shard_path = (official_dir / entry["path"]).resolve()
                if not shard_path.is_relative_to(official_dir.resolve()):
                    problems.append(f"{mssv}: đường dẫn shard thoát khỏi official: {entry['path']}")
                    continue
                evidence.append(str(shard_path))
                if not any(entry["path"] in p for p in member_problems):
                    verified_shards += 1

    declared_rows = manifest.get("rows")
    if isinstance(declared_rows, dict):
        for table in group_verifier.TABLES:
            if table in declared_rows and declared_rows[table] != len(rows[table]):
                problems.append(
                    f"{mssv}: tổng dòng {table} ({len(rows[table])}) "
                    f"không khớp manifest ({declared_rows[table]})."
                )

    assigned_ids: set[str] | None = None
    try:
        assigned_ids = group_verifier._member_ids(mssv)
    except ValueError as exc:
        problems.append(str(exc))

    if assigned_ids is not None:
        table_check = group_verifier.validate_tables(
            rows["papers"], rows["references"], expected_ids=assigned_ids
        )
        if not table_check["is_valid"]:
            problems.append(f"{mssv}: table validation {table_check['issue_counts']}")
        assigned_denom = len(assigned_ids)
    else:
        assigned_denom = 0

    papers_count = len(rows["papers"])
    references_count = len(rows["references"])
    papers_with_venue = sum(row.get("venue") is not None for row in rows["papers"])

    return {
        "status": STATUS_PASS if not problems else STATUS_FAIL,
        "counts": {
            "papers_in_assigned": _ratio(
                papers_count, assigned_denom, unit="papers", base="assigned_ids"
            ),
            "papers_with_venue": _ratio(
                papers_with_venue, papers_count, unit="papers", base="exported_papers"
            ),
            "references_per_paper": _ratio(
                references_count, papers_count, unit="references_per_paper", base="exported_papers"
            ),
            "shards_verified": _ratio(
                verified_shards, total_shards, unit="shards", base="official_manifest_shards"
            ),
        },
        "evidence": evidence,
        "issues": problems,
        "details": {
            "official_dir": str(official_dir),
            "code_commit": manifest.get("code_commit"),
            "tables_contract": manifest.get("tables_contract"),
            "evidence_fingerprint": manifest.get("evidence_fingerprint"),
            "papers_rows": papers_count,
            "references_rows": references_count,
            "source_exceptions_count": len(manifest.get("source_exceptions") or {}),
        },
    }


def evaluate_member_readiness(
    drive_root: str | Path,
    mssv: str,
    *,
    config_path: Path = DEFAULT_CONFIG_PATH,
) -> dict[str, Any]:
    """Đánh giá sẵn sàng bàn giao M1 cho một thành viên (không ghi vào drive_root)."""
    clean_mssv = mssv.strip()
    resolved_input = Path(drive_root).expanduser().resolve()
    member_root, root_kind = _resolve_member_root(resolved_input, clean_mssv)
    layout = DriveLayout(member_root)

    scope_check, selection = _check_scope(clean_mssv, config_path=config_path)
    validation_check, _validation_data, validation_fp = _check_validation(
        layout, clean_mssv, selection
    )
    norm_export_check, official_dir = _check_normalization_and_export(
        layout, clean_mssv, selection, validation_fp
    )
    official_tables_check = _check_official_tables(clean_mssv, official_dir, selection)

    checks = {
        "scope": scope_check,
        "validation": validation_check,
        "normalization_and_export": norm_export_check,
        "official_tables": official_tables_check,
    }
    statuses = {name: check["status"] for name, check in checks.items()}
    failed_checks = [name for name, st in statuses.items() if st == STATUS_FAIL]
    missing_checks = [name for name, st in statuses.items() if st == STATUS_MISSING]
    passed_checks = [name for name, st in statuses.items() if st == STATUS_PASS]

    if len(passed_checks) == len(checks):
        verdict = VERDICT_READY
    elif failed_checks:
        verdict = VERDICT_NOT_READY
    else:
        verdict = VERDICT_INCOMPLETE

    return {
        "schema_version": SCHEMA_VERSION,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "mssv": clean_mssv,
        "drive_root_input": str(resolved_input),
        "member_root": str(member_root),
        "member_root_kind": root_kind,
        "verdict": verdict,
        "ready": verdict == VERDICT_READY,
        "summary": {
            "checks_passed": _ratio(
                len(passed_checks), len(checks), unit="checks", base="readiness_checks"
            ),
            "passed_checks": passed_checks,
            "failed_checks": failed_checks,
            "missing_checks": missing_checks,
        },
        "checks": checks,
    }


def format_readiness_summary(report: dict[str, Any]) -> str:
    """Định dạng tóm tắt tiếng Việt ngắn gọn để in ra terminal."""
    lines = [
        f"M1 Readiness — MSSV {report['mssv']}: {report['verdict']}",
        f"Thư mục thành viên: {report['member_root']} ({report['member_root_kind']})",
    ]
    labels = {
        "scope": "1. Phạm vi (config)",
        "validation": "2. Kiểm định (validation)",
        "normalization_and_export": "3. Chuẩn hóa & Official export",
        "official_tables": "4. Xác minh bảng official",
    }
    for key, label in labels.items():
        check = report["checks"][key]
        lines.append(f"- {label}: {check['status'].upper()}")
        for issue in check.get("issues") or []:
            lines.append(f"    * {issue}")
        if key == "validation":
            blocked = check.get("blocked_ids") or []
            if blocked:
                lines.append(f"    * ID bị chặn ({len(blocked)}):")
                for item in blocked[:10]:
                    reasons = "; ".join(item["reasons"])
                    lines.append(f"      - {item['arxiv_id']}: {reasons}")
                if len(blocked) > 10:
                    lines.append(f"      ... còn {len(blocked) - 10} ID khác (xem --json).")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    """Khởi tạo parser CLI cho ``scripts.m1_readiness``."""
    parser = argparse.ArgumentParser(
        prog="python -m scripts.m1_readiness",
        description="Kiểm tra sẵn sàng bàn giao M1 của một thành viên (chỉ đọc, ngoại tuyến).",
    )
    parser.add_argument(
        "--drive-root",
        required=True,
        type=Path,
        help="Thư mục Drive của nhóm hoặc của riêng thành viên.",
    )
    parser.add_argument(
        "--mssv",
        required=True,
        help="Mã số sinh viên cần kiểm tra (ví dụ: 24120260).",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        type=Path,
        default=None,
        help="Ghi báo cáo JSON chi tiết ra đường dẫn này (ngoài drive-root).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Điểm vào CLI: 0=READY, 1=NOT_READY/INCOMPLETE, 2=lỗi dùng lệnh."""
    parser = build_parser()
    args = parser.parse_args(argv)

    mssv = args.mssv.strip()
    if not mssv:
        parser.error("--mssv không được để trống.")
    drive_root = args.drive_root.expanduser()
    if not drive_root.exists() or not drive_root.is_dir():
        parser.error(f"--drive-root không tồn tại hoặc không phải thư mục: {drive_root}")

    if args.json_output is not None:
        out_path = args.json_output.expanduser()
        if out_path.resolve().is_relative_to(drive_root.resolve()):
            parser.error("--json phải nằm ngoài --drive-root để không ghi vào thư mục Drive.")

    report = evaluate_member_readiness(drive_root, mssv)
    if args.json_output is not None:
        out_path = args.json_output.expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(format_readiness_summary(report))
    return 0 if report["verdict"] == VERDICT_READY else 1


if __name__ == "__main__":
    raise SystemExit(main())
