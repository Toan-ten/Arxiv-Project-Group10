"""ADR-006: dangling citations kept literal; competing BibTeX fields settled by rule."""
import copy

import pytest

from scripts import m2_b2_audit as audit
from scripts import m2_b2_release as release
from scripts import m2_final_export as final
from src.m2.parser import parse_versions

AID = "2501.00001"
MSSV = "24120260"


def _version(root, body, bib):
    root.mkdir(parents=True)
    (root / "main.tex").write_text(
        "\\documentclass{article}\n\\begin{document}\n" + body
        + "\n\\bibliography{refs}\n\\end{document}\n", encoding="utf-8")
    (root / "refs.bib").write_text(bib, encoding="utf-8")
    return root


BIB_A = "@article{a, title={Alpha}, author={X, Y}, year={2020}}\n"


def _audited(payload):
    for record in payload["versions"]:
        record.update(arxiv_id=AID, mssv=MSSV)
    rows = [(AID, MSSV, r["version"], None, {}) for r in payload["versions"]]
    return audit.audit_publication(payload, rows)


def test_dangling_citation_kept_literal_and_declared(tmp_path):
    v1 = _version(tmp_path / "v1", r"Known \cite{a} and unknown \cite{ghost,a}.", BIB_A)
    payload = parse_versions(AID, [(1, v1)], tolerant=True)
    record = payload["versions"][0]
    assert record["status"] == "success"
    assert record["unresolved_citation_keys"] == ["ghost"]
    sentences = [e["content"] for e in payload["elements"] if e["kind"] == "sentence"]
    assert sentences == [r"Known \cite{a} and unknown \cite{ghost,a}."]
    assert {b["citation_key"] for b in payload["bibtex"]} == {"a"}
    assert _audited(payload)[1]["verified"]


def test_dangling_citation_still_refused_in_strict_mode(tmp_path):
    v1 = _version(tmp_path / "v1", r"Unknown \cite{ghost}.", BIB_A)
    record = parse_versions(AID, [(1, v1)], tolerant=False)["versions"][0]
    assert record["status"] == "parse_error"
    assert "Cited bibliography entries unavailable" in record["error"]
    assert "unresolved_citation_keys" not in record


def test_resolved_citation_is_not_declared(tmp_path):
    v1 = _version(tmp_path / "v1", r"Known \cite{a}.", BIB_A)
    record = parse_versions(AID, [(1, v1)], tolerant=True)["versions"][0]
    assert record["status"] == "success" and "unresolved_citation_keys" not in record


def test_audit_rejects_undeclared_or_falsely_declared_citation(tmp_path):
    v1 = _version(tmp_path / "v1", r"Unknown \cite{ghost} and \cite{a}.", BIB_A)
    payload = parse_versions(AID, [(1, v1)], tolerant=True)
    undeclared = copy.deepcopy(payload)
    del undeclared["versions"][0]["unresolved_citation_keys"]
    with pytest.raises(ValueError, match="Citation lacks bibliography evidence"):
        _audited(undeclared)
    false_claim = copy.deepcopy(payload)
    false_claim["versions"][0]["unresolved_citation_keys"] = ["a", "ghost"]
    with pytest.raises(ValueError, match="Declared unresolved citation has bibliography evidence"):
        _audited(false_claim)


def test_field_conflict_settled_by_earliest_version_and_recorded(tmp_path):
    bib2 = BIB_A.replace("2020", "2021")
    v1 = _version(tmp_path / "v1", r"Text \cite{a}.", BIB_A)
    v2 = _version(tmp_path / "v2", r"Text \cite{a}.", bib2)
    payload = parse_versions(AID, [(1, v1), (2, v2)], tolerant=True)
    assert [r["status"] for r in payload["versions"]] == ["success", "success"]
    assert [b["year"] for b in payload["bibtex"]] == [2020]
    policy = release.bibliography_policy([payload])
    assert policy["status"] == "CLEAR" and policy["issues"] == []
    assert policy["unresolved_publications"] == [] and policy["uncertified_success_versions"] == 0
    conflict = next(c for c in policy["resolved_field_conflicts"] if c["field"] == "year")
    assert conflict["status"] == "RESOLVED_BY_RULE" and conflict["kept"] == 2020
    assert {e["value"] for e in conflict["evidence"]} == {2020, 2021}


def test_manual_reference_list_still_quarantines(tmp_path):
    root = tmp_path / "v1"
    root.mkdir()
    (root / "main.tex").write_text(
        r"\documentclass{article}\begin{document}Science.\section*{References}"
        r"Doe, J. 2025. Evidence.\end{document}", encoding="utf-8")
    payload = parse_versions(AID, [(1, root)], tolerant=True)
    policy = release.bibliography_policy([payload], source_versions={(AID, 1): root})
    assert policy["status"] == "UNRESOLVED" and policy["unresolved_publications"] == [AID]


def test_statistics_report_quality_indicators():
    records = [dict(arxiv_id=AID, version=1, status="success", unresolved_citation_keys=["x", "y"]),
               dict(arxiv_id=AID, version=2, status="success")]
    quality = dict(unresolved_publications=[], resolved_field_conflicts=[{}, {}, {}])
    stats = final.statistics(records, quality)
    assert stats["versions_with_unresolved_citations"] == 1
    assert stats["unresolved_citation_keys"] == 2
    assert stats["resolved_field_conflicts"] == 3
    assert stats["quarantined_body_versions"] == 0
