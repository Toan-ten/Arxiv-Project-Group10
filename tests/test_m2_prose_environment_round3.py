"""Round 3 bounded prose/provider rules; preserve visible content and precedence."""
import pytest
from test_m2_cross_team_recovery import parse, document, contents


@pytest.mark.parametrize('provider',['amsmath','amstext','mathtools'])
def test_amstext_prose_unwrap_keeps_nested_text_math_citation_and_order(tmp_path,provider):
    body=r'Before \text{measured \textbf{signal} $E=mc^2$ \cite{k}}, after.\section{Results}Still here.\bibliography{refs}'
    result=parse(tmp_path,{'main.tex':document(body,r'\usepackage{'+provider+'}'),
        'refs.bib':'@article{k,title={Evidence},year={2025}}'})
    assert result['versions'][0]['status']=='success',result['versions']
    text=contents(result)
    assert r'Before measured signal $E=mc^2$ \cite{k}, after.' in text
    assert text.index('after.') < text.index('Results') < text.index('Still here.')
    assert result['bibtex'][0]['citation_key']=='k'


@pytest.mark.parametrize('preamble,body,expected',[
    ('',r'\text{Hidden.}',None),
    (r'\usepackage{amsmath}',r'\text{\unknownsemantic{Hidden.}}',None),
    (r'\usepackage{amsmath}',r'\text*[x]{Hidden.}',None),
    (r'\usepackage{amsmath}\newcommand{\text}[1]{Local #1}',r'\text{Visible.}','Local Visible.'),
])
def test_amstext_requires_provider_and_respects_local_override(tmp_path,preamble,body,expected):
    r=parse(tmp_path,{'main.tex':document(body,preamble)})
    if expected is None:assert r['versions'][0]['status']=='parse_error'
    else:assert r['versions'][0]['status']=='success' and expected in contents(r)


@pytest.mark.parametrize('cls',['siamart220329','siamart171218','jmlr'])
def test_documented_class_keywords_and_math_children(tmp_path,cls):
    raw=(r'\documentclass{'+cls+r'}'+(r'\usepackage{amsmath}' if cls != 'jmlr' else '')+r'\begin{document}\begin{keywords}Measured $x$; inference.\end{keywords}'
         r'\section{Results}\begin{subequations}\begin{equation}a=b\label{eq:one}\end{equation}'
         r'\begin{equation}c=d\end{equation}\end{subequations}After \eqref{eq:one}.\end{document}')
    r=parse(tmp_path,{'main.tex':raw})
    assert r['versions'][0]['status']=='success',r['versions']
    nodes=r['elements'];sub=next(n for n in nodes if n['content']=='subequations')
    eqs=[n for n in nodes if n['kind']=='block_formula']
    assert len(eqs)==2 and all(any(e['parent_id']==sub['element_id'] and e['element_id']==n['element_id'] for e in r['hierarchy']) for n in eqs)
    assert 'Measured $x$; inference.' in contents(r)


@pytest.mark.parametrize('cls',['siamart209999','unknownclass'])
def test_date_shaped_or_unknown_class_not_a_provider(tmp_path,cls):
    r=parse(tmp_path,{'main.tex':r'\documentclass{'+cls+r'}\begin{document}\begin{keywords}Visible.\end{keywords}\end{document}'})
    assert r['versions'][0]['status']=='parse_error'


def test_substitute_class_does_not_hide_environment_redefinition(tmp_path):
    pre=r'\newenvironment{keywords}{Prefix.}{Suffix.}'
    raw=r'\documentclass{siamart220329}'+pre+r'\begin{document}\begin{keywords}Body.\end{keywords}\end{document}'
    r=parse(tmp_path,{'main.tex':raw})
    assert r['versions'][0]['status']=='success'
    assert 'Prefix. Body. Suffix.' in contents(r)


@pytest.mark.parametrize('cls',['opticajnl','optica-article','osa-article'])
def test_optica_backmatter_keeps_sections_lists_math_and_bibliography(tmp_path,cls):
    raw=(r'\documentclass{'+cls+r'}\begin{document}\section{Results}Science.'
         r'\begin{backmatter}\bmsection{Funding}Grant.\bmsection{Disclosures}None.'
         r'\begin{itemize}\item Measured $x=y$ \cite{k}.\end{itemize}\end{backmatter}'
         r'After.\bibliography{refs}\end{document}')
    r=parse(tmp_path,{'main.tex':raw,'refs.bib':'@article{k,title={Evidence},year={2025}}'})
    assert r['versions'][0]['status']=='success',r['versions']
    text=contents(r);assert all(t in text for t in ['Funding.','Grant.','Disclosures.','None.',r'$x=y$ \cite{k}','After.'])
    root=next(n for n in r['elements'] if n['kind']=='document')
    back=next(n for n in r['elements'] if n['content']=='backmatter')
    assert any(e['element_id']==back['element_id'] and e['parent_id']==root['element_id'] for e in r['hierarchy'])
    assert r['bibtex'][0]['citation_key']=='k'
    assert not any(n['content']=='References' for n in r['elements'])


@pytest.mark.parametrize('cls,pre,body',[
    ('article','',r'\begin{backmatter}Science.\end{backmatter}'),
    ('optica-article','',r'\bmsection{No active scope}Science.'),
    ('optica-article','',r'\begin{backmatter}[unknown]Science.\end{backmatter}'),
    ('optica-article',r'\newcommand{\bmsection}[1]{\unknownsemantic{#1}}',r'\begin{backmatter}\bmsection{Science}\end{backmatter}'),
    ('optica-article','',r'\begin{backmatter}Science.\end{backmatter}\bmsection{Out of scope}'),
])
def test_optica_backmatter_requires_provider_scope_and_no_unknown_overrides(tmp_path,cls,pre,body):
    raw=r'\documentclass{'+cls+'}'+pre+r'\begin{document}'+body+r'\end{document}'
    r=parse(tmp_path,{'main.tex':raw});assert r['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('command',['counterwithin','counterwithout'])
@pytest.mark.parametrize('star',['','*'])
def test_counter_relation_preserves_explicit_source_reference_and_equations(tmp_path,star,command):
    body=r'Before.'+chr(92)+command+star+r'{equation}{section}\section{Measured}\begin{equation}x=y\label{eq:x}\end{equation}After \eqref{eq:x}.'
    r=parse(tmp_path,{'main.tex':document(body,r'\usepackage{chngcntr}')})
    assert r['versions'][0]['status']=='success',r['versions']
    assert r'After \eqref{eq:x}.' in contents(r)
    assert sum(n['kind']=='block_formula' for n in r['elements'])==1
    notes=r['versions'][0]['layout_metadata']
    assert any(n.get('command')==command and n['starred']==bool(star) for n in notes)


@pytest.mark.parametrize('args',[r'{unknown}{section}',r'{equation}{\dynamic}',r'[dynamic]{equation}{section}',r'{equation}{chapter}'])
def test_counter_relation_never_guesses_dynamic_or_unavailable_counter(tmp_path,args):
    r=parse(tmp_path,{'main.tex':document(r'\counterwithin'+args+r' Visible.',r'\usepackage{chngcntr}')})
    assert r['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('wrapper',['quotation','quote','center','flushleft','flushright'])
def test_literal_abstract_kernel_environment_alias_keeps_body_and_order(tmp_path,wrapper):
    pre='\\renewenvironment{abstract}{\\'+wrapper+'}{\\end'+wrapper+'}'
    r=parse(tmp_path,{'main.tex':document(r'\begin{abstract}Measured $x=y$ \cite{k}.\end{abstract}\section{Results}After.\bibliography{refs}',pre),'refs.bib':'@article{k,title={Evidence},year={2025}}'})
    assert r['versions'][0]['status']=='success',r['versions']
    assert 'Measured $x=y$ \\cite{k}.' in contents(r) and 'After.' in contents(r)
    assert r['bibtex'][0]['citation_key']=='k'

@pytest.mark.parametrize('pre',[
    r'\renewenvironment{abstract}{\quotation}{\endquote}',
    r'\newcommand{\quotation}{\unknownsemantic}\renewenvironment{abstract}{\quotation}{\endquotation}',
    r'\renewenvironment{abstract}{\ifunknown\quotation}{\endquotation\fi}',
])
def test_abstract_alias_does_not_hide_override_unbalanced_or_dynamic_wrapper(tmp_path,pre):
    r=parse(tmp_path,{'main.tex':document(r'\begin{abstract}Science.\end{abstract}',pre)})
    assert r['versions'][0]['status']=='parse_error'

@pytest.mark.parametrize('provider',[r'\usepackage{amsthm}',r''])
def test_proof_environment_body_redefinition_remains_scope_guard(tmp_path,provider):
    r=parse(tmp_path,{'main.tex':document(r'\begin{proof}Earlier.\end{proof}\renewenvironment{proof}{Later prefix.}{Later suffix.}\begin{proof}Later.\end{proof}',provider)})
    assert r['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('command',['counterwithin','counterwithout'])
def test_counter_relation_requires_known_provider_and_preserves_local_replacement(tmp_path,command):
    body=chr(92)+command+r'{equation}{section}Science.'
    unknown=parse(tmp_path,{'main.tex':document(body)})
    assert unknown['versions'][0]['status']=='parse_error'


def test_counter_relation_local_macro_is_visible_not_ignored(tmp_path):
    r=parse(tmp_path,{'main.tex':document(r'\counterwithin{equation}{section}',r'\usepackage{chngcntr}\newcommand{\counterwithin}[2]{Local relation #1 to #2.}')})
    assert r['versions'][0]['status']=='success' and 'Local relation equation to section.' in contents(r)


@pytest.mark.parametrize('command,word',[('TO','to'),('AND','and'),('OR','or'),('XOR','xor'),('NOT','not'),('TRUE','true'),('FALSE','false')])
def test_algorithmic_connectives_keep_algorithm_structure_math_citation_and_punctuation(tmp_path,command,word):
    body=r'\begin{algorithmic}\FOR{$i=1$ '+chr(92)+command+r' $n$}\STATE Measured $x=y$ \cite{k}, then continue.\ENDFOR\end{algorithmic}After.\bibliography{refs}'
    r=parse(tmp_path,{'main.tex':document(body,r'\usepackage{algorithmic}'),'refs.bib':'@article{k,title={Evidence},year={2025}}'})
    assert r['versions'][0]['status']=='success',r['versions']
    text=contents(r);assert '$i=1$ '+word+' $n$' in text and r'Measured $x=y$ \cite{k}, then continue.' in text and 'After.' in text
    loop=next(n for n in r['elements']if n['content']=='for')
    condition=next(n for n in r['elements']if '$i=1$ '+word+' $n$'in n['content'])
    assert any(e['element_id']==condition['element_id']and e['parent_id']==loop['element_id']for e in r['hierarchy'])

@pytest.mark.parametrize('pre,body',[
    (r'\usepackage{algorithmic}',r'Outside \TO range.'),
    (r'\usepackage{algpseudocode}',r'\begin{algorithmic}\For{$i$ \TO $n$}\State Science.\EndFor\end{algorithmic}'),
    (r'\usepackage{algorithmic,algpseudocode}',r'\begin{algorithmic}\FOR{$i$ \TO $n$}\STATE Science.\ENDFOR\end{algorithmic}'),
])
def test_algorithmic_connective_requires_unambiguous_active_provider(tmp_path,pre,body):
    r=parse(tmp_path,{'main.tex':document(body,pre)})
    assert r['versions'][0]['status']=='parse_error'

@pytest.mark.parametrize('pre,expected',[
    (r'\newcommand{\TO}{locally bounded by }','locally bounded by'),
    (r'\renewcommand{\algorithmicto}{\textbf{until, inclusive}}','until, inclusive'),
])
def test_algorithmic_connective_respects_source_keyword_and_command_override(tmp_path,pre,expected):
    body=r'\begin{algorithmic}\FOR{$i$ \TO $n$}\STATE Science.\ENDFOR\end{algorithmic}'
    r=parse(tmp_path,{'main.tex':document(body,r'\usepackage{algorithmic}'+pre)})
    assert r['versions'][0]['status']=='success',r['versions']
    assert expected in contents(r)


def test_algorithmic_connective_does_not_hide_unknown_local_keyword(tmp_path):
    body=r'\begin{algorithmic}\FOR{$i$ \TO $n$}\STATE Science.\ENDFOR\end{algorithmic}'
    r=parse(tmp_path,{'main.tex':document(body,r'\usepackage{algorithmic}\renewcommand{\algorithmicto}{\unknownsemantic{towards}}')})
    assert r['versions'][0]['status']=='parse_error'
