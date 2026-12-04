"""Formatting bindings and sentence boundaries preserve scientific content."""
import pytest
from test_m2_bulk_command_recovery import result
from test_m2_cross_team_recovery import contents, parse, document
from src.m2.latex import sentences


def scientific(r):
    assert r['versions'][0]['status']=='success',r['versions']
    return [n['content'] for n in r['elements'] if n['kind']=='sentence']

@pytest.mark.parametrize('name',['textbf','textit','emph','textsf','underline','mbox','bfseries'])
def test_explicit_formatting_definition_keeps_replacement(tmp_path,name):
    args='[1]' if name!='bfseries' else ''
    replacement='Changed #1' if args else 'Changed '
    invocation='\\'+name+('{model}' if args else ' model')
    r=result(tmp_path,'Before '+invocation+r' $x=y$ \cite{k}.\bibliography{refs}',
        pre='\\renewcommand{\\'+name+'}'+args+'{'+replacement+'}')
    assert scientific(r)==[r'Before Changed model $x=y$ \cite{k}.']

@pytest.mark.parametrize('opening,closing',[('{','}'),(r'\begingroup',r'\endgroup')])
def test_scoped_override_restores_binding_and_preserves_source_order(tmp_path,opening,closing):
    body=r'\textbf{A} '+opening+r'\renewcommand{\textbf}[1]{Local #1}\textbf{B} '+opening+r'\renewcommand{\textbf}[1]{Inner #1}\textbf{C}'+closing+r' \textbf{D}'+closing+r' \textbf{E}.'
    r=result(tmp_path,body)
    assert scientific(r)==['A Local B Inner C Local D E.']


def test_body_redefinition_does_not_rewrite_earlier_invocations(tmp_path):
    r=result(tmp_path,r'\textbf{Alpha}. \renewcommand{\textbf}[1]{Changed #1}\textbf{Beta}.')
    assert scientific(r)==['Alpha.','Changed Beta.']


def test_preamble_group_override_does_not_leak(tmp_path):
    r=result(tmp_path,r'\textbf{A}.',pre=r'{\renewcommand{\textbf}[1]{Wrong #1}}')
    assert scientific(r)==['A.']


def test_override_in_heading_math_citation_and_figure_caption(tmp_path):
    r=result(tmp_path,r'\section{\textbf{Results}}\textbf{Value $x=y$ \cite{k}}.'
        r'\begin{figure}\caption{\textbf{Measured $z=1$ \cite{k}}}\end{figure}\bibliography{refs}',
        pre=r'\renewcommand{\textbf}[1]{Changed #1}')
    scientific(r)
    assert any(n['kind']=='heading' and n['content']=='Changed Results' for n in r['elements'])
    assert r'Changed Value $x=y$ \cite{k}.' in contents(r)
    assert 'Changed Measured' in contents(r) and r'\cite{k}' in contents(r)
    assert len(r['bibtex'])==1


def test_scoped_override_through_helper_and_environment(tmp_path):
    r=result(tmp_path,r'Before.\begin{quote}\renewcommand{\textbf}[1]{Local #1}\wrap{X}.\end{quote}\wrap{Y}.',
        pre=r'\newcommand{\wrap}[1]{\textbf{#1}}')
    assert scientific(r)==['Before.','Local X.','Y.']

@pytest.mark.parametrize('definition',[r'\renewcommand{\textbf}[1]{\unknown{#1}}',r'\renewcommand{\textbf}[1]{\textbf{#1}}',r'\edef\textbf#1{#1}',r'\let\textbf\unknown'])
def test_dynamic_or_unknown_formatting_semantics_remain_error(tmp_path,definition):
    r=result(tmp_path,r'\textbf{Value}.',pre=definition)
    assert r['versions'][0]['status']!='success'

@pytest.mark.parametrize('text,expected',[
 ('Does this hold? Yes, it holds! Further analysis follows.',['Does this hold?','Yes, it holds!','Further analysis follows.']),
 (r'Use $p!?q$. Then {why? indeed!} remains. Fine!',['Use $p!?q$.','Then {why? indeed!} remains.','Fine!']),
 (r'Literal \verb|what? why!| stays. End!',[r'Literal \verb|what? why!| stays.','End!']),
 (r'With \cite[Why? Fig. 2!]{k} evidence! Next?', [r'With \cite[Why? Fig. 2!]{k} evidence!','Next?']),
 ('Really?! Yes!! Done.', ['Really?!','Yes!!','Done.']),
 ('See Fig. 1 and e.g. 3.14. Next!', ['See Fig. 1 and e.g. 3.14.','Next!']),
 (r'Visit \url{https://x.test/a?what!} now! Next?', [r'Visit \url{https://x.test/a?what!} now!','Next?']),
 ('He asked "Why?" Then answered "Yes!" Finally.', ['He asked "Why?"','Then answered "Yes!"','Finally.']),
])
def test_sentence_terminators_protect_literals_math_groups_and_notes(text,expected):
    assert list(sentences(text))==expected


def test_sentence_ids_and_hierarchy_dedup_across_versions(tmp_path):
    files={'main.tex':document(r'\section{Results}Question? Answer! Done.')}
    r=parse(tmp_path,files,other=files)
    assert all(v['status']=='success' for v in r['versions'])
    nodes=[n for n in r['elements'] if n['kind']=='sentence']
    assert [n['content'] for n in nodes]==['Question?','Answer!','Done.']
    ids={n['element_id'] for n in nodes}
    for version in (1,2):
        assert {e['element_id'] for e in r['hierarchy'] if e['version']==version and e['element_id'] in ids}==ids



def test_later_redefinition_cannot_change_buffered_math_or_footnote(tmp_path):
    r=result(tmp_path,r'Before $\textbf{x}$ \footnote{\textbf{note}} '
        r'\renewcommand{\textbf}[1]{Changed #1}after $\textbf{y}$.')
    c=scientific(r)
    assert len(c)==1
    assert '$x$' in c[0] and r'\footnote{note}' in c[0]
    assert '$Changed y$' in c[0] and 'Changed x' not in c[0] and 'Changed note' not in c[0]


def test_def_optional_and_providecommand_formatting_bindings(tmp_path):
    r=result(tmp_path,r'\textbf{One}.\textit{Two}. \providecommand{\emph}[1]{Wrong #1}\emph{Three}.',
        pre=r'\def\textbf#1{Correct #1}\renewcommand{\textit}[2][Default]{#1 #2}')
    assert scientific(r)==['Correct One.Default Two.','Three.']



def test_scoped_caption_override_keeps_caption_and_restores_outer_binding(tmp_path):
    r=result(tmp_path,r'Before.\begin{figure}{\renewcommand{\textbf}[1]{Local #1}'
        r'\caption{\textbf{Measured $x=y$ \cite{k}}}}\end{figure}'
        r'After \textbf{unchanged}.\bibliography{refs}')
    scientific(r)
    assert 'Local Measured' in contents(r) and r'$x=y$' in contents(r)
    assert 'After unchanged.' in scientific(r)


def test_body_override_generated_citation_has_own_version_evidence(tmp_path):
    r=result(tmp_path,r'\renewcommand{\textbf}[1]{#1 \cite{k}}Result \textbf{shown}.\bibliography{refs}')
    assert scientific(r)==[r'Result shown \cite{k}.']
    assert {b['citation_key'] for b in r['bibtex']}=={'k'}


def test_sentence_guard_rejects_unmatched_closing_brace():
    with pytest.raises(ValueError):
        list(sentences('Question?} Next.'))


@pytest.mark.parametrize('opening,closing',[(r'\begin{samepage}',r'\end{samepage}'),(r'\textit{','}')])
def test_transparent_formatting_scope_cannot_leak_override(tmp_path,opening,closing):
    r=result(tmp_path,'Before '+opening+r'\renewcommand{\textbf}[1]{Local #1}\textbf{inside}'+closing+r' \textbf{outside}.')
    assert scientific(r)==['Before Local inside outside.']


@pytest.mark.parametrize('name',['bf','textbf','emph'])
def test_newcommand_cannot_silently_replace_existing_kernel_formatting(tmp_path,name):
    r=result(tmp_path,'\\'+name+'{Visible}.',pre='\\newcommand{\\'+name+'}[1]{Changed #1}')
    assert r['versions'][0]['status']=='parse_error'
    assert 'newcommand cannot redefine' in r['versions'][0]['error']


@pytest.mark.parametrize('name',['normalsize','small'])
def test_existing_literal_font_size_definition_keeps_its_layout_handler(tmp_path,name):
    declaration='\\def\\'+name+'{\\@setfontsize\\'+name+'{11pt}{15pt}}'
    r=result(tmp_path,'Before \\'+name+r' measured $x=y$ \cite{k}.\bibliography{refs}',pre=r"\makeatletter"+declaration+r"\makeatother")
    assert scientific(r)==[r'Before measured $x=y$ \cite{k}.']
    assert any(x.get('literal_font_override') for x in r['versions'][0]['layout_metadata'])


def test_literal_font_size_definition_in_caption_preserves_scientific_content(tmp_path):
    r=result(tmp_path,r'\begin{figure}\caption{\normalsize Measured $x=y$ \cite{k}}\end{figure}\bibliography{refs}',
             pre=r'\makeatletter\def\normalsize{\@setfontsize\normalsize{11pt}{15pt}}\makeatother')
    scientific(r)
    assert 'Measured' in contents(r) and r'$x=y$' in contents(r) and r'\cite{k}' in contents(r)
    assert '@setfontsize' not in contents(r)


def test_font_size_definition_with_generated_text_still_uses_replacement(tmp_path):
    r=result(tmp_path,r'\normalsize shown.',pre=r'\renewcommand{\normalsize}{Visible }')
    assert scientific(r)==['Visible shown.']


def test_font_size_effect_with_unverified_additional_tokens_remains_error(tmp_path):
    r=result(tmp_path,r'\normalsize shown.',pre=r'\def\normalsize{\@setfontsize\normalsize{11pt}{15pt}Hidden}')
    assert r['versions'][0]['status']=='parse_error'



def test_valid_font_redefinition_does_not_bypass_environment_guard(tmp_path):
    r=result(tmp_path,r'\begin{large}Scientific body.\end{large}',
             pre=r'\renewcommand{\large}{Additional scientific text}')
    assert r['versions'][0]['status']=='parse_error'
    assert r['versions'][0]['error']=='Unsupported environment: large'
