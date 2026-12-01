"""Environment rules need provider/source evidence; never a transparent fallback."""
import pytest
from test_m2_cross_team_recovery import parse, document, contents


def test_legacy_acronym_missing_or_ambiguous_evidence_is_still_error(tmp_path):
    for i, (pre, body) in enumerate([
        (r"\usepackage{acronym}", r"\ac{missing}."),
        (r"\usepackage{unsupported-acronyms}\newcommand{\TM}{Tsetlin Machine}", r"\ac{TM}."),
        (r"\usepackage{acronym,acro}\acrodef{x}{first}\DeclareAcronym{x}{short=X,long=second}", r"\ac{x}."),
        (r"\usepackage{acronym}\acrodef{x}{first}", r"{\renewcommand{\ac}[1]{hidden}}\ac{x}."),
    ]):
        sub=tmp_path/str(i);sub.mkdir()
        r=parse(sub,{"main.tex":document(body,pre)})
        assert r['versions'][0]['status']=='parse_error'


def test_samepage_keeps_sentence_brackets_heading_and_version_parent(tmp_path):
    body=r"Before \begin{samepage}[visible] text.\section{Results}Inside $x=y$.\end{samepage} After."
    r=parse(tmp_path,{'main.tex':document(body)},other={'main.tex':document(body)})
    assert [v['status'] for v in r['versions']]==['success','success']
    assert 'Before [visible] text.' in contents(r)
    heading=next(n for n in r['elements'] if n['kind']=='heading' and n['content']=='Results')
    after=next(n for n in r['elements'] if n['content']=='After.')
    assert {e['version'] for e in r['hierarchy'] if e['element_id']==after['element_id'] and e['parent_id']==heading['element_id']}=={1,2}


@pytest.mark.parametrize('env',['samepage','dmath','IEEEdescription','list','trivlist'])
def test_new_environment_names_never_hide_local_definitions(tmp_path,env):
    pre=r'\usepackage{breqn}\newenvironment{'+env+r'}{\unknownsemantic}{Unknown end.}'
    r=parse(tmp_path,{'main.tex':document(r'\begin{'+env+r'}Visible.\end{'+env+'}',pre)})
    assert r['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('env',['dmath','dmath*'])
def test_breqn_display_preserves_formula_citation_and_order(tmp_path,env):
    body=r'Before.\begin{'+env+r'}a=b+\text{measured}\cite{k}\label{eq:a}\end{'+env+r'}After.\bibliography{refs}'
    r=parse(tmp_path,{'main.tex':document(body,r'\usepackage{breqn}'),'refs.bib':'@article{k,title={Verified work},year={2025}}'})
    assert r['versions'][0]['status']=='success',r['versions']
    seq=[n for n in r['elements'] if n['kind']!='document']
    assert [n['kind'] for n in seq]==['sentence','block_formula','sentence']
    assert seq[1]['content']==r'\begin{equation}a=b+\text{measured}\cite{k}\end{equation}'
    assert r['bibtex'][0]['citation_key']=='k'


def test_breqn_group_preserves_all_equation_children(tmp_path):
    body=r'Before.\begin{dgroup*}\begin{dmath}a=b\end{dmath}\begin{dmath*}c=d\end{dmath*}\end{dgroup*}After.'
    r=parse(tmp_path,{'main.tex':document(body,r'\usepackage{breqn}')})
    assert r['versions'][0]['status']=='success',r['versions']
    group=next(n for n in r['elements'] if n['content']=='dgroup*')
    assert len([e for e in r['hierarchy'] if e['parent_id']==group['element_id']])==2


@pytest.mark.parametrize('pre,body',[
    ('',r'\begin{dmath}a=b\end{dmath}'),
    (r'\usepackage{breqn}',r'\begin{dmath}[unknown=hook]a=b\end{dmath}'),
    (r'\usepackage{breqn}',r'\begin{dmath}\condition{unless}{x}\end{dmath}'),
    ('',r'\begin{IEEEdescription}\item[x]Value.\end{IEEEdescription}'),
    ('',r'\begin{list}{\mystery}{}\item Visible.\end{list}'),
    ('',r'\begin{list}{}{\usecounter{equation}}\item Visible.\end{list}'),
    ('',r'\begin{list}{}{\setlength{\leftmargin}{\input{hidden}}}\item Visible.\end{list}'),
    ('',r'\begin{samepage}Missing closing.'),
])
def test_environment_unknown_provider_arguments_or_malformed_stay_error(tmp_path,pre,body):
    r=parse(tmp_path,{'main.tex':document(body,pre),'hidden.tex':'Scientific hidden content.'})
    assert r['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('env',['IEEEdescription','IEEEitemize','IEEEenumerate'])
def test_ieee_lists_preserve_labels_math_and_citations(tmp_path,env):
    body=r'Before.\begin{'+env+r'}[\IEEEusemathlabelsep\IEEEsetlabelwidth{DFMGAN}]\item[$x$]Value \cite{k}.\item[Name]Second.\end{'+env+r'}After.\bibliography{refs}'
    source=document(body).replace('{article}','{IEEEtran}',1)
    r=parse(tmp_path,{'main.tex':source,'refs.bib':'@article{k,title={Verified work}}'})
    assert r['versions'][0]['status']=='success',r['versions']
    assert '$x$' in contents(r) and r'Value \cite{k}.' in contents(r) and 'Second.' in contents(r)
    assert len([n for n in r['elements'] if n['kind']=='item'])==2


def test_kernel_list_layout_and_nested_trivlist_preserve_content(tmp_path):
    body=r'Before.\begin{list}{}{\setlength{\rightmargin}{\leftmargin}\setlength{\listparindent}{0pt}}\item[Claim.]First.\begin{trivlist}\item[Proof.]Nested $x=y$.\end{trivlist}\item[]Second.\end{list}After.'
    r=parse(tmp_path,{'main.tex':document(body)})
    assert r['versions'][0]['status']=='success',r['versions']
    text=contents(r)
    for word in ['Before.','Claim.','First.','Proof.','Nested $x=y$.','Second.','After.']:assert word in text
    assert len([n for n in r['elements'] if n['kind']=='item'])==3


def test_literal_abstract_redefinition_preserves_label_and_scientific_body(tmp_path):
    pre=r'\renewenvironment{abstract}{\noindent\textbf{Abstract:}}{}'
    body=r'\begin{abstract}Scientific abstract $a=b$ \cite{k}.\end{abstract}\section{Results}After.\bibliography{refs}'
    r=parse(tmp_path,{'main.tex':document(body,pre),'refs.bib':'@article{k,title={Verified work}}'})
    assert r['versions'][0]['status']=='success',r['versions']
    assert 'Abstract:' in contents(r) and r'Scientific abstract $a=b$ \cite{k}.' in contents(r)
    assert 'After.' in contents(r)


@pytest.mark.parametrize('pre',[
    r'\renewenvironment{abstract}{\input{hidden}}{}',
    r'\renewenvironment{abstract}{\noindent\textbf{Abstract:}}{}\renewcommand{\textbf}[1]{hidden}',
    r'\renewenvironment{abstract}{\vspace{\hidden}\textbf{Abstract:}}{}',
])
def test_abstract_replacement_cannot_hide_unknown_effects(tmp_path,pre):
    r=parse(tmp_path,{'main.tex':document(r'\begin{abstract}Visible.\end{abstract}',pre),'hidden.tex':'Hidden scientific content.'})
    assert r['versions'][0]['status']=='parse_error'



def test_literal_abstract_layout_containers_keep_prefix_suffix_and_math(tmp_path):
    pre=r'\renewenvironment{abstract}{\par\vspace{-2em}\begin{center}\begin{minipage}{\textwidth}\textbf{Abstract:}}{\end{minipage}\end{center}\par\vspace{1em}}'
    r=parse(tmp_path,{'main.tex':document(r'\begin{abstract}Measured $x=y$.\end{abstract}After.',pre)})
    assert r['versions'][0]['status']=='success',r['versions']
    assert 'Abstract:' in contents(r) and 'Measured $x=y$.' in contents(r) and 'After.' in contents(r)


@pytest.mark.parametrize('body',[
    r'\begin{sloppy}Before $x=y$.\end{sloppy} After.',
    r'\begin{IEEEkeywords}Control systems, adaptive learning.\end{IEEEkeywords}After.',
])
def test_kernel_sloppy_and_ieee_keywords_keep_visible_text(tmp_path,body):
    source=document(body).replace('{article}','{IEEEtran}',1)
    r=parse(tmp_path,{'main.tex':source})
    assert r['versions'][0]['status']=='success',r['versions']
    assert 'After.' in contents(r)
    if 'IEEEkeywords' in body:assert 'Control systems' in contents(r) and 'adaptive learning.' in contents(r)


@pytest.mark.parametrize('pre',[r'\usepackage{longtable,ltcaption}',r'\usepackage{longtable,caption}'])
def test_verified_longtable_star_retains_caption_cells_math_and_citation(tmp_path,pre):
    body=r'Before.\begin{longtable*}{ll}\caption*{Measured table \cite{k}}\\A & $x=y$\\\end{longtable*}After.\bibliography{refs}'
    r=parse(tmp_path,{'main.tex':document(body,pre),'refs.bib':'@article{k,title={Verified work}}'})
    assert r['versions'][0]['status']=='success',r['versions']
    leaf=next(n for n in r['elements'] if n['kind']=='figure')
    assert r'\caption*{Measured table \cite{k}}' in leaf['content'] and 'A & $x=y$' in leaf['content']


@pytest.mark.parametrize('pre,body',[
    ('',r'\begin{longtable*}{ll}A & B\\\end{longtable*}'),
    (r'\usepackage{longtable,caption}',r'\begin{longtable*}{ll}\caption{Invalid numbered caption}\\A & B\\\end{longtable*}'),
    (r'\newenvironment{sloppy}{\unknown}{End.}',r'\begin{sloppy}Visible.\end{sloppy}'),
    (r'\newcommand{\IEEEkeywords}{Hidden.}',r'\begin{IEEEkeywords}Visible.\end{IEEEkeywords}'),
    (r'\renewenvironment{abstract}{\begin{minipage}{\unknown}Abstract:}{\end{minipage}}',r'\begin{abstract}Visible.\end{abstract}'),
])
def test_extra_environment_semantics_require_evidence(tmp_path,pre,body):
    r=parse(tmp_path,{'main.tex':document(body,pre)})
    assert r['versions'][0]['status']=='parse_error'



def test_list_setup_font_and_paragraph_declarations_are_layout_only(tmp_path):
    body=r'\begin{list}{}{\raggedright\normalfont\ttfamily\setlength{\parsep}{0pt}}\item[]Visible $x=y$ \cite{k}.\end{list}\bibliography{refs}'
    r=parse(tmp_path,{'main.tex':document(body),'refs.bib':'@article{k,title={Verified work}}'})
    assert r['versions'][0]['status']=='success',r['versions']
    assert r'Visible $x=y$ \cite{k}.' in contents(r)
    assert len([n for n in r['elements'] if n['kind']=='item'])==1


def test_ieee_width_math_is_only_measured_not_added_or_executed(tmp_path):
    body=r'\begin{IEEEdescription}[\IEEEsetlabelwidth{$\underline{\mathbf{p}}_g, \overline{\mathbf{p}}_g$}]\item[$p_g$]Power.\end{IEEEdescription}'
    source=document(body).replace('{article}','{IEEEtran}',1)
    r=parse(tmp_path,{'main.tex':source})
    assert r['versions'][0]['status']=='success',r['versions']
    assert '$p_g$' in contents(r) and 'Power.' in contents(r)
    assert r'\underline' not in contents(r)


@pytest.mark.parametrize('pre,setup',[
    (r'\renewcommand{\raggedright}{Hidden.}',r'\raggedright'),
    (r'\newcommand{\mathbf}[1]{\input{hidden}}',r'\setlength{\labelwidth}{\mathbf{x}}'),
])
def test_list_layout_cannot_hide_local_side_effects(tmp_path,pre,setup):
    r=parse(tmp_path,{'main.tex':document(r'\begin{list}{}{'+setup+r'}\item Visible.\end{list}',pre),'hidden.tex':'Hidden.'})
    assert r['versions'][0]['status']=='parse_error'

def test_empty_prefix_groups_are_not_scientific_prose_or_missing_items(tmp_path):
    body=r'Before.\begin{itemize}{}{}\item One $x=y$.\item Two.\end{itemize}After.'
    r=parse(tmp_path,{'main.tex':document(body)})
    assert r['versions'][0]['status']=='success',r['versions']
    assert len([n for n in r['elements'] if n['kind']=='item'])==2
    assert 'One $x=y$.' in contents(r) and 'Two.' in contents(r)


def test_nonempty_group_before_first_item_is_not_silently_removed(tmp_path):
    r=parse(tmp_path,{'main.tex':document(r'\begin{itemize}{Scientific preface.}\item Main.\end{itemize}')})
    assert r['versions'][0]['status']=='parse_error'


def test_ieee_keywords_do_not_inherit_undeclared_elsevier_separator(tmp_path):
    body=r'\begin{IEEEkeywords}One\sep Two.\end{IEEEkeywords}'
    r=parse(tmp_path,{'main.tex':document(body).replace('{article}','{IEEEtran}',1)})
    assert r['versions'][0]['status']=='parse_error'


def test_ieee_keywords_respect_a_literal_local_separator_definition(tmp_path):
    body=r'\begin{IEEEkeywords}One\sep Two.\end{IEEEkeywords}'
    r=parse(tmp_path,{'main.tex':document(body,r'\newcommand{\sep}{;}').replace('{article}','{IEEEtran}',1)})
    assert r['versions'][0]['status']=='success',r['versions']
    assert 'One; Two.' in contents(r)


@pytest.mark.parametrize('env',['dmath','IEEEdescription'])
def test_source_defined_environment_wins_over_a_builtin_spelling(tmp_path,env):
    # Without a provider this is a valid custom environment, not display math/list.
    pre=r'\newenvironment{'+env+r'}{Visible prefix.}{Visible suffix.}'
    r=parse(tmp_path,{'main.tex':document(r'\begin{'+env+r'}Scientific $x=y$.\end{'+env+'}',pre)})
    assert r['versions'][0]['status']=='success',r['versions']
    assert 'Visible prefix.' in contents(r) and 'Visible suffix.' in contents(r)
    assert 'Scientific $x=y$.' in contents(r)
    assert not any(n['kind'] in {'block_formula','item'}for n in r['elements'])
