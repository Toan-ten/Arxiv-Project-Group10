"""Selective recovery retains body semantics and explicit negative guards."""
import pytest
from test_m2_bulk_command_recovery import result
from test_m2_cross_team_recovery import contents

@pytest.mark.parametrize("layout", [r"\hfill", r"\relax", r"\strut", r"\hfil", r"\normalfont"])
def test_caption_presentation_keeps_all_content(tmp_path, layout):
    r = result(tmp_path, r"Before.\begin{figure}\caption{Measured " + layout + r" $x=y$ signal \cite{k}.}\end{figure}After.\bibliography{refs}")
    assert r["versions"][0]["status"] == "success", r["versions"]
    text = contents(r)
    assert all(s in text for s in ["Before.", "Measured", "$x=y$", r"\cite{k}", "After."])

@pytest.mark.parametrize("wrapper", [r"\scalebox{1.2}{Measured $x=y$ \cite{k}}", r"\rotatebox{90}{Measured $x=y$ \cite{k}}"])
def test_caption_graphics_wrappers_keep_semantics(tmp_path, wrapper):
    r = result(tmp_path, r"\begin{figure}\caption{" + wrapper + r".}\end{figure}\bibliography{refs}", pre=r"\usepackage{graphicx}")
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert all(s in contents(r) for s in ["Measured", "$x=y$", r"\cite{k}"])

@pytest.mark.parametrize("pre,body", [
    (r"\def\highlight#1{\textbf{#1}}", r"We observe \highlight{strong $x$ evidence \cite{k}}."),
    (r"\def\pair#1#2{#2 and #1}", r"\pair{First}{Second}."),
])
def test_simple_primitive_definition_expands_arguments(tmp_path, pre, body):
    r = result(tmp_path, body+r"\bibliography{refs}", pre=pre)
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert "highlight" not in contents(r) and "pair" not in contents(r)
    assert ("Second and First." in contents(r)) if "pair" in pre else (r"strong $x$ evidence \cite{k}" in contents(r))

@pytest.mark.parametrize("definition", [r"\def\bad#1,#2{#1 and #2}",r"\edef\bad#1{#1}",r"\def\bad#2{#2}"])
def test_dynamic_or_delimited_primitive_is_not_guessed(tmp_path, definition):
    r = result(tmp_path, r"\bad{Science}\bibliography{refs}", pre=definition)
    assert r["versions"][0]["status"] != "success"

@pytest.mark.parametrize("caption", [r"\scalebox{1}{\mystery{Science}}", r"\relax \cite{missing}", r"\unknown{Science}"])
def test_caption_recovery_preserves_unknown_and_missing_reference_guards(tmp_path, caption):
    r = result(tmp_path, r"\begin{figure}\caption{"+caption+r"}\end{figure}\bibliography{refs}",pre=r"\usepackage{graphicx}")
    assert r["versions"][0]["status"] != "success"

def test_caption_local_override_is_not_discarded(tmp_path):
    r = result(tmp_path, r"\begin{figure}\caption{\relax Science.}\end{figure}",pre=r"\def\relax{Visible override}")
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert "Visible override" in contents(r)


@pytest.mark.parametrize("replacement", [r"#1",r"\textcolor{blue}{#1}",r"\textbf{#1}",r"{\color{blue} #1}"])
def test_list_items_inside_proven_source_formatting_wrapper(tmp_path, replacement):
    pre = r"\usepackage{xcolor}\newcommand{\revision}[1]{"+replacement+"}"
    r = result(tmp_path, r"\section{Results}\begin{itemize}\item First.\revision{\item Measured $x=y$ \cite{k}.\begin{itemize}\item Nested.\end{itemize}}\item Last.\end{itemize}\bibliography{refs}", pre=pre)
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert len([e for e in r["elements"] if e["kind"] == "item"]) == 4
    assert all(x in contents(r) for x in ["First.",r"Measured $x=y$ \cite{k}.","Nested.","Last."])

@pytest.mark.parametrize("replacement", [r"Not just formatting #1",r"\unknown{#1}",r"\textbf{#1} Omitted text"])
def test_list_wrapper_does_not_discard_generated_semantics(tmp_path, replacement):
    r = result(tmp_path, r"\begin{itemize}\item First.\revision{\item Science.}\end{itemize}",pre=r"\newcommand{\revision}[1]{"+replacement+"}")
    assert r["versions"][0]["status"] != "success"

@pytest.mark.parametrize("package", ["cvpr","iccv"])
def test_vision_loaded_ams_text_preserves_content(tmp_path, package):
    r = result(tmp_path, r"We observe \text{a strong $x$ result \cite{k}}.\bibliography{refs}",pre=r"\usepackage{"+package+"}")
    assert r["versions"][0]["status"] == "success", r["versions"]
    assert r"a strong $x$ result \cite{k}" in contents(r)


@pytest.mark.parametrize("cls", ["informs4_supp","informs4_arXiv","informs3noheader","informs3_ssrn"])
def test_source_used_informs_variants_keep_author_relationships(tmp_path, cls):
    r = result(tmp_path, r"\ARTICLEAUTHORS{\AUTHOR{Ada}\AFF{Institute \EMAIL{ada@example.org}}}\ABSTRACT{Measured $x$ \cite{k}.}\bibliography{refs}",cls=cls)
    assert r["versions"][0]["status"] == "success",r["versions"]
    assert all(x in contents(r) for x in ["Ada","Institute","ada@example.org",r"Measured $x$ \cite{k}."])

@pytest.mark.parametrize("cls,env", [("autart","pf"),("jfm","keywords")])
def test_publisher_container_aliases_keep_science(tmp_path, cls, env):
    r = result(tmp_path,r"\begin{"+env+r"}Measured $x=y$ \cite{k}.\end{"+env+r"}\bibliography{refs}",cls=cls)
    assert r["versions"][0]["status"] == "success",r["versions"]
    assert r"Measured $x=y$ \cite{k}." in contents(r)


def test_non_wrapper_macro_remains_valid_outside_list_item_projection(tmp_path):
    r = result(tmp_path,r"\begin{itemize}\item \shortfont{Visible}.\end{itemize}",pre=r"\newcommand{\shortfont}[1]{\textbf{}#1}")
    assert r["versions"][0]["status"] == "success",r["versions"]
    assert "Visible" in contents(r)

def test_redefined_list_wrapper_is_not_treated_as_identity(tmp_path):
    r = result(tmp_path,r"\begin{itemize}\revision{\item Science.}\end{itemize}",pre=r"\newcommand{\revision}[1]{#1}\renewcommand{\revision}[1]{\textbf{#1}}")
    assert r["versions"][0]["status"] != "success"


def test_informs_funding_cascade_keeps_citation_and_body(tmp_path):
    r = result(tmp_path,r"\ARTICLEAUTHORS{\AUTHOR{Ada}\AFF{Institute}}\FUNDING{Supported by Science \cite{k}.}\section{Results}Measured $x=y$.\bibliography{refs}",cls="informs4_supp")
    assert r["versions"][0]["status"] == "success",r["versions"]
    assert r"Supported by Science \cite{k}." in contents(r) and "Measured $x=y$." in contents(r)

def test_caption_endnote_keeps_complete_visible_evidence(tmp_path):
    r = result(tmp_path,r"\begin{figure}\caption{Measured signal.\endnote{Note $x=y$ \cite{k}.}}\end{figure}\theendnotes\bibliography{refs}",pre=r"\usepackage{endnotes}")
    assert r["versions"][0]["status"] == "success",r["versions"]
    assert r"Note $x=y$ \cite{k}." in contents(r)

def test_caption_endnote_unknown_content_is_not_suppressed(tmp_path):
    r = result(tmp_path,r"\begin{figure}\caption{Signal.\endnote{\mystery{Science}}}\end{figure}",pre=r"\usepackage{endnotes}")
    assert r["versions"][0]["status"] != "success"


@pytest.mark.parametrize("env", ["assumption","claim","conjecture","problem","fact","observation","condition","notation","keywords"])
def test_known_m2_structural_vocabulary_keeps_hierarchy_without_style_execution(tmp_path,env):
    r = result(tmp_path,r"\section{Result}\begin{"+env+r"}Scientific premise $x=y$ \cite{k}.\begin{itemize}\item Evidence.\end{itemize}\end{"+env+r"}\bibliography{refs}")
    assert r["versions"][0]["status"] == "success",r["versions"]
    assert r"Scientific premise $x=y$ \cite{k}." in contents(r)
    container=next(e for e in r['elements'] if e['kind']=='component' and e['content']==env)
    child=next(e for e in r['elements'] if 'Scientific premise' in e['content'])
    assert any(e['element_id']==child['element_id'] and e['parent_id']==container['element_id'] for e in r['hierarchy'])

def test_known_container_does_not_hide_local_replacement(tmp_path):
    r=result(tmp_path,r"\begin{assumption}Science.\end{assumption}",pre=r"\newenvironment{assumption}{Generated premise.}{Generated ending.}")
    assert r['versions'][0]['status']=='success',r['versions']
    assert all(x in contents(r) for x in ['Generated premise.','Science.','Generated ending.'])

def test_unrecognized_environment_stays_explicit(tmp_path):
    r=result(tmp_path,r"\begin{unverifiedScience}Hidden $x$ \cite{k}.\end{unverifiedScience}\bibliography{refs}")
    assert r['versions'][0]['status']!='success'
