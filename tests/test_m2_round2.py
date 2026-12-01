"""Round 2: self-contained bibliography and literal proof redeclarations."""
from pathlib import Path
import pytest
from src.m2.parser import parse_versions
from src.m2.runner import validate_tables
from src.m2.bibliography import parse_bibtex

def parse(tmp_path, body, *, preamble="", bib=None, document_class="article"):
    (tmp_path / "main.tex").write_text(
        r"\documentclass{" + document_class + "}" + preamble
        + r"\begin{document}" + body + r"\end{document}", encoding="utf8")
    if bib is not None:
        (tmp_path / "refs.bib").write_text(bib, encoding="utf8")
    result = parse_versions("2508.00001", [(1, tmp_path)])
    validate_tables(result)
    return result

BIB = "@article{k,title={Scientific evidence},author={Doe, Jane},journal={Evidence Journal},year={2025}}"

def content(result):
    assert result["versions"][0]["status"] == "success", result["versions"]
    return " ".join(x["content"] for x in result["elements"])

@pytest.mark.parametrize("missing", ["IEEEabrv", "unused-journal-strings"])
def test_missing_unused_string_library_does_not_discard_self_contained_entries(tmp_path, missing):
    r = parse(tmp_path, r"\section{Results}Science $x=y$ \cite{k}.\bibliography{" + missing + ",refs}", bib=BIB)
    text = content(r)
    assert "Science $x=y$" in text and r"\cite{k}" in text
    row = r["bibtex"][0]
    assert (row["citation_key"], row["title"], row["authors"], row["journal"], row["year"]) == (
        "k", "Scientific evidence", ["Doe, Jane"], "Evidence Journal", 2025)
    record = r["versions"][0]
    assert {e["key"] for e in record["bibliography_evidence"]} == {"k"}
    assert any("missing" in note.lower() and missing in note for note in record["normalization_notes"])
    assert all(e["version"] == 1 for e in r["hierarchy"])

@pytest.mark.parametrize("bib,body", [
    (BIB.replace("{Evidence Journal}", "IEEE_J_IT"), r"\cite{k}.\bibliography{IEEEabrv,refs}"),
    (BIB, r"\cite{absent}.\bibliography{IEEEabrv,refs}"),
    (BIB, r"\nocite{*}.\bibliography{IEEEabrv,refs}"),
    (BIB, r"\cite{k}.\bibliography{../foreign,refs}"),
])
def test_required_missing_bibliography_or_unsafe_path_still_rejected(tmp_path, bib, body):
    r = parse(tmp_path, body, bib=bib)
    assert r["versions"][0]["status"] == "parse_error"
    assert not r["hierarchy"]

def test_missing_library_does_not_invent_unresolved_values(tmp_path):
    r = parse(tmp_path, r"\cite{k}.\bibliography{IEEEabrv,refs}", bib=BIB.replace("{Evidence Journal}", "IEEE_J_IT"))
    assert r["versions"][0]["status"] == "parse_error"
    assert not r["bibtex"]

def test_bibtex_reader_reports_external_strings_without_changing_default_fields():
    original = parse_bibtex(BIB.replace("{Evidence Journal}", "IEEE_J_IT"))
    unresolved = set()
    actual = parse_bibtex(BIB.replace("{Evidence Journal}", "IEEE_J_IT"), unresolved_strings=unresolved)
    assert actual == original
    assert unresolved == {"ieee_j_it"}

def test_supplied_string_definition_remains_usable_with_unneeded_missing_file(tmp_path):
    r = parse(tmp_path, r"\cite{k}.\bibliography{unused,refs}",
              bib='@string{j = "Verified journal"}\n' + BIB.replace("{Evidence Journal}", "j"))
    content(r)
    assert r["bibtex"][0]["journal"] == "Verified journal"

@pytest.mark.parametrize("heading", [None, r"Proof of $x=y$ using \cite{k}"])
def test_literal_renewed_proof_preserves_label_body_ending_and_next_section(tmp_path, heading):
    definition = r"\usepackage{amsthm}\renewenvironment{proof}[1][Proof]{\par\noindent\textit{#1.}\ }{\hfill$\blacksquare$\par\medskip}"
    proof = r"\begin{proof}" + ("[" + heading + "]" if heading else "")
    r = parse(tmp_path, r"\section{Theorem}" + proof + r"Scientific argument \cite{k}."
              r"\begin{equation}E=mc^2\end{equation}\end{proof}"
              r"\section{Next}Following content.\bibliography{refs}", preamble=definition, bib=BIB)
    text = content(r)
    assert "Scientific argument" in text and "Following content." in text and r"$\blacksquare$" in text
    assert ("Proof of $x=y$ using" if heading else "Proof.") in text
    nodes = {x["element_id"]: x for x in r["elements"]}
    proof_ids = {key for key, x in nodes.items() if x["kind"] == "component" and x["content"] == "proof"}
    assert len(proof_ids) == 1
    own = {e["element_id"]: e["parent_id"] for e in r["hierarchy"] if e["version"] == 1}
    for key, node in nodes.items():
        if "Scientific argument" in (node["content"] or "") or node["kind"] == "block_formula":
            cur = key
            while cur in own and cur not in proof_ids:
                cur = own[cur]
            assert cur in proof_ids
    assert r["bibtex"][0]["citation_key"] == "k"

def test_zero_argument_renewed_proof_keeps_explicit_terminal_math(tmp_path):
    r = parse(tmp_path, r"\begin{proof}Argument.\end{proof}After.",
        preamble=r"\usepackage{amsthm}\renewenvironment{proof}{\smallskip\noindent\emph{\textbf{Proof.}}}{\hfill$\square$\par}")
    text = content(r)
    assert "Proof." in text and "Argument." in text and r"$\square$" in text and "After." in text

@pytest.mark.parametrize("preamble,body", [
    (r"\renewenvironment{proof}{\setcounter{section}{20}Proof.}{After.}", r"\begin{proof}Argument.\end{proof}"),
    (r"{\renewenvironment{proof}{Proof.}{End.}}", r"\begin{proof}Argument.\end{proof}"),
    (r"\newcommand{\hfill}{Visible tail.}\renewenvironment{proof}{Proof.}{\hfill}", r"\begin{proof}Argument.\end{proof}"),
    ("", r"\renewenvironment{proof}{Proof.}{End.}\begin{proof}Argument.\end{proof}"),
])
def test_unsupported_scoped_or_stateful_renewed_proof_is_not_silently_erased(tmp_path, preamble, body):
    r = parse(tmp_path, body, preamble=preamble)
    assert r["versions"][0]["status"] == "parse_error"
    assert not r["hierarchy"]

def test_missing_library_never_borrows_bibliography_from_another_version(tmp_path):
    a = tmp_path / "v1"; b = tmp_path / "v2"; a.mkdir(); b.mkdir()
    parse(a, r"\cite{k}.\bibliography{refs}", bib=BIB)
    parse(b, r"\cite{k}.\bibliography{IEEEabrv,refs}", bib=BIB.replace("{k,", "{other,"))
    r = parse_versions("2508.00001", [(1,a),(2,b)])
    assert [x["status"] for x in r["versions"]] == ["success", "parse_error"]
    assert all(e["version"] == 1 for e in r["hierarchy"])


def test_later_format_macro_override_cannot_be_hidden_by_literal_proof(tmp_path):
    r = parse(tmp_path, r"\begin{proof}Argument.\end{proof}",
        preamble=r"\usepackage{amsthm}\renewenvironment{proof}{\textit{Proof.}}{\hfill$\square$}"
        r"\renewcommand{\textit}[1]{Scientific prefix: #1}")
    assert r["versions"][0]["status"] == "parse_error"
    assert "override" in r["versions"][0]["error"]
    assert not r["hierarchy"]

def test_existing_inline_evidence_does_not_newly_require_missing_bib(tmp_path):
    body = (r"\cite{k}.\begin{thebibliography}{9}\bibitem{k}Jane Doe."
            r"\newblock Scientific evidence.\newblock Evidence Journal, 2025."
            r"\end{thebibliography}\bibliography{missing,refs}")
    r = parse(tmp_path, body, bib="@article{unused,title={Other},journal=external}")
    content(r)
    assert {e["citation_key"] for e in r["bibtex"]} == {"k"}

def test_proof_redeclaration_without_verified_provider_remains_unsupported(tmp_path):
    r = parse(tmp_path, r"\begin{proof}Argument.\end{proof}",
        preamble=r"\renewenvironment{proof}{Proof.}{\hfill$\square$}")
    assert r["versions"][0]["status"] == "parse_error"


def test_threeparttable_preserves_caption_cells_notes_citations_and_order(tmp_path):
    table = (r"\begin{threeparttable}\caption{Measured $x=y$ using \cite{k}.}"
             r"\begin{tabular}{lc}Method & Score\\ A & $1.2\pm0.3$\\\end{tabular}"
             r"\begin{tablenotes}\item[a]Scientific qualification \cite{k}.\end{tablenotes}"
             r"\end{threeparttable}")
    r = parse(tmp_path, r"\section{Results}Before." + table + r"After.\bibliography{refs}",
        preamble=r"\usepackage{threeparttable}", bib=BIB)
    text = content(r)
    leaf = next(n for n in r["elements"] if n["kind"] == "figure")
    assert r"\caption{Measured $x=y$ using \cite{k}.}" in leaf["content"]
    assert "Method & Score" in leaf["content"] and r"$1.2\pm0.3$" in leaf["content"]
    assert "Scientific qualification" in leaf["content"] and r"\cite{k}" in leaf["content"]
    assert text.index("Before.") < text.index("Measured") < text.index("After.")
    assert any(e["version"] == 1 and e["element_id"] == leaf["element_id"] for e in r["hierarchy"])
    assert r["bibtex"][0]["citation_key"] == "k"

@pytest.mark.parametrize("preamble,option", [
    ("", ""),
    (r"\usepackage{threeparttable}\renewenvironment{threeparttable}{Lost scientific prefix.}{Tail.}", ""),
    (r"\usepackage{threeparttable}\def\threeparttable{Scientific prefix.}", ""),
    (r"\usepackage{threeparttable}", r"[\dynamic]"),
])
def test_threeparttable_unknown_provider_or_local_semantics_rejected(tmp_path,preamble,option):
    r = parse(tmp_path, r"\begin{threeparttable}" + option + r"\caption{Data.}"
        r"\begin{tabular}{l}Cell\\\end{tabular}\end{threeparttable}", preamble=preamble)
    assert r["versions"][0]["status"] == "parse_error"
    assert not r["hierarchy"]


def test_union_conflicting_entry_type_is_explicit_without_inventing_metadata():
    from src.m2.bibliography import unify
    old = parse_bibtex("@article{preprint,title={Same study},author={Doe, Jane},year={2024},journal={arXiv:2409.14011}}")
    new = parse_bibtex("@inproceedings{conference,title={Same study},author={Doe, Jane},year={2025}}")
    rows, aliases, conflicts = unify("2508.09655", {2: old, 3: new})
    assert len(rows) == 1
    assert aliases == {2: {"preprint": "preprint"}, 3: {"conference": "preprint"}}
    assert rows[0]["entry_type"] == "article"  # existing source-first policy; not adjudication
    assert rows[0]["year"] == 2024
    by_field = {x["field"]: x for x in conflicts}
    assert by_field["entry_type"] == dict(citation_key="preprint", field="entry_type",
                                          kept="article", observed="inproceedings", version=3)
    assert by_field["year"]["observed"] == 2025
    assert old[0]["entry_type"] == "article" and new[0]["entry_type"] == "inproceedings"


def test_union_complementary_fields_still_merge_without_spurious_conflict():
    from src.m2.bibliography import unify
    a = parse_bibtex("@article{old,title={Same study},author={Doe, Jane},year={2024}}")
    b = parse_bibtex("@article{new,title={Same study},author={Doe, Jane},doi={10.1234/verified}}")
    rows, aliases, conflicts = unify("2508.00001", {1: a, 2: b})
    assert len(rows) == 1 and rows[0]["year"] == 2024 and rows[0]["doi"] == "10.1234/verified"
    assert aliases[2] == {"new": "old"}
    assert conflicts == []


def test_union_different_doi_remains_distinct_even_with_equal_title_authors():
    from src.m2.bibliography import unify
    a = parse_bibtex("@article{a,title={Same study},author={Doe, Jane},doi={10.1234/a}}")
    b = parse_bibtex("@article{b,title={Same study},author={Doe, Jane},doi={10.1234/b}}")
    rows, aliases, conflicts = unify("2508.00001", {1: a, 2: b})
    assert len(rows) == 2 and aliases[2] == {"b": "b"}
    assert conflicts == []
