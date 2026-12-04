"""ADR-005: tolerant-mode handling that follows what LaTeX/BibTeX themselves do."""
import pytest

from src.m2.bibliography import parse_bibtex
from src.m2.latex import ParseError, citation_keys
from src.m2.parser import parse_versions

BIB = "@article{a, title={Alpha}, author={X, Y}, year={2020}}\n"


def _run(tmp_path, body, *, preamble="", files=None, tolerant=True, cls="article"):
    version = tmp_path / "v1"
    version.mkdir()
    tex = (f"\\documentclass{{{cls}}}\n{preamble}\n\\begin{{document}}\n{body}\n"
           "\\bibliography{refs}\n\\end{document}\n")
    (version / "main.tex").write_text(tex, encoding="utf-8")
    for name, text in {"refs.bib": BIB, **(files or {})}.items():
        (version / name).write_text(text, encoding="utf-8")
    result = parse_versions("2501.00001", [(1, version)], tolerant=tolerant)
    return result, result["versions"][0]


def _sentences(result):
    return [e["content"] for e in result["elements"] if e["kind"] == "sentence"]


def test_input_of_file_type_removed_by_m1_is_omitted_and_noted(tmp_path):
    body = r"Text \cite{a}.\begin{figure}\input{plot.tikz}\caption{A plot.}\end{figure}"
    result, record = _run(tmp_path, body)
    assert record["status"] == "success"
    assert "ADR-005 input removed by M1 source policy: plot.tikz" in record["normalization_notes"]
    figures = [e["content"] for e in result["elements"] if e["kind"] == "figure"]
    assert figures == [r"\caption{A plot.}"]


def test_m1_removed_input_still_refused_in_strict_mode(tmp_path):
    _, record = _run(tmp_path, r"Text \cite{a}. \input{plot.tikz}", tolerant=False)
    assert record["status"] != "success"
    assert "Missing compilation resource" in record["error"]


def test_absent_include_is_empty_but_absent_input_tex_still_fails(tmp_path):
    (tmp_path / "a").mkdir()
    result, record = _run(tmp_path / "a", r"Text \cite{a}.\include{lost}")
    assert record["status"] == "success"
    assert "ADR-005 absent include typeset as empty by LaTeX: lost" in record["normalization_notes"]
    assert _sentences(result) == [r"Text \cite{a}."]
    (tmp_path / "b").mkdir()
    _, record = _run(tmp_path / "b", r"Text \cite{a}.\input{lost}")
    assert record["status"] != "success" and "Missing compilation resource: lost.tex" in record["error"]


def test_citation_keys_follow_latex_for_empty_and_starred_items():
    assert citation_keys(r"\cite{a,} \cite{} \citep{ b*1 , c}", allow_empty=True) == ["a", "b*1", "c"]
    with pytest.raises(ParseError, match="Unsupported/empty citation key syntax"):
        citation_keys(r"\cite{a,}")  # strict default keeps refusing empty items
    assert citation_keys(r"\nocite{*}") == ["*"]
    with pytest.raises(ParseError, match="Unsupported/empty citation key syntax"):
        citation_keys(r"\cite{*}")


def test_empty_citation_item_is_dropped_from_content(tmp_path):
    result, record = _run(tmp_path, r"Text \cite{a,}.")
    assert record["status"] == "success"
    assert _sentences(result) == [r"Text \cite{a}."]
    (tmp_path / "s").mkdir()
    _, strict = _run(tmp_path / "s", r"Text \cite{a,}.", tolerant=False)
    assert strict["status"] == "parse_error"


def test_bibtex_skips_keyless_entries_only_when_asked():
    text = BIB + "@article{, title={Broken}}\n@misc{bare}\n"
    with pytest.raises(ParseError):
        parse_bibtex(text)
    skipped = []
    entries = parse_bibtex(text, skipped_entries=skipped)
    assert [e["key"] for e in entries] == ["a", "bare"]
    assert [s["reason"] for s in skipped] == ["unsafe_or_empty_key"]


def test_bibtex_brace_counting_fallback_reads_backslash_brace_as_brace(tmp_path):
    bib = BIB + "@article{b,\n author = {Temkin, H.\\},\n title = {{Beta}},\n year = {1992}\n}\n"
    with pytest.raises(ParseError):
        parse_bibtex(bib)
    result, record = _run(tmp_path, r"Text \cite{a,b}.", files={"refs.bib": bib})
    assert record["status"] == "success"
    assert any("BibTeX brace counting" in n for n in record["normalization_notes"])
    assert {b["citation_key"] for b in result["bibtex"]} == {"a", "b"}
    (tmp_path / "s").mkdir()
    _, strict = _run(tmp_path / "s", r"Text \cite{a,b}.", files={"refs.bib": bib}, tolerant=False)
    assert strict["status"] != "success"


def test_if_zero_newline_idiom_selects_false_branch(tmp_path):
    result, record = _run(tmp_path, "Kept \\cite{a}.\n\\if0\nHidden text.\n\\fi\nAfter.")
    assert record["status"] == "success"
    assert _sentences(result) == [r"Kept \cite{a}.", "After."]


def test_preamble_patch_of_package_internals_is_skipped(tmp_path):
    preamble = ("\\usepackage{etoolbox}\\makeatletter\n"
                "\\patchcmd{\\NAT@test}{\\else\\NAT@nm}{\\else\\NAT@nmfmt{\\NAT@nm}}{}{}\n\\makeatother")
    result, record = _run(tmp_path, r"Text \cite{a}.", preamble=preamble)
    assert record["status"] == "success"
    assert r"ADR-005 preamble patch skipped: \patchcmd \NAT@test" in record["normalization_notes"]


def test_group_open_at_end_of_document_is_closed_there(tmp_path):
    body = ("\\section{One}\n{\\color{black}\nFirst \\cite{a}.\n\\section{Two}\nSecond.\n")
    result, record = _run(tmp_path, body, preamble=r"\usepackage{xcolor}")
    assert record["status"] == "success"
    assert "ADR-005 1 brace group(s) open at end of document closed there" in record["normalization_notes"]
    elements = {e["element_id"]: e for e in result["elements"]}
    parents = {h["element_id"]: h["parent_id"] for h in result["hierarchy"]}
    headings = {e["content"]: parents[e["element_id"]] for e in result["elements"] if e["kind"] == "heading"}
    assert {elements[p]["kind"] for p in headings.values()} == {"document"}


def test_group_with_extra_closing_brace_is_left_unchanged(tmp_path):
    _, record = _run(tmp_path, "Text \\cite{a}.} {\\color{black} open")
    assert not any("brace group" in n for n in record.get("normalization_notes", []))


def test_unknown_caption_command_kept_and_counted(tmp_path):
    body = r"Text \cite{a}.\begin{figure}\caption{Flow \textrightarrow{} result.}\end{figure}"
    result, record = _run(tmp_path, body)
    assert record["status"] == "success"
    assert record["unverified_constructs"]["caption:textrightarrow"] == 1
    figures = [e["content"] for e in result["elements"] if e["kind"] == "figure"]
    assert figures == [r"\caption{Flow \textrightarrow{} result.}"]


def test_pos_acknowledgments_is_a_declaration(tmp_path):
    body = "Text \\cite{a}.\n\\acknowledgments\nWe thank the board."
    result, record = _run(tmp_path, body, preamble=r"\usepackage{pos}")
    assert record["status"] == "success"
    components = [e for e in result["elements"] if e["kind"] == "component"]
    assert [c["content"] for c in components] == ["acknowledgments"]
    assert "We thank the board." in _sentences(result)


def _rows(payload):
    for record in payload["versions"]:
        record.update(arxiv_id="2501.00001", mssv="24120260")
    return [("2501.00001", "24120260", r["version"], None, {}) for r in payload["versions"]]


@pytest.mark.parametrize("citation", [r"\cite{}", r"\cite{ }", r"\citep[p.~3]{}", r"\nocite{}"])
def test_audit_reads_fully_empty_citation_like_the_tolerant_parser(tmp_path, citation):
    """Cohort 0051 (24120035): the tolerant parser kept ``\\cite{}`` literal, the audit refused it."""
    from scripts import m2_b2_audit as audit
    result, record = _run(tmp_path, "Text " + citation + r" and \cite{a}.")
    assert record["status"] == "success"
    rows = _rows(result)
    assert audit.audit_publication(result, rows, tolerant=True)[1]["verified"]
    with pytest.raises(ParseError, match="Unsupported/empty citation key syntax"):
        audit.audit_publication(result, rows)  # strict profile still refuses


def test_attempt_audit_takes_profile_from_run_definition(tmp_path, monkeypatch):
    import json
    from scripts import m2_b2_audit as audit
    from src.m2 import runner
    from tests.m2_bbl.test_group_a import _write_paper_corpus
    monkeypatch.setattr(runner, "VersionExecutor", lambda seconds: lambda version, func, args: func(*args))
    corpus = tmp_path / "corpus"
    _write_paper_corpus(corpus, "2508.10001", {1: {
        "main.tex": "\\documentclass{article}\\begin{document}Text \\cite{} and \\cite{a}."
                    "\\bibliography{refs}\\end{document}", "refs.bib": BIB}})
    attempt = json.loads(runner.encoded(runner.run(corpus, tmp_path / "output", tolerant=True)))
    assert attempt["statuses"] == {"success": 1}
    result = audit.audit_attempt(attempt, runner.selection(corpus), runner,
                                 expected_parser_commit=attempt["provenance"]["git_commit"])
    assert result["verified"]
