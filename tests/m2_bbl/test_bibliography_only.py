from __future__ import annotations

"""Giữ bibliography có bằng chứng khi phần thân không dựng được cây."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import m2_colab_export as export
from src.m2 import runner
from src.m2.parser import parse_versions


AID = "2501.00001"
BBL = (r"\begin{thebibliography}{1}\bibitem{k}Alice."
       r"\newblock Known title.\newblock Venue, 2020.\end{thebibliography}")


def source(root, body, files=None, preamble=""):
    root.mkdir(parents=True, exist_ok=True)
    files = dict(files or {})
    files["main.tex"] = (r"\documentclass{article}" + preamble
                         + r"\begin{document}" + body + r"\end{document}")
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    return root


def assert_body_rejected_with_bibliography(result):
    record = result["versions"][0]
    assert record["status"] == "bibliography_only", record
    assert record["body_parse_error"] == dict(
        status="parse_error", error=record["error"], error_origin=record["error_origin"])
    assert record["error"]
    assert record["root"] == "main.tex"
    assert record["element_count"] == record["edge_count"] == 0
    assert record["bibliography_count"] == len(record["bibliography_evidence"]) > 0
    assert result["elements"] == result["hierarchy"] == []
    assert result["bibtex"]
    runner.validate_tables(result)


@pytest.mark.parametrize("kind,body,files", [
    (".bbl", r"\gls{term}\input{main.bbl}", {"main.bbl": BBL}),
    (".bbl", r"\gls{term}\bibliography{missing}", {"main.bbl": BBL}),
    (".bib", r"\gls{term}\cite{k}\bibliography{refs}",
     {"refs.bib": "@article{k,title={Known title},year={2020}}"}),
    ("thebibliography", r"\gls{term}" + BBL, {}),
])
def test_retains_source_paths_and_original_body_error(tmp_path, kind, body, files):
    result = parse_versions(AID, [(1, source(tmp_path, body, files))])
    assert_body_rejected_with_bibliography(result)
    record = result["versions"][0]
    assert record["error"] == r"Unsupported prose command: \gls"
    evidence = record["bibliography_sources"]
    assert [s["kind"] for s in evidence] == [kind]
    paths = evidence[0].get("paths", evidence[0].get("compilation_files"))
    assert paths == (list(files) if files else ["main.tex"])
    assert record["citation_aliases"] == {"k": "k"}


def test_native_bib_keeps_literal_citation_and_nocite_selection(tmp_path):
    files = {"refs.bib": "@article{k,title={Keep}}\n@article{unused,title={Unused}}"}
    body = r"\gls{term}\cite{k}\bibliography{refs}"
    first = parse_versions(AID, [(1, source(tmp_path, body, files))])
    assert_body_rejected_with_bibliography(first)
    assert [r["citation_key"] for r in first["bibtex"]] == ["k"]
    second = parse_versions(AID, [(1, source(tmp_path, body + r"\nocite{*}", files))])
    assert_body_rejected_with_bibliography(second)
    assert {r["citation_key"] for r in second["bibtex"]} == {"k", "unused"}


@pytest.mark.parametrize("number", [1, 3])
@pytest.mark.parametrize("reverse", [False, True])
def test_recovery_unions_fields_without_changing_success_keys_or_elements(tmp_path, number, reverse):
    good = source(tmp_path / "v2", r"Shared \cite{stable}.\bibliography{refs}",
                  {"refs.bib": "@article{stable,title={Known title},author={Alice}}"})
    later = source(tmp_path / "v4", r"Shared \cite{renamed}.\bibliography{refs}",
                   {"refs.bib": "@article{renamed,title={Known title},author={Alice}}"})
    bad = source(tmp_path / f"v{number}", r"\gls{term}\input{main.bbl}",
                 {"main.bbl": BBL})
    baseline = parse_versions(AID, [(2, good), (4, later)])
    sources = [(number, bad), (2, good), (4, later)]
    if reverse:
        sources = [(2, good), (4, later), (number, bad)]
    result = parse_versions(AID, sources)
    assert result["elements"] == baseline["elements"]
    assert result["hierarchy"] == baseline["hierarchy"]
    records = {r["version"]: r for r in result["versions"]}
    for record in baseline["versions"]:
        assert records[record["version"]]["citation_aliases"] == record["citation_aliases"]
    assert records[number]["status"] == "bibliography_only"
    assert records[number]["citation_aliases"] == {"k": "stable"}
    assert len(result["bibtex"]) == 1
    assert result["bibtex"][0]["citation_key"] == "stable"
    assert result["bibtex"][0]["year"] == 2020
    runner.validate_tables(result)


def test_conflicting_key_in_recovered_version_cannot_rename_success(tmp_path):
    bad = source(tmp_path / "v1", r"\gls{term}\input{main.bbl}", {"main.bbl": BBL})
    good = source(tmp_path / "v2", r"\cite{k}\bibliography{refs}",
                  {"refs.bib": "@article{k,title={Different},author={Bob}}"})
    baseline = parse_versions(AID, [(2, good)])
    result = parse_versions(AID, [(1, bad), (2, good)])
    assert result["elements"] == baseline["elements"]
    assert result["versions"][1]["citation_aliases"] == {"k": "k"}
    recovered_key = result["versions"][0]["citation_aliases"]["k"]
    assert recovered_key.startswith("k__")
    assert {r["citation_key"] for r in result["bibtex"]} == {"k", recovered_key}


@pytest.mark.parametrize("body,files", [
    (r"\gls{term}", {}),
    (r"\gls{term}\cite{absent}\input{main.bbl}", {"main.bbl": BBL}),
    (r"\gls{term}\input{main.bbl}", {"main.bbl": BBL.replace(r"\bibitem{k}", r"\iftrue\bibitem{k}\fi")}),
    (r"\gls{term}\cite{k}\bibliography{refs}",
     {"refs.bib": "@article{k,title={One}}\n@article{k,title={Two}}"}),
    (r"\input{missing}\input{main.bbl}", {"main.bbl": BBL}),
])
def test_unverified_or_invalid_bibliography_stays_parse_error(tmp_path, body, files):
    result = parse_versions(AID, [(1, source(tmp_path, body, files))])
    assert result["versions"][0]["status"] == "parse_error"
    assert result["versions"][0]["error"]
    assert result["bibtex"] == result["elements"] == result["hierarchy"] == []


def test_render_timeout_retains_bibliography_and_requires_resume(tmp_path):
    root = source(tmp_path, r"\cite{k}\input{main.bbl}", {"main.bbl": BBL})

    def execute(version, function, arguments):
        if function.__name__ == "_render_version":
            raise TimeoutError()
        return function(*arguments)

    result = parse_versions(AID, [(1, root)], version_executor=execute)
    assert_body_rejected_with_bibliography(result)
    assert result["versions"][0]["retryable"]
    assert result["versions"][0]["error_origin"] == "timeout"


@pytest.mark.parametrize("failure", [TimeoutError, runner.ParseError])
def test_render_failure_recomputes_aliases_with_success_first(tmp_path, failure):
    first = source(tmp_path / "v1", r"\cite{k}\input{main.bbl}", {"main.bbl": BBL})
    second = source(tmp_path / "v2", r"\cite{stable}\input{main.bbl}",
                    {"main.bbl": BBL.replace(r"\bibitem{k}", r"\bibitem{stable}")})
    baseline = parse_versions(AID, [(2, second)])

    def execute(version, function, arguments):
        if version == 1 and function.__name__ == "_render_version":
            raise failure("Body rendering failed")
        return function(*arguments)

    result = parse_versions(AID, [(1, first), (2, second)], version_executor=execute)
    assert result["versions"][0]["status"] == "bibliography_only"
    assert result["versions"][0]["citation_aliases"] == {"k": "stable"}
    assert result["versions"][1]["citation_aliases"] == {"stable": "stable"}
    assert result["bibtex"] == baseline["bibtex"]
    assert result["elements"] == baseline["elements"]
    assert result["hierarchy"] == baseline["hierarchy"]


def test_changed_parser_fingerprint_avoids_old_completed_checkpoint(tmp_path):
    corpus = tmp_path / "corpus"
    paper = corpus / "2501-00001"
    root = source(paper / "v1", r"\gls{term}\input{main.bbl}", {"main.bbl": BBL})
    identity = dict(contract_version=2, arxiv_id=AID, mssv="24120260")
    checksums = {p.name: runner.digest(p.read_bytes()) for p in root.iterdir()}
    (paper / "metadata.json").write_bytes(runner.encoded(identity))
    (paper / "manifest.json").write_bytes(runner.encoded(dict(identity, versions={"v1": dict(
        status="success", files=list(checksums), file_checksums=checksums)})))
    parser_bytes = b"".join(p.read_bytes() for p in sorted(Path(runner.__file__).parent.glob("*.py")))
    original_digest = runner.digest

    def old_fingerprint(data):
        return original_digest(b"old-parser") if data == parser_bytes else original_digest(data)

    old = dict(elements=[], hierarchy=[], bibtex=[], bibliography_conflicts=[],
               versions=[dict(version=1, status="parse_error", error="old body error")])
    output = tmp_path / "output"
    with patch.object(runner, "digest", side_effect=old_fingerprint), patch.object(
            runner, "parse_versions", return_value=old):
        before = runner.run(corpus, output)
    checkpoint = next(Path(before["run_root"]).glob("papers/*/result.json"))
    old_bytes = checkpoint.read_bytes()
    after = runner.run(corpus, output)
    assert after["run_root"] != before["run_root"]
    assert after["statuses"] == {"bibliography_only": 1}
    assert after["tables"] == dict(elements=0, hierarchy=0, bibtex=1)
    assert not after["all_versions_processed"] and not after["retryable"]
    assert after["versions_detail"][0]["body_parse_error"]["error"]
    assert checkpoint.read_bytes() == old_bytes
    cached = runner.run(corpus, output)
    assert cached["cached_papers"] == 1
    assert cached["versions_detail"] == after["versions_detail"]


@pytest.mark.parametrize("damage", [None, "sources", "aliases", "body_error", "root"])
def test_export_audit_verifies_bibliography_only_evidence(tmp_path, damage):
    directory = tmp_path / "corpus/2501-00001"
    source(directory / "v1", r"\gls{term}\input{main.bbl}", {"main.bbl": BBL})
    payload = parse_versions(AID, [(1, directory / "v1")])
    record = payload.pop("versions")[0]
    record.update(arxiv_id=AID, mssv="24120260", m1_source_status="success")
    payload["versions"] = [record]
    if damage == "sources":
        record["bibliography_sources"] = []
    elif damage == "aliases":
        record["citation_aliases"] = {}
    elif damage == "body_error":
        record["body_parse_error"]["error"] = "Different error"
    elif damage == "root":
        payload["elements"].append(dict(element_id="invented", arxiv_id=AID,
                                        kind="document", content="Version 1 root"))
    root = tmp_path / "run"
    definition = dict(input_fingerprint="input", parser_fingerprint="parser")
    runner.write_new(root / "definition.json", runner.encoded(definition))
    checksums = runner.export_parquet(root, payload)
    runner.write_new(root / "output_checksums.json", runner.encoded(checksums))
    runner.write_new(root / "papers/2501-00001/result.json", runner.encoded(dict(
        payload=payload, sha256=runner.digest(runner.encoded(payload)))))
    attempt = dict(run_root=str(root), publication_root=str(root), retryable=False,
                   provenance=dict(definition, git_commit=export.PARSER_COMMIT),
                   versions_detail=[record], statuses={"bibliography_only": 1}, papers=1,
                   tables={t: len(payload[t]) for t in runner.TABLE_COLUMNS}, all_versions_processed=False)
    rows = [(AID, "24120260", 1, directory, {})]
    if damage:
        with pytest.raises(ValueError, match="Bibliography-only version"):
            export.audit(attempt, rows, runner)
        return
    audited = export.audit(attempt, rows, runner)
    assert audited["verified"] and audited["partial_coverage"]
    assert not audited["all_versions_parsed"]
    outcome = export.version_outcome(record)
    assert outcome["body_parse_error"] == record["body_parse_error"]
    assert outcome["bibliography_sources"] == record["bibliography_sources"]
    assert outcome["citation_aliases"] == {"k": "k"}
    assert outcome["error"] == record["error"]
    assert "bibliography_evidence" not in outcome
