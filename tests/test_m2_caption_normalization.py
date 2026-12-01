"""Bounded caption normalization and source-backed bibliography conflicts."""
from pathlib import Path
import pytest
from src.m2.parser import parse_versions
from src.m2.runner import validate_tables

BIB="@article{k,title={Evidence},author={Doe, Jane},year={2025}}"

def parse(tmp_path, preamble, caption, *, body_prefix="", after="", version=1):
    source=(r"\documentclass{article}"+preamble+r"\begin{document}\section{Results}Before."
            +body_prefix+r"\begin{figure}\caption{"+caption+r"}\label{fig:k}"
            +r"\includegraphics{image-file}\end{figure}"+after
            +r"After.\bibliography{refs}\end{document}")
    (tmp_path/"main.tex").write_text(source,encoding="utf8")
    (tmp_path/"refs.bib").write_text(BIB,encoding="utf8")
    result=parse_versions("2508.00001",[(version,tmp_path)])
    validate_tables(result)
    return result

def figure(result):
    assert result["versions"][0]["status"]=="success",result["versions"]
    return next(x for x in result["elements"] if x["kind"]=="figure")

def test_literal_caption_macro_expands_and_preserves_graph_math_citation(tmp_path):
    r=parse(tmp_path,r"\newcommand{\pname}{{Hat-DFed}\xspace}",
            r"Cost of \pname under $x=y$ using \cite{k}.")
    leaf=figure(r)
    assert r"\caption{Cost of Hat-DFed under $x=y$ using \cite{k}.}" in leaf["content"]
    assert r"\pname" not in leaf["content"]
    assert r"\includegraphics{image-file}" in leaf["content"]
    assert r"\label" not in leaf["content"]  # existing cleanup policy
    assert r["bibtex"][0]["citation_key"]=="k"
    edges=[e for e in r["hierarchy"] if e["element_id"]==leaf["element_id"]]
    assert len(edges)==1 and edges[0]["version"]==1
    nodes={n["element_id"]:n for n in r["elements"]}
    assert nodes[edges[0]["parent_id"]]["content"]=="Results"
    assert any("Caption literal macro" in x for x in r["versions"][0]["normalization_notes"])

@pytest.mark.parametrize("caption,expected",[
 (r"\pname, measured.", "Hat-DFed, measured."),
 (r"\pname.", "Hat-DFed."),
 (r"\pname", "Hat-DFed"),
 (r"\pname under", "Hat-DFed under"),
])
def test_literal_caption_spacing_and_punctuation(tmp_path,caption,expected):
    assert r"\caption{"+expected+"}" in figure(parse(tmp_path,r"\newcommand{\pname}{{Hat-DFed}\xspace}",caption))["content"]

def test_caption_formats_expand_but_keys_paths_math_and_verbatim_are_not_rewritten(tmp_path):
    r=parse(tmp_path,r"\newcommand{\name}{LiteralName}",
            r"\textbf{\name} $\name$ \cite{k} \ref{name} \verb|\name|.")
    text=figure(r)["content"]
    assert r"\caption{LiteralName $\name$ \cite{k} \ref{name} \verb|\name|.}" in text

@pytest.mark.parametrize("preamble,prefix,after",[
 (r"\newcommand{\name}{Old}\renewcommand{\name}{New}","",""),
 (r"\newcommand{\name}{Old}",r"\renewcommand{\name}{New}",""),
 (r"\newcommand{\name}{Old}","",r"\renewcommand{\name}{Later}"),
 (r"{\newcommand{\name}{Scoped}}","",""),
 (r"\newcommand{\name}{\name}","",""),
 (r"\newcommand{\name}{\other}\newcommand{\other}{\name}","",""),
 ("","",""),
 (r"\newcommand{\name}[1]{#1}","",""),
 (r"\newcommand{\name}{Text}\let\name\relax","",""),
 (r"\newcommand{\name}{Text}","",r"\let\name\relax"),
 (r"\newcommand{\name}{Text}\newcommand{\xspace}{Lost}","",""),
])
def test_unsafe_caption_macros_do_not_become_false_normalized_success(tmp_path,preamble,prefix,after):
    # The xspace override case exercises the exact pname replacement shape.
    if r"\newcommand{\xspace}" in preamble:
        preamble=preamble.replace(r"{Text}",r"{{Text}\xspace}")
    r=parse(tmp_path,preamble,r"\name.",body_prefix=prefix,after=after)
    assert r["versions"][0]["status"]=="parse_error"
    assert not r["elements"] and not r["hierarchy"]

def test_literal_macro_defined_in_preamble_input_is_allowed(tmp_path):
    (tmp_path/"defs.tex").write_text(r"\newcommand{\name}{IncludedName}",encoding="utf8")
    assert r"\caption{IncludedName.}" in figure(parse(tmp_path,r"\input{defs}",r"\name."))["content"]

def test_caption_unknown_macro_is_not_stripped(tmp_path):
    r=parse(tmp_path,"",r"Before \undefinedcaptionmacro after.")
    assert r["versions"][0]["status"]=="parse_error"
    assert "undefinedcaptionmacro" in r["versions"][0]["error"]

def test_raw_threeparttable_keeps_cells_notes_math_and_order(tmp_path):
    table=(r"\begin{threeparttable}\caption{Measured \name at $x=y$ \cite{k}.}"
           r"\begin{tabular}{lc}Method & Score\\ A & $1.2\pm0.3$\\\end{tabular}"
           r"\begin{tablenotes}\item[a]Scientific note \cite{k}.\end{tablenotes}\end{threeparttable}")
    (tmp_path/"main.tex").write_text(r"\documentclass{article}\usepackage{threeparttable}"
        r"\newcommand{\name}{Model\xspace}\begin{document}Before."+table+r"After.\bibliography{refs}\end{document}",encoding="utf8")
    (tmp_path/"refs.bib").write_text(BIB,encoding="utf8")
    r=parse_versions("2508.00001",[(1,tmp_path)]);validate_tables(r);leaf=figure(r)
    assert r"\caption{Measured Model at $x=y$ \cite{k}.}" in leaf["content"]
    assert r"Method & Score\\ A & $1.2\pm0.3$" in leaf["content"]
    assert r"\begin{tablenotes}\item[a]Scientific note \cite{k}." in leaf["content"]
    assert [x["kind"] for x in r["elements"]]==["document","sentence","figure","sentence"]

def test_conflicting_publication_representations_keep_own_evidence_and_aliases(tmp_path):
    sources=[]
    for ver,key,entry in [
        (2,"sun2024", "@article{sun2024,title={Generalizable non-line-of-sight imaging},author={Sun, Shida and Li, Yue},year={2024},journal={arXiv:2409.14011}}"),
        (3,"sun2025", "@inproceedings{sun2025,title={Generalizable non-line-of-sight imaging},author={Sun, Shida and Li, Yue},year={2025},booktitle={IEEE/CVF ICCV}}")]:
        root=tmp_path/f"v{ver}";root.mkdir()
        (root/"main.tex").write_text(r"\documentclass{article}\begin{document}Study \cite{"+key+r"}.\bibliography{refs}\end{document}",encoding="utf8")
        (root/"refs.bib").write_text(entry,encoding="utf8");sources.append((ver,root))
    r=parse_versions("2508.09655",sources);validate_tables(r)
    assert all(x["status"]=="success" for x in r["versions"])
    records={x["version"]:x for x in r["versions"]}
    old,new=records[2]["bibliography_evidence"][0],records[3]["bibliography_evidence"][0]
    assert (old["key"],old["year"],old["entry_type"],old["journal"])==("sun2024",2024,"article","arXiv:2409.14011")
    assert (new["key"],new["year"],new["entry_type"],new["fields"]["booktitle"])==("sun2025",2025,"inproceedings","IEEE/CVF ICCV")
    assert new["journal"] is None
    assert {x["field"] for x in r["bibliography_conflicts"]}>={"year","entry_type"}
    assert len(r["bibtex"])==1  # existing work matching; conflict remains unresolved
    canonical=r["bibtex"][0]["citation_key"]
    for version,key in [(2,"sun2024"),(3,"sun2025")]:
        assert records[version]["citation_aliases"][key]==canonical
        ids={e["element_id"] for e in r["hierarchy"] if e["version"]==version}
        assert any(r"\cite{"+canonical+"}" in x["content"] for x in r["elements"] if x["element_id"] in ids)


def test_control_word_delimiter_space_is_not_invented_without_xspace(tmp_path):
    r=parse(tmp_path,r"\newcommand{\name}{Model}",r"\name at rest.")
    assert r"\caption{Modelat rest.}" in figure(r)["content"]


def test_existing_caption_color_and_font_forms_keep_visible_content(tmp_path):
    r=parse(tmp_path,r"\usepackage{xcolor}\newcommand{\name}{Model\xspace}",
            r"{\bf{a}.} \textcolor{blue}{\name under $x=y$ using \cite{k}.}")
    text=figure(r)["content"]
    assert r"{\bf{a}.}" in text
    assert r"\textcolor{blue}{Model under $x=y$ using \cite{k}.}" in text

def test_caption_local_font_override_is_not_treated_as_builtin(tmp_path):
    r=parse(tmp_path,r"\newcommand{\bf}[1]{Changed #1}",r"{\bf{Visible}.}")
    assert r["versions"][0]["status"]=="parse_error"


def test_unscoped_body_literal_definition_before_caption_is_proven(tmp_path):
    r=parse(tmp_path,"",r"\name.",body_prefix=r"\newcommand{\name}{BodyName}")
    assert r"\caption{BodyName.}" in figure(r)["content"]

def test_literal_definition_after_first_use_is_not_applied_retroactively(tmp_path):
    r=parse(tmp_path,"",r"\name.",after=r"\newcommand{\name}{Later}")
    assert r["versions"][0]["status"]=="parse_error"

def test_legacy_semantic_caption_commands_are_preserved_without_generic_stripping(tmp_path):
    caption=r"\protect\colorbox{red}{Text} \strut M\'uller \subref{fig:a}."
    assert r"\caption{"+caption+"}" in figure(parse(tmp_path,"",caption))["content"]

def test_nonliteral_legacy_macro_stays_explicitly_outside_the_claimed_fix(tmp_path):
    r=parse(tmp_path,r"\newcommand{\chemical}{H$_2$}",r"Measured \chemical.")
    assert r"\chemical" in figure(r)["content"]
    assert any("outside literal normalization" in n for n in r["versions"][0]["normalization_notes"])

def test_hidden_caption_citation_is_not_certified_by_opaque_fallback(tmp_path):
    r=parse(tmp_path,r"\newcommand{\hidden}{Method \cite{k}}",r"\hidden.")
    assert r["versions"][0]["status"]=="parse_error"


def test_existing_caption_spacing_highlight_and_glyph_syntax_is_not_discarded(tmp_path):
    caption=r"\@\space Long\-word \textbar \footnotemark \hphantom{Hidden} \ding{51}."
    assert r"\caption{"+caption+"}" in figure(parse(tmp_path,"",caption))["content"]

def test_literal_alias_cannot_borrow_dependency_defined_after_its_use(tmp_path):
    r=parse(tmp_path,r"\newcommand{\name}{\later}",r"\name.",
            after=r"\newcommand{\later}{FutureName}")
    assert r["versions"][0]["status"]=="parse_error"

@pytest.mark.parametrize("font", ["tiny", "large", "Large", "LARGE", "huge", "Huge", "scriptsize"])
def test_existing_caption_font_family_keeps_scientific_text(tmp_path,font):
    content=figure(parse(tmp_path,"","\\"+font+" Measured $x=y$ using \\cite{k}."))
    assert "Measured $x=y$ using \\cite{k}." in content["content"]

def test_caption_color_spacing_and_directional_glyphs_are_preserved(tmp_path):
    caption=r"\color{blue}ASR (\textdownarrow)\hspace{1em} FRR (\textuparrow)."
    text=figure(parse(tmp_path,r"\usepackage{xcolor}",caption))["content"]
    assert r"\color{blue}ASR (\textdownarrow)" in text
    assert r"FRR (\textuparrow)." in text
    assert r"\hspace" not in text  # existing normalize() behavior

def test_quoted_macro_replacement_does_not_lose_visible_quotation_semantics(tmp_path):
    r=parse(tmp_path,r"\usepackage{csquotes}\newcommand{\name}{\enquote{Model}}",r"Measured \name.")
    assert r"\name" in figure(r)["content"]
    assert any("outside literal normalization" in n for n in r["versions"][0]["normalization_notes"])

def test_literal_caption_expansion_reuses_the_existing_expansion_budget(tmp_path):
    names=list("abcdefghijklmnop")
    definitions=r"\newcommand{\p}{X}"
    for left,right in reversed(list(zip(names[:-1],names[1:]))):
        definitions+=chr(92)+"newcommand{"+chr(92)+left+"}{"+chr(92)+right+chr(92)+right+"}"
    r=parse(tmp_path,definitions,r"\a.")
    assert r["versions"][0]["status"]=="parse_error"
    assert "expansion limit" in r["versions"][0]["error"].lower()
