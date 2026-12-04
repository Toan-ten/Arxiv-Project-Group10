"""Kiểm công cụ khóa snapshot dev M3 (M3-V2-01)."""
from __future__ import annotations

import csv
import hashlib
import json

import pytest

from scripts import build_m3_dev_snapshot as builder

COLUMNS = ["member_id", "arxiv_id", "has_paper", "reference_count", "bibtex_count", "element_count",
           "hierarchy_edge_count", "coverage_group", "structurally_eligible", "m1_references_status",
           "m1_metadata_status", "m1_ready_for_m3", "source_status"]


def article(member, aid, group, has_paper=True, refs="complete"):
    return {"member_id": member, "arxiv_id": aid, "has_paper": str(has_paper), "reference_count": "1",
            "bibtex_count": "1", "element_count": "1", "hierarchy_edge_count": "1", "coverage_group": group,
            "structurally_eligible": str(group == "both"), "m1_references_status": refs,
            "m1_metadata_status": "partial", "m1_ready_for_m3": "False", "source_status": "complete_five_tables"}


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    monkeypatch.setattr(builder, "ASSIGNED_PER_MEMBER", 3)
    audit = tmp_path / "audit"
    audit.mkdir()
    rows = [article("A", "2501.00001", "both"), article("A", "2501.00002", "neither", has_paper=False),
            article("A", "2501.00003", "references_only", refs="missing"),
            article("B", "2502.00001", "both"), article("B", "2502.00002", "bibtex_only"),
            article("B", "2502.00003", "both")]
    with (audit / "group_input_articles.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    table_rows = {"papers": 3, "references": 2, "elements": 1, "hierarchy": 1, "bibtex": 2}
    quality = {"member_reports": [
        {"member_id": "A", "table_rows": table_rows, "m1_ready_for_m3_count": 0, "integrity_errors": {},
         "field_quality": {"papers": {"venue": {"rows": 2, "null": 2}}}},
        {"member_id": "B", "table_rows": table_rows, "m1_ready_for_m3_count": None,
         "integrity_errors": {"bibtex_empty_key": 1},
         "integrity_examples": {"bibtex_empty_key": [{"key": "('2502.00002', '')"}]},
         "field_quality": {"references": {"ref_title": {"rows": 2, "control_character": 1}}}}],
        "schema_differences": {"papers": [], "bibtex": ["B"]},
        "dictionary_type_differences": ["B.bibtex.entry_type"],
        "required_fields_declared_nullable": ["A.papers.arxiv_id"]}
    (audit / "group_input_quality.json").write_text(json.dumps(quality), encoding="utf-8")
    manifest = {"code": {"python": "3.x"}, "shards": [{"member_id": "A"}, {"member_id": "B"}, {"member_id": "B"}]}
    (audit / "group_input_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    sources = tmp_path / "sources.json"
    sources.write_text(json.dumps({"members": [
        {"member_id": "A", "name": "An", "first_arxiv_id": "2501.00001", "last_arxiv_id": "2501.00003",
         "source_kind": "huggingface", "repo": "x/a", "revision": "r1"},
        {"member_id": "B", "name": "Bình", "first_arxiv_id": "2502.00001", "last_arxiv_id": "2502.00003",
         "source_kind": "google_drive_m1_working", "source_fingerprint": "f" * 64}]}), encoding="utf-8")
    output = tmp_path / "out"
    output.mkdir()
    verification = output / "verification.json"
    verification.write_text(json.dumps({"passed": True, "shards_expected": 3,
                                        "checks_passed": {"sha256": 3}}), encoding="utf-8")
    coverage = tmp_path / "coverage.csv"
    coverage.write_text("arxiv_id,version,status,bibliography_status,error\n"
                        "2502.00001,1,success,bibtex,\n2502.00003,1,success,bibtex,\n"
                        "2502.00003,2,parse_error,bibtex,Unsupported prose command: \\ac\n", encoding="utf-8")
    return {"sources": sources, "snapshot": tmp_path / "snap", "audit": audit, "verification": verification,
            "output": output, "coverage": {"B": coverage}, "repo": tmp_path}


def run(inputs):
    return builder.build(inputs["sources"], inputs["snapshot"], inputs["audit"], inputs["verification"],
                         inputs["output"], inputs["coverage"], inputs["repo"])


def test_builds_manifest_articles_and_checksums(inputs):
    manifest = run(inputs)
    out = inputs["output"]
    assert manifest["provisional"] is True and manifest["assigned_positions"] == 6
    assert [m["shards"] for m in manifest["members"]] == [1, 2]
    rows = list(csv.DictReader((out / "articles_by_member" / "A.csv").open(encoding="utf-8")))
    assert [r["missing_reason"] for r in rows] == [
        "", "no_papers_row;no_bibtex_and_no_reference_rows", "no_bibtex_rows"]
    elig = json.loads((out / "eligibility_summary.json").read_text(encoding="utf-8"))
    assert elig["B"]["structurally_eligible"] == 2 and elig["B"]["automatic_quota_with_5_manual"] == 0
    for line in (out / "checksums.sha256").read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == digest
    assert "verification.json" in (out / "checksums.sha256").read_text(encoding="utf-8")


def test_known_issues_cover_each_reported_problem(inputs):
    run(inputs)
    issues = json.loads((inputs["output"] / "known_issues.json").read_text(encoding="utf-8"))["issues"]
    codes = {(i["code"], tuple(i["members"])) for i in issues}
    assert {("papers_row_missing", ("A",)), ("venue_all_null", ("A",)), ("m1_validation_not_ready", ("A",)),
            ("bibtex_empty_key", ("B",)), ("control_character", ("B",)), ("m1_validation_absent", ("B",)),
            ("schema_differs_across_members", ("B",)), ("required_key_declared_nullable", ("A",)),
            ("m1_references_missing", ("A",))} <= codes
    missing = next(i for i in issues if i["code"] == "papers_row_missing")
    assert missing["examples"] == ["2501.00002"]


def test_version_status_counts_papers_with_all_versions_success(inputs):
    run(inputs)
    status = json.loads((inputs["output"] / "m2_version_status.json").read_text(encoding="utf-8"))
    assert status["A"]["version_status"] == "unknown"
    assert status["B"]["all_versions_success_ids"] == ["2502.00001"]
    assert status["B"]["top_error_kinds"] == {"Unsupported prose command": 1}


def test_refuses_failed_verification_and_non_empty_output(inputs):
    inputs["verification"].write_text(json.dumps({"passed": False}), encoding="utf-8")
    with pytest.raises(SystemExit, match="Verification"):
        run(inputs)
    inputs["verification"].write_text(json.dumps({"passed": True, "shards_expected": 0, "checks_passed": {}}),
                                      encoding="utf-8")
    (inputs["output"] / "old.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit, match="thư mục mới"):
        run(inputs)
