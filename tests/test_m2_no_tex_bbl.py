"""Phiên bản M1 no_tex_source chỉ còn .bbl: rỗng về nội dung, giữ bibliography (Q&A M2 câu 2)."""
import csv
import json
from pathlib import Path

import pytest

from scripts import m2_final_export as flow
from src.m2 import runner
from src.m2.latex import ParseError
from src.m2.parser import parse_versions
from tests.m2_bbl.test_group_a import BBL_BIBITEM, BBL_BIBLATEX, _write_paper_corpus

TEX = r"\documentclass{article}\begin{document}Science \cite{k}.\input{main.bbl}\end{document}"


def _no_tex(paper, version, *, files=True):
    """Đổi phiên bản fixture thành no_tex_source như M1 ghi (giữ hoặc bỏ files)."""
    manifest = json.loads((paper / "manifest.json").read_text(encoding="utf-8"))
    record = manifest["versions"][f"v{version}"]
    record["status"] = "no_tex_source"
    if not files:
        record.update(files=[], file_checksums={})
    (paper / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


@pytest.fixture(autouse=True)
def inline_executor(monkeypatch):
    monkeypatch.setattr(runner, "VersionExecutor", lambda seconds: lambda version, func, args: func(*args))


def _run(corpus, output):
    return json.loads(runner.encoded(runner.run(corpus, output)))


@pytest.mark.parametrize("bbl,title", [(BBL_BIBITEM, "Known title"), (BBL_BIBLATEX, "Artifact evidence")])
def test_no_tex_bbl_yields_bibliography_without_elements(tmp_path, bbl, title):
    corpus = tmp_path / "corpus"
    paper = _write_paper_corpus(corpus, "2508.10001", {1: {"output.bbl": bbl}})
    _no_tex(paper, 1)
    attempt = _run(corpus, tmp_path / "out")
    record = attempt["versions_detail"][0]
    assert record["status"] == "empty_no_tex"
    assert record["element_count"] == 0 and record["edge_count"] == 0
    assert record["bibliography_count"] == 1 and "body_parse_error" not in record
    assert record["bbl_conversion_note"]["status"] == "converted_no_tex"
    assert attempt["all_versions_processed"] is True
    root = Path(attempt["publication_root"])
    tables = json.loads(next(Path(attempt["run_root"]).glob("papers/*/result.json")).read_text())["payload"]
    assert tables["elements"] == [] and tables["hierarchy"] == []
    assert [(r["citation_key"], r["title"]) for r in tables["bibtex"]] == [("k", title)]
    with (root / "bbl_conversion_notes.csv").open(encoding="utf-8") as stream:
        notes = list(csv.DictReader(stream))
    assert [(n["status"], n["bbl_path"], n["entries"]) for n in notes] == [("converted_no_tex", "output.bbl", "1")]


def test_tex_version_keeps_key_priority_over_no_tex_bbl(tmp_path):
    corpus = tmp_path / "corpus"
    other = r"\begin{thebibliography}{1}\bibitem{k}Bob.\newblock Other title.\newblock Venue, 2019.\end{thebibliography}"
    paper = _write_paper_corpus(corpus, "2508.10002", {1: {"main.tex": TEX, "main.bbl": BBL_BIBITEM},
                                                         2: {"output.bbl": other}})
    _no_tex(paper, 2)
    attempt = _run(corpus, tmp_path / "out")
    statuses = {r["version"]: r["status"] for r in attempt["versions_detail"]}
    assert statuses == {1: "success", 2: "empty_no_tex"}
    tables = json.loads(next(Path(attempt["run_root"]).glob("papers/*/result.json")).read_text())["payload"]
    titles = sorted(r["title"] for r in tables["bibtex"])
    # Cùng key ở hai phiên bản trỏ tài liệu khác nhau: cả hai được giữ, TeX giữ key gốc.
    assert titles == ["Known title", "Other title"]
    assert any(r["citation_key"] == "k" and r["title"] == "Known title" for r in tables["bibtex"])


def test_unreadable_no_tex_bbl_stays_empty_and_is_noted(tmp_path):
    corpus = tmp_path / "corpus"
    paper = _write_paper_corpus(corpus, "2508.10003", {1: {"output.bbl": "not a bibliography"}})
    _no_tex(paper, 1)
    attempt = _run(corpus, tmp_path / "out")
    record = attempt["versions_detail"][0]
    assert record["status"] == "empty_no_tex" and record["error"] is None
    note = record["bbl_conversion_note"]
    assert note["status"] == "not_converted" and note["bbl_path"] == "output.bbl" and note["bbl_sha256"]
    tables = json.loads(next(Path(attempt["run_root"]).glob("papers/*/result.json")).read_text())["payload"]
    assert tables["bibtex"] == []


def test_no_tex_without_retained_files_is_unchanged(tmp_path):
    corpus = tmp_path / "corpus"
    paper = _write_paper_corpus(corpus, "2508.10004", {1: {}})
    _no_tex(paper, 1, files=False)
    record = _run(corpus, tmp_path / "out")["versions_detail"][0]
    assert record["status"] == "empty_no_tex" and "bbl_conversion_note" not in record


@pytest.mark.parametrize("mutation", ["checksum", "extra_file", "non_bbl"])
def test_no_tex_bbl_integrity_is_not_relaxed(tmp_path, mutation):
    corpus = tmp_path / "corpus"
    files = {"output.bbl": BBL_BIBITEM}
    if mutation == "non_bbl":
        files = {"notes.txt": "x"}
    paper = _write_paper_corpus(corpus, "2508.10005", {1: files})
    _no_tex(paper, 1)
    if mutation == "checksum":
        (paper / "v1" / "output.bbl").write_text(BBL_BIBITEM + " ", encoding="utf-8")
    elif mutation == "extra_file":
        (paper / "v1" / "stray.bbl").write_text(BBL_BIBITEM, encoding="utf-8")
    record = _run(corpus, tmp_path / "out")["versions_detail"][0]
    assert record["status"] == "input_error"


def test_parse_versions_requires_exactly_one_bbl(tmp_path):
    root = tmp_path / "v1"
    root.mkdir()
    (root / "a.bbl").write_text(BBL_BIBITEM, encoding="utf-8")
    (root / "b.bbl").write_text(BBL_BIBITEM, encoding="utf-8")
    result = parse_versions("2508.10006", [], no_tex_bbl_sources=[(1, root)])
    note = result["versions"][0]["bbl_conversion_note"]
    assert note["status"] == "not_converted" and "exactly one" in note["reason"]
    assert result["bibtex"] == []


def test_export_does_not_bind_external_bbl_to_no_tex_version(tmp_path, monkeypatch):
    from src.m2 import artifacts
    monkeypatch.setattr(artifacts, "verified_bbl_artifacts",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no binding for no-TeX")))
    record = dict(status="no_tex_source", bbl_policy=dict(index_path="2508-10007/v1/index.json"))
    assert flow.artifact_bindings([("2508.10007", "24120232", 1, tmp_path, record)], tmp_path) == {}
    with pytest.raises(AssertionError):
        flow.artifact_bindings([("2508.10007", "24120232", 1, tmp_path, dict(record, status="success"))], tmp_path)


def _payload(tmp_path, versions, no_tex):
    corpus = tmp_path / "corpus"
    paper = _write_paper_corpus(corpus, "2508.10008", versions)
    for version in no_tex:
        _no_tex(paper, version)
    attempt = _run(corpus, tmp_path / "out")
    payload = json.loads(next(Path(attempt["run_root"]).glob("papers/*/result.json")).read_text())["payload"]
    return payload, runner.selection(corpus)


def test_publication_audit_accepts_no_tex_bibliography_and_rejects_tampering(tmp_path):
    from scripts import m2_b2_audit as audit
    payload, rows = _payload(tmp_path, {1: {"output.bbl": BBL_BIBITEM}}, [1])
    assert audit.audit_publication(payload, rows)[1]["verified"]
    payload["versions"][0]["citation_aliases"] = {}
    with pytest.raises(ValueError, match="No-TeX bibliography"):
        audit.audit_publication(payload, rows)


def test_bibliography_policy_compares_no_tex_values_with_tex_versions(tmp_path):
    from scripts import m2_b2_release as release
    other = BBL_BIBITEM.replace("2020", "2019")
    payload, _ = _payload(tmp_path, {1: {"main.tex": TEX, "main.bbl": BBL_BIBITEM},
                                     2: {"output.bbl": other}}, [2])
    policy = release.bibliography_policy([payload])
    fields = {(i["canonical_key"], i["field"]) for i in policy["resolved_field_conflicts"]}
    # Cùng tài liệu, khác năm giữa hai phiên bản: được ghi lại, giữ giá trị phiên bản sớm nhất (ADR-006).
    assert any(f == "year" for _, f in fields)
