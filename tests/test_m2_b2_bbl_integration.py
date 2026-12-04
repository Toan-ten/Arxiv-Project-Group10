"""Integration contracts: retain body safety, provenance and fallback distinctions."""
from pathlib import Path
import pytest
from src.m2 import runner
from src.m2.parser import parse_versions
from src.m2.latex import Gatherer, ParseError
from src.m2.bibliography import parse_bibtex, unify
from scripts import m2_b2_coverage as coverage, m2_b2_release as release
from tests.m2_bbl.test_group_a import _write_paper_corpus

AID = "2508.10001"
BBL = r"\begin{thebibliography}{1}\bibitem{k}Alice.\newblock Known title.\newblock Venue, 2020.\end{thebibliography}"

def test_shared_preparation_keeps_b2_native_bib_and_body(tmp_path):
    paper = _write_paper_corpus(tmp_path / "corpus", AID, {1: {
        "main.tex": r"\documentclass{article}\begin{document}Before $x=y$ \cite{k}.\bibliography{refs}\end{document}",
        "refs.bib": "@article{k,title={Evidence},year={2025}}"}})
    result = parse_versions(AID, [(1, paper / "v1")])
    assert result["versions"][0]["status"] == "success", result["versions"]
    assert any(r"Before $x=y$ \cite{k}." in n["content"] for n in result["elements"])
    assert result["bibtex"][0]["year"] == 2025


def test_mirrored_root_cannot_ignore_semantic_non_tex_include(tmp_path):
    main = r"\documentclass{article}\begin{document}\input{data.txt}\end{document}"
    for folder, content in [("a", "Result A."), ("b", "Result B.")]:
        root = tmp_path / folder
        root.mkdir()
        (root / "main.tex").write_text(main)
        (root / "data.txt").write_text(content)
    with pytest.raises(ParseError, match="found 2"):
        Gatherer(tmp_path).gather()


def test_bibliography_only_metrics_are_audited_but_never_accepted(tmp_path):
    corpus = tmp_path / "corpus"
    paper = _write_paper_corpus(corpus, AID, {1: {
        "main.tex": r"\documentclass{article}\begin{document}\unknownscience\input{main.bbl}\end{document}",
        "main.bbl": BBL}})
    result = parse_versions(AID, [(1, paper / "v1")])
    rows = runner.selection(corpus)
    for record in result["versions"]:
        record.update(arxiv_id=AID, mssv=rows[0][1])
    assert result["versions"][0]["status"] == "bibliography_only"
    assert result["elements"] == result["hierarchy"] == []
    normalized, proof = coverage.audit_publication(result, rows)
    assert proof["verified"] and normalized["versions"][0]["status"] != "success"
    assert normalized["versions"][0]["error"]


def test_fallback_evidence_cannot_rename_success_key(tmp_path):
    corpus = tmp_path / "corpus"
    paper = _write_paper_corpus(corpus, AID, {
        1: {"main.tex": r"\documentclass{article}\begin{document}\unknownscience\input{main.bbl}\end{document}", "main.bbl": BBL},
        2: {"main.tex": r"\documentclass{article}\begin{document}Science \cite{k}.\bibliography{refs}\end{document}", "refs.bib": "@article{k,title={Different work},author={Bob},year={2025}}"}})
    before = parse_versions(AID, [(2, paper / "v2")])
    result = parse_versions(AID, [(1, paper / "v1"), (2, paper / "v2")])
    assert result["elements"] == before["elements"]
    assert result["versions"][1]["citation_aliases"] == {"k": "k"}
    assert result["versions"][0]["citation_aliases"]["k"] != "k"
    assert parse_versions(AID, [(2, paper / "v2"), (1, paper / "v1")]) == result


def test_release_versions_and_conflicts_remain_distinct():
    entries = [parse_bibtex('@manual{k,title={Package},author={Alice},note={R package version '+v+'}}')[0] for v in ['1.0', '2.0']]
    rows, aliases, conflicts = unify(AID, {2:[entries[1]],1:[entries[0]]})
    assert len(rows) == 2 and aliases[1]['k'] != aliases[2]['k']
    same = [parse_bibtex('@article{k,title={Work},author={Alice},year={'+y+'}}')[0] for y in ['2022','2025']]
    _, _, conflicts = unify(AID, {2:[same[1]],1:[same[0]]})
    assert any(c['field']=='year' for c in conflicts)


@pytest.mark.parametrize("body_success", [True, False])
def test_suppressed_fields_cannot_erase_source_conflict(tmp_path,body_success):
    versions=[]
    for version, author in [(1,"Alice"),(2,"Bob")]:
        root=tmp_path/f"v{version}";root.mkdir()
        (root/"main.tex").write_text(r"\documentclass{article}\begin{document}"+("" if body_success else chr(92)+"unknownscience ")+r"Science \cite{k}.\input{main.bbl}\end{document}")
        (root/"main.bbl").write_text(r"\begin{thebibliography}{1}\bibitem{k}"+author+r".\newblock Known title.\newblock doi:10.1234/fixed, 2020.\end{thebibliography}")
        versions.append((version,root))
    payload=parse_versions("2508.10001",versions)
    assert all(r["status"]==("success" if body_success else "bibliography_only") for r in payload["versions"])
    assert all(r["bibliography_evidence"][0]["authors"] is None for r in payload["versions"])
    assert all(r["bibliography_evidence"][0]["_identity_fields"]["authors"] for r in payload["versions"])
    proof=release.bibliography_policy([payload])
    assert proof["status"]=="UNRESOLVED",proof
    assert any(i["field"]=="authors" for i in proof["issues"])


def test_multi_bbl_union_preserves_original_key_and_file():
    from src.m2.bbl_group_a import _unify_multi_bbl_entries
    from src.m2.bbl_thebibliography import parse_bbl
    left=parse_bbl(BBL,enriched=True)
    right=parse_bbl(BBL.replace("Known title", "Different title"),enriched=True)
    values=_unify_multi_bbl_entries(AID,1,[{"label":"a.bbl"},{"label":"b.bbl"}],[left,right])
    assert len(values)==2
    assert {v["original_key"] for v in values}=={"k"}
    assert {v["source_file"] for v in values}=={"a.bbl","b.bbl"}
    assert len({v["key"] for v in values})==2


@pytest.mark.parametrize("actual",["other/refs.bbl","wanted/refs.bbl"])
def test_request_fallback_preserves_literal_directory_provenance(tmp_path,actual):
    paper=_write_paper_corpus(tmp_path/"corpus",AID,{1:{
        "main.tex":r"\documentclass{article}\begin{document}Science \cite{k}.\bibliography{wanted/refs}\end{document}",actual:BBL}})
    result=parse_versions(AID,[(1,paper/"v1")])
    if actual.startswith("wanted/"):
        assert result["versions"][0]["status"]=="success",result["versions"]
    else:
        assert result["versions"][0]["status"]=="parse_error",result["versions"]
        assert result["elements"]==[]


def test_supplement_union_keeps_main_source_aliases(tmp_path):
    main_bbl=BBL.replace(r"\end{thebibliography}",r"\bibitem{alias}Alice.\newblock Known title.\newblock Venue, 2020.\end{thebibliography}")
    paper=_write_paper_corpus(tmp_path/"corpus",AID,{1:{
        "main.tex":r"\documentclass{article}\title{Main science}\begin{document}Science \cite{alias}.\bibliography{refs}\end{document}",
        "supp.tex":r"\documentclass{article}\title{Supplemental Material}\begin{document}Extra.\end{document}",
        "main.bbl":main_bbl,"supp.bbl":BBL.replace("{k}","{other}").replace("Known title","Other work")}})
    result=parse_versions(AID,[(1,paper/"v1")],bbl_fallback=True)
    record=result["versions"][0]
    assert record["status"]=="success",record
    assert record["source_citation_aliases"]["alias"]==record["source_citation_aliases"]["k"]
    assert {m["original_key"] for m in record["bibliography_source_aliases"]} >= {"alias","k","other"}
    rows=runner.selection(tmp_path/"corpus")
    record.update(arxiv_id=AID,mssv=rows[0][1])
    assert coverage.audit_publication(result,rows)[1]["verified"]


def test_coverage_and_native_use_same_supplement_evidence(tmp_path, monkeypatch):
    main = BBL.replace("Venue, 2020", "doi:10.1234/fixed, 2020")
    paper = _write_paper_corpus(tmp_path / "corpus", AID, {1: {
        "main.tex": r"\documentclass{article}\title{Main science}\begin{document}Science \cite{k}.\bibliography{refs}\end{document}",
        "supp.tex": r"\documentclass{article}\title{Supplemental Material}\begin{document}Extra.\end{document}",
        "main.bbl": main, "supp.bbl": main.replace("2020", "2021")}})
    expected = parse_versions(AID, [(1, paper / "v1")], bbl_fallback=True)
    assert expected["versions"][0]["status"] == "success"
    policy = release.bibliography_policy([expected])
    assert policy["status"] == "UNRESOLVED", policy
    captured = []
    original = coverage.audit_publication
    def inspect(payload, rows):
        captured.append(payload)
        return original(payload, rows)
    monkeypatch.setattr(coverage, "audit_publication", inspect)
    monkeypatch.setattr(runner, "VersionExecutor", lambda seconds: lambda ver, fn, args: fn(*args))
    result = coverage.parse_publication(runner.selection(tmp_path / "corpus"), 1, 30)
    assert captured[0]["bibtex"] == expected["bibtex"]
    assert captured[0]["bibliography_conflicts"] == expected["bibliography_conflicts"]
    assert result["quality"] == {k: policy[k] for k in ("status", "issues")}
    assert result["audit"]["verified"]
    assert result["paper"]["raw_success_versions"] == 1
    assert result["paper"]["accepted_versions"] == 0
    assert result["paper"]["quarantined_versions"] == 1
