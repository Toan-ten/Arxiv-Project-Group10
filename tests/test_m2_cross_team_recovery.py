"""Evidence-driven recovery; independent implementation, no reference code copied."""
from pathlib import Path
import pytest
from src.m2.parser import parse_versions
from src.m2 import runner

AID = "2508.00001"

def parse(tmp_path, files, *, other=None):
    sources = []
    for version, data in [(1, files)] + ([(2, other)] if other else []):
        root = tmp_path / f"v{version}"
        root.mkdir()
        for name, value in data.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value, encoding="utf8")
        sources.append((version, root))
    result = parse_versions(AID, sources)
    runner.validate_tables(result)
    return result

def document(body, preamble="", title=""):
    return (r"\documentclass{article}" + preamble + (r"\title{" + title + "}" if title else "")
            + r"\begin{document}" + body + r"\end{document}")

def contents(result):
    return " ".join(row["content"] or "" for row in result["elements"])

@pytest.mark.parametrize("role", ["Supplementary material", "Supplementary materials", "Supporting information"])
def test_parenthesized_explicit_supplement_title_is_role_not_length(tmp_path, role):
    r = parse(tmp_path, {"article.tex": document(r"\section{Results}Main $x=y$."),
        "longer.tex": document("Separate supplement. " * 20, title="Measured Science (" + role + ")")})
    rec = r["versions"][0]
    assert rec["status"] == "success", rec
    assert rec["root"] == "article.tex"
    assert "Main $x=y$." in contents(r) and "Separate supplement" not in contents(r)
    assert rec["root_selection"]["selected"] == "article.tex"

@pytest.mark.parametrize("title", ["A study of supplementary material", "Measured Science (Supplementary material) and analysis", "Independent results"])
def test_scientific_title_or_two_independent_documents_is_not_a_role(tmp_path, title):
    r = parse(tmp_path, {"main.tex": document("Short main."), "other.tex": document("Long independent content. " * 20, title=title)})
    assert r["versions"][0]["status"] == "parse_error"
    assert "found 2" in r["versions"][0]["error"]

def test_role_cannot_bypass_local_title_override(tmp_path):
    r = parse(tmp_path, {"a.tex": document("Main."), "b.tex": document("Other.",
        r"\renewcommand{\title}[1]{}", "Science (Supplementary material)")})
    assert "found 2" in r["versions"][0]["error"]

def test_multibib_explicit_resource_preserves_keys_and_own_version(tmp_path):
    pre = r"\usepackage{multibib}\newcites{lit}{Secondary references}"
    first = {"main.tex": document(r"\section{Results}Before \cite{k}. Then \citelit{other}."
        r"\bibliography{refs}\bibliographystylelit{plain}\bibliographylit{lit}", pre),
        "refs.bib": "@article{k,title={First science},year={2024}}",
        "lit.bib": "@article{other,title={Second science},year={2025}}"}
    r = parse(tmp_path, first)
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert {row["citation_key"] for row in r["bibtex"]} == {"k", "other"}
    assert r"\citelit{other}" in contents(r)
    assert {e["version"] for e in r["hierarchy"]} == {1}
    assert "First science" not in contents(r) and "Second science" not in contents(r)
    assert set(r["versions"][0]["bibliography_files"]) == {"refs.bib", "lit.bib"}

@pytest.mark.parametrize("pre", [r"\newcites{lit}{References}", r"\usepackage{multibib}\newcites{\dynamic}{References}",
    r"\usepackage{multibib}{\newcites{lit}{References}}"])
def test_unproved_multibib_cannot_load_candidate(tmp_path, pre):
    r = parse(tmp_path, {"main.tex": document(r"Visible \citelit{k}.\bibliographylit{unused}", pre),
        "unused.bib": "@article{k,title={Not proved}}"})
    assert r["versions"][0]["status"] == "parse_error"
    assert not r["bibtex"]

def test_multibib_missing_resource_and_conflicting_keys_stay_error(tmp_path):
    pre = r"\usepackage{multibib}\newcites{lit}{References}"
    r = parse(tmp_path, {"main.tex": document(r"Visible \citelit{k}.\bibliographylit{missing}", pre),
        "unrelated.bib": "@article{k,title={Wrong database}}"})
    assert r["versions"][0]["status"] == "parse_error" and not r["bibtex"]

def test_missing_content_include_is_not_empty_and_undeclared_bib_not_evidence(tmp_path):
    r = parse(tmp_path, {"main.tex": document(r"Text before. \input{missing_proof} Text after.")})
    assert r["versions"][0]["status"] == "parse_error"
    assert "missing_proof" in r["versions"][0]["error"]
    assert not r["elements"]

def test_undeclared_candidate_is_not_accepted(tmp_path):
    r = parse(tmp_path, {"main.tex": document(r"A \cite{k}."), "template.bib": "@article{k,title={Template work}}"})
    assert r["versions"][0]["status"] == "parse_error" and not r["bibtex"]

def test_interleaved_math_list_and_nested_heading_keep_order_and_parent(tmp_path):
    r = parse(tmp_path, {"main.tex": document(r"\section{Our \textbf{important} results}Sentence A."
        r"\[x=y\]Sentence B.\begin{enumerate}\item First item.\item Second item.\end{enumerate}Sentence C.")})
    assert r["versions"][0]["status"] == "success", r["versions"]
    rows = r["elements"]
    order = [x["content"] for x in rows]
    assert "Our important results" in order
    positions = [next(i for i,x in enumerate(rows) if value in (x["content"] or ""))
                 for value in ["Sentence A.", "x=y", "Sentence B.", "First item.", "Second item.", "Sentence C."]]
    assert positions == sorted(positions)
    by_id = {x["element_id"]: x for x in rows}
    for edge in r["hierarchy"]:
        if by_id[edge["element_id"]]["content"] in {"First item.", "Second item."}:
            assert by_id[edge["parent_id"]]["kind"] == "item"


def test_multibib_different_works_under_one_key_are_not_merged(tmp_path):
    pre = r"\usepackage{multibib}\newcites{lit}{Secondary}"
    r = parse(tmp_path, {"main.tex": document(r"\cite{k}.\citelit{k}.\bibliography{a}\bibliographylit{b}", pre),
        "a.bib": "@article{k,title={First work},year={2024}}",
        "b.bib": "@article{k,title={Different work},year={2025}}"})
    assert r["versions"][0]["status"] == "parse_error"
    assert "Conflicting multibib key" in r["versions"][0]["error"]
    assert not r["bibtex"] and not r["hierarchy"]

def test_multibib_local_override_remains_visible(tmp_path):
    pre = (r"\usepackage{multibib}\newcites{lit}{Secondary}"
           r"\newcommand{\bibliographylit}[1]{Visible #1.}")
    r = parse(tmp_path, {"main.tex": document(r"Before.\bibliographylit{science}After.", pre)})
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert "Visible science." in contents(r)


def test_multibib_same_version_only_and_aliases_once(tmp_path):
    pre = r"\usepackage{multibib}\newcites{lit}{Secondary}"
    first = {"main.tex": document(r"A \citelit{k}.\bibliographylit{refs}", pre),
        "refs.bib": "@article{k,title={First work},year={2024}}"}
    second = {"main.tex": document(r"B \citelit{k}.\bibliographylit{refs}", pre)}
    r = parse(tmp_path, first, other=second)
    assert [v["status"] for v in r["versions"]] == ["success", "parse_error"]
    assert {e["version"] for e in r["hierarchy"]} == {1}
    assert r["versions"][0]["citation_aliases"] == {"k": "k"}

@pytest.mark.parametrize("suffixes,titles", [("lit,other", "Secondary,Other"), ("lit,other", "{Secondary, with comma},Other")])
def test_multibib_balanced_multiple_lists(tmp_path, suffixes, titles):
    pre = r"\usepackage{multibib}\newcites{" + suffixes + "}{" + titles + "}"
    r = parse(tmp_path, {"main.tex": document(r"A \citelit{k}. B \citeother{q}.\bibliographylit{a}\bibliographyother{b}", pre),
        "a.bib": "@article{k,title={First work}}", "b.bib": "@article{q,title={Second work}}"})
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert {b["citation_key"] for b in r["bibtex"]} == {"k", "q"}


def test_explicit_multibib_path_traversal_is_not_replaced_by_candidate(tmp_path):
    pre = r"\usepackage{multibib}\newcites{lit}{Secondary}"
    r = parse(tmp_path, {"main.tex": document(r"A \citelit{k}.\bibliographylit{../outside}", pre),
        "outside.bib": "@article{k,title={Not the declared file}}"})
    assert r["versions"][0]["status"] == "parse_error"
    assert not r["bibtex"]


@pytest.mark.parametrize("title", [r"\input{hidden}", r"\unknown{Visible}", r"\cite{secret}"])
def test_multibib_title_cannot_hide_executed_content_or_citation(tmp_path, title):
    pre = r"\usepackage{multibib}\newcites{lit}{" + title + "}"
    r = parse(tmp_path, {"main.tex": document(r"Visible \citelit{k}.\bibliographylit{refs}", pre),
        "refs.bib": "@article{k,title={Real reference}}", "hidden.tex": "Scientific content."})
    assert r["versions"][0]["status"] == "parse_error"
    assert not r["elements"]


def test_multibib_source_literal_title_macro_is_proven(tmp_path):
    pre = r"\usepackage{multibib}\newcommand{\SM}{Mentor Attributes}\newcites{lit}{References: \SM{}}"
    r = parse(tmp_path, {"main.tex": document(r"Visible \citelit{k}.\bibliographylit{refs}", pre),
        "refs.bib": "@article{k,title={Real reference}}"})
    assert r["versions"][0]["status"] == "success", r["versions"]


def test_multibib_title_macro_redefinition_is_not_silently_used(tmp_path):
    pre = (r"\usepackage{multibib}\newcommand{\SM}{Safe}\newcites{lit}{\SM}"
           r"\renewcommand{\SM}{\input{hidden}}")
    r = parse(tmp_path, {"main.tex": document(r"Visible \citelit{k}.\bibliographylit{refs}", pre),
        "refs.bib": "@article{k,title={Real reference}}", "hidden.tex": "Scientific content."})
    assert r["versions"][0]["status"] == "parse_error"


def test_multibib_resource_optional_syntax_is_not_guessed(tmp_path):
    pre = r"\usepackage{multibib}\newcites{lit}{References}"
    r = parse(tmp_path, {"main.tex": document(r"Visible \citelit{k}.\bibliographylit[unknown]{refs}", pre),
        "refs.bib": "@article{k,title={Real reference}}"})
    assert r["versions"][0]["status"] == "parse_error"


def test_multibib_literal_title_expansion_is_bounded(tmp_path):
    title = "{" * 45 + "References" + "}" * 45
    pre = r"\usepackage{multibib}\newcites{lit}{" + title + "}"
    r = parse(tmp_path, {"main.tex": document(r"Visible \citelit{k}.\bibliographylit{refs}", pre),
        "refs.bib": "@article{k,title={Real reference}}"})
    assert r["versions"][0]["status"] == "parse_error"
    assert "Multibib title expansion depth" in r["versions"][0]["error"]


@pytest.mark.parametrize("call", [r"\citelit{k}", r"\cite{k}"])
def test_multibib_key_cannot_borrow_another_list_in_same_version(tmp_path, call):
    pre = r"\usepackage{multibib}\newcites{lit}{Secondary}"
    default = "@article{k,title={Default work}}" if "citelit" in call else "@article{q,title={Default work}}"
    secondary = "@article{q,title={Secondary work}}" if "citelit" in call else "@article{k,title={Secondary work}}"
    r = parse(tmp_path, {"main.tex": document(call + r".\bibliography{a}\bibliographylit{b}", pre),
        "a.bib": default, "b.bib": secondary})
    assert r["versions"][0]["status"] == "parse_error"
    assert not r["bibtex"]


def test_multibib_string_contexts_do_not_leak_between_lists(tmp_path):
    pre = r"\usepackage{multibib}\newcites{lit}{Secondary}"
    r = parse(tmp_path, {"main.tex": document(r"\cite{a}.\citelit{b}.\bibliography{a}\bibliographylit{b}", pre),
        "a.bib": '@string{journalname="Verified main journal"}\n@article{a,title={Default work}}',
        "b.bib": '@article{b,title={Secondary work},journal=journalname}'})
    assert r["versions"][0]["status"] == "parse_error"
    assert not r["bibtex"]


def test_multibib_generated_citation_is_checked_in_its_own_list(tmp_path):
    pre = r"\usepackage{multibib}\newcites{lit}{Secondary}\newcommand{\reference}{\citelit{k}}"
    r = parse(tmp_path, {"main.tex": document(r"\reference.\bibliography{a}\bibliographylit{b}", pre),
        "a.bib": '@article{k,title={Default work}}', "b.bib": '@article{q,title={Secondary work}}'})
    assert r["versions"][0]["status"] == "parse_error"


def test_multibib_wildcard_without_scoped_reader_is_explicitly_rejected(tmp_path):
    pre = r"\usepackage{multibib}\newcites{lit}{Secondary}"
    r = parse(tmp_path, {"main.tex": document(r"\nocite{*}\citelit{q}.\bibliography{a}\bibliographylit{b}", pre),
        "a.bib": '@article{k,title={Default work}}', "b.bib": '@article{q,title={Secondary work}}'})
    assert r["versions"][0]["status"] == "parse_error"


def test_multibib_same_catalog_string_files_remain_supported(tmp_path):
    pre = r"\usepackage{multibib}\newcites{lit}{Secondary}"
    r = parse(tmp_path, {"main.tex": document(r"\citelit{k}.\bibliographylit{strings,refs}", pre),
        "strings.bib": '@string{jn="Verified secondary journal"}',
        "refs.bib": '@article{k,title={Secondary work},journal=jn,month=jan}'})
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert r["bibtex"][0]["journal"] == "Verified secondary journal"
