"""The integration auditor retains every strict native gate for fallback records."""
import json
from pathlib import Path
import pytest
from src.m2 import runner
from scripts import m2_b2_bbl_audit as audit
from tests.m2_bbl.test_group_a import _write_paper_corpus, BBL_BIBITEM

@pytest.fixture
def exported(tmp_path,monkeypatch):
    monkeypatch.setattr(runner,"VersionExecutor",lambda seconds:lambda version,func,args:func(*args))
    corpus=tmp_path/"corpus"
    _write_paper_corpus(corpus,"2508.10001",{
        1:{"main.tex":r"\documentclass{article}\begin{document}Science \cite{k}.\input{main.bbl}\end{document}","main.bbl":BBL_BIBITEM},
        2:{"main.tex":r"\documentclass{article}\begin{document}\unknownscience\input{main.bbl}\end{document}","main.bbl":BBL_BIBITEM}})
    attempt=json.loads(runner.encoded(runner.run(corpus,tmp_path/"output")))
    return attempt,runner.selection(corpus)

def test_native_fallback_is_audited_without_claiming_body_completion(exported):
    attempt,rows=exported
    result=audit.audit_attempt(attempt,rows,runner,expected_parser_commit=attempt["provenance"]["git_commit"])
    assert result["verified"] and result["partial_coverage"]
    assert result["statuses"]=={"success":1,"bibliography_only":1}
    assert result["all_versions_parsed"] is False

@pytest.mark.parametrize("mutation,message",[
    ("parquet","Parquet checksum"),("checkpoint","Paper checkpoint checksum"),
    ("provenance","Run provenance"),("value","Attempt differs from checkpoints"),
    ("own_version","own version"),("fallback_error","rejected-body evidence"),
    ("fallback_alias","own-version canonical evidence")])
def test_new_status_does_not_bypass_any_native_guard(exported,mutation,message):
    attempt,rows=exported
    root=Path(attempt["run_root"])
    if mutation=="parquet":
        with (root/"data/bibtex/part-00000.parquet").open("ab") as f:f.write(b"corrupt")
    elif mutation=="provenance":attempt["provenance"]["input_fingerprint"]="0"*64
    elif mutation=="value":attempt["versions_detail"][0]["root"]="different.tex"
    else:
        path=next((root/"papers").glob("*/result.json"));envelope=json.loads(path.read_bytes());payload=envelope["payload"]
        if mutation=="checkpoint":envelope["sha256"]="0"*64
        else:
            if mutation=="own_version":payload["versions"][0]["bibliography_evidence"]=[]
            elif mutation=="fallback_error":payload["versions"][1]["body_parse_error"]={}
            else:payload["versions"][1]["citation_aliases"]={"k":"foreign_version"}
            envelope["sha256"]=runner.digest(runner.encoded(payload))
            attempt["versions_detail"]=payload["versions"]
        path.write_bytes(runner.encoded(envelope))
    with pytest.raises(ValueError,match=message):
        audit.audit_attempt(attempt,rows,runner,expected_parser_commit=attempt["provenance"]["git_commit"])
