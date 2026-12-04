"""Tolerant presentation parsing must preserve scientific arguments and structure."""
import pytest
from test_m2_bulk_command_recovery import result
from test_m2_cross_team_recovery import contents


@pytest.mark.parametrize("box", [
    r"\fcolorbox{red}{white}{Measured $x=y$ \cite{k}}",
    r"\fcolorbox[rgb]{1,0,0}{1,1,1}{Measured $x=y$ \cite{k}}",
    r"\fcolorbox[rgb]{1,0,0}[gray]{1}{Measured $x=y$ \cite{k}}",
])
def test_color_frame_signature_preserves_science_and_next_argument(tmp_path, box):
    r = result(tmp_path, "Before. " + box + r", after.{Kept.}\bibliography{refs}", pre=r"\usepackage{xcolor}")
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert r"Measured $x=y$ \cite{k}, after." in contents(r)
    assert "Kept." in contents(r)
    assert r["versions"][0]["normalization_notes"]


@pytest.mark.parametrize("body,pre", [
    (r"\fcolorbox{r}{w}{\unknown{Science}}", r"\usepackage{xcolor}"),
    (r"\fcolorbox{r}{w}{Unclosed", r"\usepackage{xcolor}"),
    (r"\fcolorbox{r}{w}{Science}", ""),
])
def test_color_frame_never_strips_unknown_semantics_or_malformed_input(tmp_path, body, pre):
    assert result(tmp_path, body, pre=pre)["versions"][0]["status"] != "success"


def test_color_frame_local_override_has_precedence(tmp_path):
    r = result(tmp_path, r"\fcolorbox{a}{b}{Kept.}", pre=r"\usepackage{xcolor}\newcommand{\fcolorbox}[3]{Local #3}")
    assert r["versions"][0]["status"] == "success" and "Local Kept." in contents(r)


@pytest.mark.parametrize("cls", ["wlscirep", "optica-article", "informs3", "informs4"])
def test_class_loaded_amstext_preserves_prose_math_citation(tmp_path, cls):
    r = result(tmp_path, r'Before \text{Exact $x$ \cite{k}}, after.\bibliography{refs}', cls=cls)
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert r"Before Exact $x$ \cite{k}, after." in contents(r)


def test_ams_proof_trivlist_items_keep_prefix_nested_math_and_citations(tmp_path):
    r = result(tmp_path, r"\section{Result}\begin{proof}Introduction.\item First $x$."
        r"\item[Case B] Second \cite{k}.\begin{itemize}\item Nested.\end{itemize}"
        r"\end{proof}After.\bibliography{refs}", pre=r"\usepackage{amsthm}")
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert len([n for n in r["elements"] if n["kind"] == "item"]) == 3
    assert all(x in contents(r) for x in ["Introduction.", "First $x$.", r"Second \cite{k}.", "Nested.", "After."])


def test_unowned_item_still_requires_list_semantics(tmp_path):
    assert result(tmp_path, r"Before.\item Science.")["versions"][0]["status"] != "success"


@pytest.mark.parametrize("provider", ["natbib", "ijcai25", "aaai2026", "acl"])
def test_short_citation_generated_by_macro_keeps_evidence(tmp_path, provider):
    r = result(tmp_path, r"Before \inlinecite{k}.\bibliography{refs}",
        pre=r"\usepackage{" + provider + r"}\newcommand{\inlinecite}[1]{\citeauthor{#1}~\shortcite{#1}}")
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert r"\citeauthor{k}" in contents(r) and r"\citeyear{k}" in contents(r)


def test_short_citation_missing_evidence_still_fails(tmp_path):
    r = result(tmp_path, r"\shortcite{missing}\bibliography{refs}", pre=r"\usepackage{natbib}")
    assert r["versions"][0]["status"] != "success"


def test_informs_command_proof_preserves_title_body_math_and_hierarchy(tmp_path):
    r = result(tmp_path, r"\section{Results}\proof{Proof of Theorem 1}First $x=y$."
        r"\begin{itemize}\item Evidence \cite{k}.\end{itemize}\endproof After.\bibliography{refs}", cls="informs3")
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert all(x in contents(r) for x in ["Proof of Theorem 1", "First $x=y$.", r"Evidence \cite{k}.", "After."])
    assert len([n for n in r["elements"] if n["kind"] == "item"]) == 1


def test_informs_proof_local_override_retains_content(tmp_path):
    r = result(tmp_path, r"\proof{Kept.}", cls="informs3", pre=r"\newcommand{\proof}[1]{Local #1}")
    assert r["versions"][0]["status"] == "success" and "Local Kept." in contents(r)


@pytest.mark.parametrize("body", [r"\proof{Proof}Unclosed.", r"\proof{Proof}\proof{Nested}X.\endproof\endproof"])
def test_informs_unbalanced_or_nested_command_proof_is_explicit(tmp_path, body):
    assert result(tmp_path, body, cls="informs3")["versions"][0]["status"] != "success"


def test_endnote_content_keeps_nested_math_and_citation_once(tmp_path):
    r = result(tmp_path, r"Body\endnote{Note $x$ \cite{k}.}. After.\theendnotes\bibliography{refs}", pre=r"\usepackage{endnotes}")
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert contents(r).count(r"Note $x$ \cite{k}.") == 1
    assert r["versions"][0]["normalization_notes"]


@pytest.mark.parametrize("body", [r"\endnote{\unknown{Hidden}}", r"\endnotemark[1]"])
def test_endnote_unverified_semantics_not_skipped(tmp_path, body):
    assert result(tmp_path, body, pre=r"\usepackage{endnotes}")["versions"][0]["status"] != "success"


@pytest.mark.parametrize("body", [r"\numberwithin{equation}{section}", r"\@addtoreset{equation}{section}",
    r"\@removefromreset{equation}{section}", r"\hfil\vfil\hss\vss\relax"])
def test_presentation_declarations_preserve_next_group_and_math(tmp_path, body):
    r = result(tmp_path, body + r"{Measured $x$ \cite{k}.}\bibliography{refs}", cls="amsart")
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert r"Measured $x$ \cite{k}." in contents(r)


@pytest.mark.parametrize("body", [r"\@addtoreset{unknown}{section}", r"\numberwithin{equation}{unknown}"])
def test_counter_declarations_do_not_invent_unknown_counters(tmp_path, body):
    assert result(tmp_path, body, cls="amsart")["versions"][0]["status"] != "success"


def test_ieee_appendix_boundary_retains_heading_and_math(tmp_path):
    r = result(tmp_path, r"\section{Main}Result.\appendices\section{Proofs}Appendix $x$." , cls="IEEEtran")
    assert r["versions"][0]["status"] == "success", r["versions"]
    headings = [n["content"] for n in r["elements"] if n["kind"] == "heading"]
    assert headings == ["Main", "Proofs"] and "Appendix $x$." in contents(r)


def test_unused_natbib_alias_definition_is_not_a_citation_or_body_prose(tmp_path):
    r = result(tmp_path, r"\defcitealias{unused}{R22}Science $x$." , pre=r"\usepackage{natbib}")
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert "Science $x$." in contents(r) and "R22" not in contents(r)


def test_natbib_alias_use_preserves_display_label_and_canonical_evidence(tmp_path):
    r = result(tmp_path, r"\defcitealias{k}{R22}See \citetalias{k}; also \citepalias{k}.\bibliography{refs}", pre=r"\usepackage{natbib}")
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert r"\citetalias{k}" in contents(r) and r"\citepalias{k}" in contents(r)
    assert any(x.get("label") == "R22" for x in r["versions"][0]["layout_metadata"])


@pytest.mark.parametrize("body", [r"\defcitealias{k}{One}\defcitealias{k}{Other}\citetalias{k}",
    r"\defcitealias{k}{R22}\citetalias{missing}"])
def test_citation_alias_ambiguity_or_missing_evidence_remains_error(tmp_path, body):
    assert result(tmp_path, body, pre=r"\usepackage{natbib}")["versions"][0]["status"] != "success"



def test_ams_implicit_list_items_follow_last_prefix_heading(tmp_path):
    r = result(tmp_path, r"\begin{proof}Introduction.\paragraph{B. Minimality}Explanation."
        r"\item[(i)] First $x$.\item[(ii)] Second \cite{k}.\end{proof}\bibliography{refs}", pre=r"\usepackage{amsthm}")
    assert r["versions"][0]["status"] == "success", r["versions"]
    heading = next(n["element_id"] for n in r["elements"] if n["kind"] == "heading" and n["content"] == "B. Minimality")
    items = {n["element_id"] for n in r["elements"] if n["kind"] == "item"}
    assert len(items) == 2
    assert all(e["parent_id"] == heading for e in r["hierarchy"] if e["element_id"] in items)



def test_primitive_relax_preserves_parentheses_and_ignores_control_word_separator(tmp_path):
    r = result(tmp_path, r"Before (\relax top panel) and (\relax bottom panel).")
    assert r["versions"][0]["status"] == "success"
    assert "Before (top panel) and (bottom panel)." in contents(r)
