"""Canonical selection is independent of caller order without changing content."""
import json
from pathlib import Path
from unittest.mock import Mock

from src.m2 import runner
from src.m2.parser import parse_versions
from scripts import m2_colab_recovery as recovery
from tests.test_m2_colab_export import fixture_archive


def test_b2_version_selection_order_has_identical_full_payload(tmp_path):
    versions=[]
    for v,key in [(1,"early"),(2,"later")]:
        source=tmp_path/f"v{v}";source.mkdir()
        (source/"main.tex").write_text(r"\documentclass{article}\begin{document}\section{Results}"
            +r"Shared $E=mc^2$ result \cite{"+key+r"}.\bibliography{refs}\end{document}",encoding="utf8")
        (source/"refs.bib").write_text("@article{"+key+",title={Evidence},author={Doe, Jane},year={2025}}",encoding="utf8")
        versions.append((v,source))
    ordered=parse_versions("2508.00001",versions)
    reverse=parse_versions("2508.00001",list(reversed(versions)))
    runner.validate_tables(ordered);runner.validate_tables(reverse)
    assert all(r["status"]=="success" for r in ordered["versions"])
    assert ordered==reverse


def test_b2_native_selection_permutation_resumes_same_verified_run(tmp_path,monkeypatch):
    monkeypatch.setattr(runner,"VersionExecutor",lambda seconds:lambda ver,func,args:func(*args))
    corpus,*_=fixture_archive(tmp_path)
    rows=runner.selection(corpus)
    selected=[dict(arxiv_id=a,version=f"v{v}") for a,_,v,_,_ in rows]
    assert len(selected)>1
    reverse=list(reversed(selected))
    assert runner.selection(corpus,selected_versions=selected)==runner.selection(corpus,selected_versions=reverse)
    attempt=json.loads(runner.encoded(runner.run(corpus,tmp_path/"native",selected_versions=selected)))
    audit=recovery.audit_attempt(attempt,rows,runner,expected_parser_commit=attempt["provenance"]["git_commit"])
    assert audit["verified"]
    before={str(p):p.read_bytes() for p in Path(attempt["run_root"]).glob("papers/*/result.json")}
    monkeypatch.setattr(runner,"parse_versions",Mock(side_effect=AssertionError("must reuse verified cache")))
    resumed=json.loads(runner.encoded(runner.run(corpus,tmp_path/"native",selected_versions=reverse)))
    assert resumed["run_root"]==attempt["run_root"]
    assert recovery.audit_attempt(resumed,runner.selection(corpus,selected_versions=reverse),runner,
                                  expected_parser_commit=attempt["provenance"]["git_commit"])["verified"]
    assert {str(p):p.read_bytes() for p in Path(attempt["run_root"]).glob("papers/*/result.json")}==before