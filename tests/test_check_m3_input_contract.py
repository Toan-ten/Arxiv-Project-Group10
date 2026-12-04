"""Kiểm hợp đồng đầu vào M3 (m3-input-contract-v1) trên gói M2 nhỏ."""
from __future__ import annotations

import csv
import hashlib
import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from scripts import check_m3_input_contract as contract

AID = "2501.02643"  # thuộc dải 24120260
MEMBER = "24120260"


def bib(key, title="T", aid=AID):
    return {"arxiv_id": aid, "citation_key": key, "entry_type": "article", "title": title, "authors": ["A"],
            "year": 2020, "doi": None, "journal": None, "url": None}


def write(path, rows, table, schema=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows, schema=schema or contract.canonical_schemas()[table]), path)


def package(root, bibtex, *, aliases=(), elements=None, hierarchy=None, coverage_ids=None, schema=None):
    elements = elements if elements is not None else [
        {"element_id": "r", "arxiv_id": AID, "kind": "document", "content": "root"},
        {"element_id": "e", "arxiv_id": AID, "kind": "sentence", "content": "x"}]
    hierarchy = hierarchy if hierarchy is not None else [
        {"arxiv_id": AID, "version": 1, "element_id": "e", "parent_id": "r"}]
    write(root / "data/elements/part-0.parquet", elements, "elements")
    write(root / "data/hierarchy/part-0.parquet", hierarchy, "hierarchy")
    write(root / "data/bibtex/part-0.parquet", bibtex, "bibtex", schema)
    ids = coverage_ids if coverage_ids is not None else [aid for m, aid in contract.iter_assigned_ids() if m == MEMBER]
    (root / "coverage_by_version.csv").write_text(
        "arxiv_id,version,status\n" + "".join(f"{aid},1,success\n" for aid in ids), encoding="utf-8")
    with (root / "key_aliases.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(contract.ALIAS_COLUMNS)
        writer.writerows(aliases)
    sums = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}
    (root / "checksums.json").write_text(json.dumps(sums), encoding="utf-8")
    return root


def codes(result):
    return {v["code"] for v in result["violations"]}


def test_valid_package_passes(tmp_path):
    result = contract.check_package(MEMBER, package(tmp_path / "p", [bib("a"), bib("b")]))
    assert result["status"] == "PASS", result["violations"]
    assert result["version_status_counts"] == {"success": 5000}


def test_alias_rename_migrates_label_and_content_change_needs_review(tmp_path):
    base = tmp_path / "base"
    write(base / "part-0.parquet", [bib("old"), bib("same"), bib("edit")], "bibtex")
    pkg = package(tmp_path / "p", [bib("new"), bib("same"), bib("edit", title="T2")],
                  aliases=[(AID, 1, "old", "new", "rename")])
    labels = tmp_path / "labels.csv"
    labels.write_text(f"arxiv_id,citation_key\n{AID},old\n{AID},same\n{AID},edit\n", encoding="utf-8")
    result = contract.check_package(MEMBER, pkg, base, labels)
    assert result["status"] == "PASS"
    assert result["entry_diff_counts"] == {"content_changed": 1, "renamed": 1}
    assert result["labels"]["migrate_by_alias"] == [{"arxiv_id": AID, "old_key": "old", "new_key": "new"}]
    assert result["labels"]["review"] == [{"arxiv_id": AID, "citation_key": "edit", "reason": "content_changed"}]


def test_removed_and_ambiguous_keys_need_review(tmp_path):
    base = tmp_path / "base"
    write(base / "part-0.parquet", [bib("gone"), bib("split")], "bibtex")
    pkg = package(tmp_path / "p", [bib("s1"), bib("s2")],
                  aliases=[(AID, 1, "split", "s1", "x"), (AID, 2, "split", "s2", "x")])
    labels = tmp_path / "labels.csv"
    labels.write_text(f"arxiv_id,citation_key\n{AID},gone\n{AID},split\n", encoding="utf-8")
    review = contract.check_package(MEMBER, pkg, base, labels)["labels"]["review"]
    assert [(r["citation_key"], r["reason"]) for r in review] == [("gone", "removed"), ("split", "ambiguous_alias")]


@pytest.mark.parametrize("mutate, expected", [
    (lambda root: (root / "data/bibtex/part-0.parquet").write_bytes(b"x"), "checksum_mismatch"),
    (lambda root: (root / "key_aliases.csv").unlink(), "missing_file"),
])
def test_tampered_or_incomplete_package_fails(tmp_path, mutate, expected):
    root = package(tmp_path / "p", [bib("a")])
    mutate(root)
    result = contract.check_package(MEMBER, root)
    assert result["status"] == "FAIL" and expected in codes(result)


def test_schema_keys_scope_and_hierarchy_violations(tmp_path):
    loose = pa.schema([pa.field(f.name, pa.string() if f.name == "entry_type" else f.type, True)
                       for f in contract.canonical_schemas()["bibtex"]])
    result = contract.check_package(MEMBER, package(
        tmp_path / "p", [bib(""), bib("a"), bib("a"), bib("z", aid="2508.07872")], schema=loose,
        hierarchy=[{"arxiv_id": AID, "version": 1, "element_id": "e", "parent_id": "missing"}],
        coverage_ids=[AID]))
    assert {"schema_mismatch", "empty_key", "duplicate_bibtex_key", "arxiv_id_out_of_scope",
            "hierarchy_dangling_element", "coverage_missing_ids"} <= codes(result)


def test_alias_to_unknown_key_fails(tmp_path):
    result = contract.check_package(MEMBER, package(tmp_path / "p", [bib("a")],
                                                    aliases=[(AID, 1, "old", "nowhere", "x")]))
    assert "alias_target_missing" in codes(result)
