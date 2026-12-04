"""Kiểm thử lệnh kiểm sẵn sàng bàn giao M1 cho một thành viên."""
from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest

from scripts import m1_readiness
from src.m1.phases.audit import VALIDATION_RULES_VERSION
from src.m1.phases.common import PHASE_SCHEMA_VERSION, build_member_selection
from src.m1.storage.corpus import _atomic_json
from src.m1.storage.layout import DriveLayout
from src.m1.tables.export import export_to_parquet
from src.m1.tables.projection import TABLES_CONTRACT, file_sha256, validate_tables, write_table_shards

MSSV = "24120260"
FP_A = "a" * 64
FP_B = "b" * 64
COMMIT_SHA = "5" * 40


def _paper_row(arxiv_id: str, venue: str | None = "NeurIPS") -> dict:
    return {
        "arxiv_id": arxiv_id,
        "title": f"Paper {arxiv_id}",
        "authors": ["Author One"],
        "submission_date": "2025-01-05",
        "revised_dates": [],
        "venue": venue,
    }


def _ref_row(arxiv_id: str) -> dict:
    return {
        "arxiv_id": arxiv_id,
        "ref_arxiv_id": "hep-th/9901001",
        "ref_title": "Reference Title",
        "ref_authors": ["Ref Author"],
        "ref_submission_date": "1999-01-01",
        "ref_s2_id": "s2-ref-1",
    }


def _build_member_drive(
    tmp_path: Path,
    *,
    mssv: str = MSSV,
    validation_fp: str = FP_A,
    normalization_fp: str = FP_A,
    official_fp: str = FP_A,
    include_official: bool = True,
    include_normalization: bool = True,
    blocked_id: str | None = None,
    validation_scope: str | None = None,
) -> tuple[Path, Path]:
    """Dựng thư mục Drive giả bằng chính layout và writer của repo."""
    group_root = tmp_path / "drive_group"
    member_root = group_root / mssv
    layout = DriveLayout(member_root)
    selection = build_member_selection(mssv)
    expected_ids = [aid for _, aid in selection["pairs"]]
    ready_ids = expected_ids[:2]

    papers_val: dict[str, dict] = {}
    for aid in expected_ids:
        if aid in ready_ids:
            papers_val[aid] = {
                "source_status": "found_source_complete",
                "metadata_status": "complete",
                "corpus_metadata_status": "partial",
                "metadata_missing_fields": [],
                "s2_metadata_status": "found",
                "references_status": "complete",
                "version_count": 1,
            }
        else:
            papers_val[aid] = {
                "source_status": "not_found",
                "metadata_status": "missing",
                "corpus_metadata_status": "missing",
                "metadata_missing_fields": None,
                "s2_metadata_status": "not_found",
                "references_status": "not_found",
                "version_count": 0,
            }

    ready_m3 = list(ready_ids)
    if blocked_id is not None:
        papers_val[blocked_id] = {
            "source_status": "found_source_complete",
            "metadata_status": "partial",
            "corpus_metadata_status": "partial",
            "metadata_missing_fields": ["version_history"],
            "s2_metadata_status": "found",
            "references_status": "complete",
            "version_count": 1,
        }
        ready_m3 = [aid for aid in ready_m3 if aid != blocked_id]

    val_path = layout.validation_report(selection)
    val_path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_json(
        val_path,
        {
            "schema_version": PHASE_SCHEMA_VERSION,
            "stage": "validation",
            "status": "completed",
            "rules_version": VALIDATION_RULES_VERSION,
            "mssv": mssv,
            "selection_fingerprint": selection["fingerprint"],
            "scope": validation_scope or selection["scope"],
            "expected_id_count": selection["expected_count"],
            "papers": papers_val,
            "ready_for_m2": list(ready_ids),
            "ready_for_m3": ready_m3,
            "source_exceptions": {},
            "status_counts": {},
            "evidence_fingerprint": {"sha256": validation_fp, "cohorts": {}},
            "code_commit": COMMIT_SHA,
            "cohorts": {},
            "issues": [],
            "completed_cohorts": list(selection["cohorts"]),
            "updated_at": "2026-12-03T01:00:00+00:00",
        },
    )

    paper_rows = [_paper_row(aid) for aid in ready_ids]
    ref_rows = [_ref_row(ready_ids[0])]
    table_check = validate_tables(paper_rows, ref_rows, expected_ids=expected_ids)
    assert table_check["is_valid"]

    working_dir = layout.tables_dir(selection) / "working"
    if include_normalization:
        working_dir.mkdir(parents=True, exist_ok=True)
        export_to_parquet(paper_rows, working_dir / "papers.parquet")
        export_to_parquet(ref_rows, working_dir / "references.parquet")
        files = {
            name: {
                "bytes": (working_dir / name).stat().st_size,
                "sha256": file_sha256(working_dir / name),
            }
            for name in ("papers.parquet", "references.parquet")
        }
        _atomic_json(
            working_dir / "normalization_report.json",
            {
                "stage": "normalization",
                "is_working_data": True,
                "tables_contract": TABLES_CONTRACT,
                "selection_fingerprint": selection["fingerprint"],
                "mssv": mssv,
                "code_commit": COMMIT_SHA,
                "evidence_fingerprint": {"sha256": normalization_fp, "cohorts": {}},
                "created_at": "2026-12-03T01:10:00+00:00",
                "papers_count": len(paper_rows),
                "references_count": len(ref_rows),
                "output_dir": str(working_dir),
                "files": files,
                "excluded_ids": sorted(set(expected_ids) - set(ready_ids)),
                "excluded_reasons": {},
                "s2_cohorts": {str(c): {"status": "complete"} for c in selection["cohorts"]},
                "s2_incomplete_cohorts": [],
                "table_validation": table_check,
            },
        )

    if include_official:
        official_dir = layout.tables_dir(selection) / "official"
        shards = {
            "papers": write_table_shards(paper_rows, "papers", official_dir / "data"),
            "references": write_table_shards(ref_rows, "references", official_dir / "data"),
        }
        _atomic_json(
            official_dir / "manifest.json",
            {
                "status": "official",
                "tables_contract": TABLES_CONTRACT,
                "mssv": mssv,
                "selection_fingerprint": selection["fingerprint"],
                "evidence_fingerprint": official_fp,
                "code_commit": COMMIT_SHA,
                "validation_report": str(val_path),
                "source_exceptions": {},
                "rows": {"papers": len(paper_rows), "references": len(ref_rows)},
                "shards": shards,
                "created_at": "2026-12-03T01:20:00+00:00",
            },
        )

    return group_root, member_root


def _snapshot_tree(root: Path) -> list[tuple[str, int]]:
    return sorted(
        (str(p.relative_to(root)), p.stat().st_size)
        for p in root.rglob("*")
        if p.is_file()
    )


def test_ready_member_passes_from_group_and_member_roots_without_writes(tmp_path: Path):
    group_root, member_root = _build_member_drive(tmp_path)
    before = _snapshot_tree(group_root)
    json_out = tmp_path / "readiness_report.json"

    exit_code = m1_readiness.main(
        ["--drive-root", str(group_root), "--mssv", MSSV, "--json", str(json_out)]
    )
    assert exit_code == 0
    assert _snapshot_tree(group_root) == before

    report = json.loads(json_out.read_text(encoding="utf-8"))
    assert report["verdict"] == "READY"
    assert report["ready"] is True
    assert report["member_root_kind"] == "group_drive_root"
    for check in report["checks"].values():
        assert check["status"] == "pass"
        assert check["evidence"]
    assert report["checks"]["scope"]["counts"]["cohorts"]["denominator"] == 50
    assert report["checks"]["validation"]["counts"]["blocked"]["numerator"] == 0
    assert report["checks"]["validation"]["counts"]["ready_for_m3"]["denominator"] == 5000

    # Truyền trực tiếp thư mục thành viên cũng cho cùng kết luận READY.
    member_report = m1_readiness.evaluate_member_readiness(member_root, MSSV)
    assert member_report["verdict"] == "READY"
    assert member_report["member_root_kind"] == "member_drive_root"
    assert _snapshot_tree(group_root) == before


def test_not_ready_when_id_blocked_missing_version_history(tmp_path: Path):
    selection = build_member_selection(MSSV)
    blocked_aid = selection["pairs"][1][1]
    group_root, _ = _build_member_drive(tmp_path, blocked_id=blocked_aid)
    json_out = tmp_path / "blocked.json"

    exit_code = m1_readiness.main(
        ["--drive-root", str(group_root), "--mssv", MSSV, "--json", str(json_out)]
    )
    assert exit_code == 1
    report = json.loads(json_out.read_text(encoding="utf-8"))
    assert report["verdict"] == "NOT_READY"
    assert report["ready"] is False
    val_check = report["checks"]["validation"]
    assert val_check["status"] == "fail"
    assert val_check["counts"]["blocked"]["numerator"] == 1
    assert val_check["counts"]["blocked"]["denominator"] == 5000
    assert len(val_check["blocked_ids"]) == 1
    entry = val_check["blocked_ids"][0]
    assert entry["arxiv_id"] == blocked_aid
    assert "metadata_missing_fields=version_history" in entry["reasons"]
    assert "metadata_status=partial" in entry["reasons"]


def test_incomplete_when_official_export_missing(tmp_path: Path):
    group_root, _ = _build_member_drive(tmp_path, include_official=False)
    json_out = tmp_path / "incomplete.json"

    exit_code = m1_readiness.main(
        ["--drive-root", str(group_root), "--mssv", MSSV, "--json", str(json_out)]
    )
    assert exit_code == 1
    report = json.loads(json_out.read_text(encoding="utf-8"))
    assert report["verdict"] == "INCOMPLETE"
    assert report["ready"] is False
    assert report["checks"]["scope"]["status"] == "pass"
    assert report["checks"]["validation"]["status"] == "pass"
    assert report["checks"]["normalization_and_export"]["status"] == "missing"
    assert report["checks"]["official_tables"]["status"] == "missing"
    assert report["checks"]["official_tables"]["counts"]["shards_verified"]["rate"] is None


def test_not_ready_when_evidence_fingerprint_mismatch(tmp_path: Path):
    group_root, _ = _build_member_drive(
        tmp_path, validation_fp=FP_A, normalization_fp=FP_B, official_fp=FP_B
    )
    json_out = tmp_path / "fp_mismatch.json"

    exit_code = m1_readiness.main(
        ["--drive-root", str(group_root), "--mssv", MSSV, "--json", str(json_out)]
    )
    assert exit_code == 1
    report = json.loads(json_out.read_text(encoding="utf-8"))
    assert report["verdict"] == "NOT_READY"
    norm_check = report["checks"]["normalization_and_export"]
    assert norm_check["status"] == "fail"
    assert norm_check["details"]["validation_matches_normalization"] is False
    assert any("evidence_fingerprint lệch" in issue for issue in norm_check["issues"])


def test_not_ready_when_official_shard_corrupted(tmp_path: Path):
    group_root, member_root = _build_member_drive(tmp_path)
    shard = next((member_root / "07_tables").glob("*/official/data/papers/*.parquet"))
    shard.write_bytes(shard.read_bytes() + b"corrupt")

    report = m1_readiness.evaluate_member_readiness(group_root, MSSV)
    assert report["verdict"] == "NOT_READY"
    assert report["checks"]["official_tables"]["status"] == "fail"
    assert any("checksum" in issue for issue in report["checks"]["official_tables"]["issues"])


def test_unknown_mssv_and_zero_denominator_rates_are_null(tmp_path: Path):
    drive_root = tmp_path / "empty_drive"
    drive_root.mkdir()
    report = m1_readiness.evaluate_member_readiness(drive_root, "99999999")
    assert report["verdict"] == "NOT_READY"
    assert report["checks"]["scope"]["status"] == "fail"
    assert report["checks"]["scope"]["counts"]["cohorts"]["denominator"] == 0
    assert report["checks"]["scope"]["counts"]["cohorts"]["rate"] is None


def test_wrong_validation_scope_fails(tmp_path: Path):
    group_root, _ = _build_member_drive(
        tmp_path, validation_scope="member_subset_same_pipeline"
    )
    report = m1_readiness.evaluate_member_readiness(group_root, MSSV)
    assert report["verdict"] == "NOT_READY"
    assert report["checks"]["validation"]["status"] == "fail"
    assert any("member_full_assignment" in i for i in report["checks"]["validation"]["issues"])


def test_cli_usage_errors_return_exit_code_2(tmp_path: Path):
    with pytest.raises(SystemExit) as missing_args:
        m1_readiness.main([])
    assert missing_args.value.code == 2

    with pytest.raises(SystemExit) as missing_root:
        m1_readiness.main(["--drive-root", str(tmp_path / "nonexistent"), "--mssv", MSSV])
    assert missing_root.value.code == 2

    group_root, _ = _build_member_drive(tmp_path)
    with pytest.raises(SystemExit) as json_inside_drive:
        m1_readiness.main(
            [
                "--drive-root",
                str(group_root),
                "--mssv",
                MSSV,
                "--json",
                str(group_root / "forbidden.json"),
            ]
        )
    assert json_inside_drive.value.code == 2
    assert not (group_root / "forbidden.json").exists()
    shutil.rmtree(group_root)
