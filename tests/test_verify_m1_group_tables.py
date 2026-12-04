"""Kiểm nhóm cho bốn bộ bảng M1 chính thức."""
from __future__ import annotations

import json

import pytest

from scripts import verify_m1_group_tables as verifier
from scripts.m1_final_runtimes import load_final_runtimes
from src.m1.tables.projection import TABLES_CONTRACT, write_table_shards

RUNTIMES = load_final_runtimes()

FIRST_IDS = {"24120010": "2508.07872", "24120035": "2507.16659",
             "24120232": "2502.08235", "24120260": "2501.02642"}


def paper(aid):
    return {"arxiv_id": aid, "title": "T", "authors": ["A"], "submission_date": "2025-01-05",
            "revised_dates": [], "venue": None}


def official(root, mssv, *, commit=None, papers=None, refs=None):
    aid = FIRST_IDS[mssv]
    commit = RUNTIMES.member_runtime(mssv) if commit is None else commit
    papers = [paper(aid)] if papers is None else papers
    refs = ([{"arxiv_id": aid, "ref_arxiv_id": "hep-th/9901001", "ref_title": "R", "ref_authors": None,
              "ref_submission_date": None, "ref_s2_id": None}] if refs is None else refs)
    root.mkdir(parents=True)
    shards = {"papers": write_table_shards(papers, "papers", root / "data"),
              "references": write_table_shards(refs, "references", root / "data")}
    (root / "manifest.json").write_text(json.dumps({
        "status": "official", "mssv": mssv, "tables_contract": TABLES_CONTRACT,
        "code_commit": commit, "evidence_fingerprint": "f" * 64, "source_exceptions": {},
        "shards": shards}), encoding="utf-8")
    return root


@pytest.fixture
def roots(tmp_path):
    return {mssv: official(tmp_path / mssv, mssv) for mssv in verifier.EXPECTED_MEMBERS}


def test_four_consistent_members_pass(roots):
    report = verifier.verify(roots)
    assert report["status"] == "PASS", report["problems"]
    assert report["totals"] == {"papers": 4, "references": 4}
    assert report["members"]["24120260"]["absent_assigned_ids"] == 4999


def test_missing_member_fails(roots):
    roots.pop("24120035")
    report = verifier.verify(roots)
    assert report["status"] == "FAIL" and "missing members" in report["problems"][0]


def test_different_code_commit_fails(roots, tmp_path):
    roots["24120010"] = official(tmp_path / "other", "24120010", commit="d" * 40)
    assert any("code_commit" in p for p in verifier.verify(roots)["problems"])


def test_member_runtimes_may_differ_but_must_match_own_declaration(roots, tmp_path):
    """24120035 xuất ở f08804f, ba người còn lại ở 1fb4f6f: hợp lệ theo config."""
    assert len({RUNTIMES.member_runtime(m) for m in verifier.EXPECTED_MEMBERS}) > 1
    assert verifier.verify(roots)["status"] == "PASS"
    swapped = RUNTIMES.member_runtime("24120035")
    roots["24120010"] = official(tmp_path / "swapped", "24120010", commit=swapped)
    report = verifier.verify(roots)
    assert report["status"] == "FAIL"
    assert any(p.startswith("24120010: code_commit") for p in report["problems"])


def test_tampered_shard_fails(roots):
    shard = next((roots["24120232"] / "data" / "papers").glob("*.parquet"))
    shard.write_bytes(shard.read_bytes() + b"x")
    assert any("checksum" in p for p in verifier.verify(roots)["problems"])


def test_out_of_range_paper_fails(roots, tmp_path):
    roots["24120260"] = official(tmp_path / "bad", "24120260", papers=[paper("2508.07872")], refs=[])
    problems = verifier.verify(roots)["problems"]
    assert any("paper_out_of_scope" in p for p in problems)
    assert any("exported by" in p for p in problems)


def test_cli_exit_code_and_report(roots, tmp_path):
    output = tmp_path / "report.json"
    args = [f"--member={m}={p}" for m, p in roots.items()] + ["--output", str(output)]
    assert verifier.main(args) == 0
    assert json.loads(output.read_text(encoding="utf-8"))["status"] == "PASS"
