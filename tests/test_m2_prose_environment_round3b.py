"""Round 3B: bounded IMS metadata and algorithmic layout; no generic skipping."""
import pytest
from test_m2_cross_team_recovery import parse, document, contents


def ims(body, pre=''):
    return r'\documentclass{imsart}'+pre+r'\begin{document}'+body+r'\end{document}'


def test_ims_aug_preserves_people_addresses_email_links_math_citations_and_order(tmp_path):
    body=(r'\begin{frontmatter}\begin{aug}'
          r'\author[A]{\fnms{Ada}~\snm{Lovelace}\ead[label=e1]{ada@example.org}\orcid{0000-0001-2345-6789}},\and'
          r'\author[A]{\fnms{Emmy}~\snm{Noether}\ead[label=e2]{emmy@example.org}}'
          r'\address[A]{Institute $X$ \cite{k}\printead[presep={,\ }]{e1,e2}}'
          r'\end{aug}\begin{abstract}Measured $x=y$.\end{abstract}\end{frontmatter}'
          r'\section{Results}After \cite{k}.\bibliography{refs}')
    r=parse(tmp_path,{'main.tex':ims(body),'refs.bib':'@article{k,title={Evidence},year={2025}}'})
    assert r['versions'][0]['status']=='success',r['versions']
    text=contents(r)
    assert all(x in text for x in ['Ada Lovelace','Emmy Noether',r'Institute $X$ \cite{k}','ada@example.org','emmy@example.org','Measured $x=y$.','After \\cite{k}.'])
    assert text.index('Ada') < text.index('Emmy') < text.index('Institute') < text.index('Measured') < text.index('Results')
    note=next(x for x in r['versions'][0]['layout_metadata'] if x.get('environment')=='aug')
    assert [a['affiliations'] for a in note['authors']]==[['A'],['A']]
    assert note['contacts']['e1']['author']==0 and note['contacts']['e2']['author']==1
    assert note['addresses'][0]['contact_refs']==['e1','e2']
    assert note['authors'][0]['orcid']=='0000-0001-2345-6789'
    assert note['raw'].startswith(r'\author[A]')
    assert r['bibtex'][0]['citation_key']=='k'


@pytest.mark.parametrize('body,pre',[
    (r'\author[A]{Ada}\address[B]{Unrelated}', ''),
    (r'\author{Ada}\address{Institute\printead{missing}}', ''),
    (r'\author{Ada\ead[label=e]{one}}\author{Bob\ead[label=e]{two}}', ''),
    (r'\author{Ada\orcid{0000-0001-2345-6789}\orcid{0000-0001-2345-6789}}', ''),
    (r'\author{Ada\thanksref{missing}}\address{Institute}', ''),
    (r'\author[\dynamic]{Ada}', ''),
    (r'\author{Ada}\unknownsemantic{Hidden}', ''),
    (r'\author{\fnms{Ada}}', r'\newcommand{\fnms}[1]{Hidden #1}'),
    (r'\author{Ada}', r'\renewenvironment{aug}{\unknownsemantic}{}'),
])
def test_aug_never_invents_links_or_discards_unknown_state(tmp_path,body,pre):
    r=parse(tmp_path,{'main.tex':ims(r'\begin{aug}'+body+r'\end{aug}',pre)})
    assert r['versions'][0]['status']=='parse_error',r['versions']


def test_aug_requires_ims_provider(tmp_path):
    r=parse(tmp_path,{'main.tex':document(r'\begin{aug}\author{Ada}\end{aug}')})
    assert r['versions'][0]['status']=='parse_error'


def test_aug_standalone_contact_is_not_assigned_to_last_author_and_version_state_isolated(tmp_path):
    first={'main.tex':ims(r'\begin{aug}\author{Ada, Bob}\ead[label=e1]{ada@example.org}\address{Institute\printead{e1}}\end{aug}Science.')}
    second={'main.tex':ims(r'\begin{aug}\author{Cara}\address{Other\printead{e1}}\end{aug}Science.')}
    r=parse(tmp_path,first,other=second)
    assert r['versions'][0]['status']=='success'
    assert r['versions'][1]['status']=='parse_error'
    note=next(x for x in r['versions'][0]['layout_metadata'] if x.get('environment')=='aug')
    assert note['contacts']['e1']['author'] is None


@pytest.mark.parametrize('tail',[r'\vspace{1mm}',r'\vspace*{-2pt}\smallskip',r'\hspace{2em}'])
def test_algorithmic_closing_layout_is_outside_loop_without_losing_next_statement(tmp_path,tail):
    body=(r'\begin{algorithmic}\FOR{$i=1$ \TO $N$}\STATE Measure $x_i$ \cite{k}.'
          r'\ENDFOR'+tail+r'\STATE Outside.\RETURN $x$.\end{algorithmic}After.\bibliography{refs}')
    r=parse(tmp_path,{'main.tex':document(body,r'\usepackage{algorithmic}'),'refs.bib':'@article{k,title={Evidence},year={2025}}'})
    assert r['versions'][0]['status']=='success',r['versions']
    text=contents(r);assert r'Measure $x_i$ \cite{k}.' in text and 'Outside.' in text and 'After.' in text
    loop=next(n for n in r['elements'] if n['content']=='for')
    outside=next(n for n in r['elements'] if n['content']=='Outside.')
    assert not any(e['element_id']==outside['element_id'] and e['parent_id']==loop['element_id'] for e in r['hierarchy'])


@pytest.mark.parametrize('tail',[r'\vspace{\dynamic}',r'\unknown{Hidden.}',r'Hidden science.',r'\textbf{Hidden.}'])
def test_algorithmic_closing_does_not_swallow_content_or_dynamic_layout(tmp_path,tail):
    r=parse(tmp_path,{'main.tex':document(r'\begin{algorithmic}\FOR{$i$}\STATE Inside.\ENDFOR'+tail+r'\STATE Outside.\end{algorithmic}',r'\usepackage{algorithmic}')})
    assert r['versions'][0]['status']=='parse_error'



def test_ims_keyword_class_optional_prefix_and_punctuation_are_source_preserved(tmp_path):
    body=(r'\begin{frontmatter}\begin{aug}\author[A]{\inits{A.}~\snm{Scientist}}\orcid{0000-0001-2345-6789}\address[A]{Institute}\end{aug}'
          r'\begin{keyword}[class=MSC]\kwd[Primary ]{62G10}\kwd{90C31}\kwd[; secondary ]{60F05}\end{keyword}'
          r'\begin{keyword}\kwd{Inference}\kwd{Signals $x$}\end{keyword}\end{frontmatter}After.')
    r=parse(tmp_path,{'main.tex':ims(body)})
    assert r['versions'][0]['status']=='success',r['versions']
    text=contents(r)
    assert 'A. Scientist' in text
    assert 'Primary 62G10, 90C31; secondary 60F05' in text
    assert 'Inference, Signals $x$' in text and 'After.' in text
    assert any(n.get('classification')=='MSC' for n in r['versions'][0]['layout_metadata'])


@pytest.mark.parametrize('options,body',[
    ('class=\\dynamic',r'\kwd{Science}'),
    ('class=MSC,unknown=hidden',r'\kwd{Science}'),
    ('class=unverified',r'\kwd{Science}'),
    ('class=MSC',r'\kwd[\unknownsemantic]{Science}'),
])
def test_ims_keyword_requires_literal_supported_options_and_valid_prefix(tmp_path,options,body):
    r=parse(tmp_path,{'main.tex':ims(r'\begin{frontmatter}\begin{keyword}['+options+']'+body+r'\end{keyword}\end{frontmatter}')})
    assert r['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('cls',['siamart171218','siamart220329'])
def test_siam_implicit_amsmath_keeps_subequation_children_labels_and_order(tmp_path,cls):
    raw=(r'\documentclass{'+cls+r'}\begin{document}Before.\begin{subequations}\label{eq:group}'
         r'\begin{equation}x=y\label{eq:one}\end{equation}\begin{equation}u=v\end{equation}'
         r'\end{subequations}After \eqref{eq:one}.\end{document}')
    r=parse(tmp_path,{'main.tex':raw})
    assert r['versions'][0]['status']=='success',r['versions']
    group=next(n for n in r['elements'] if n['content']=='subequations')
    eqs=[n for n in r['elements'] if n['kind']=='block_formula']
    assert len(eqs)==2 and all(any(e['element_id']==n['element_id'] and e['parent_id']==group['element_id'] for e in r['hierarchy']) for n in eqs)
    assert 'Before.' in contents(r) and r'After \eqref{eq:one}.' in contents(r)


@pytest.mark.parametrize('cls',['siamart209999','article'])
def test_subequations_not_inferred_from_date_shaped_or_unknown_provider(tmp_path,cls):
    r=parse(tmp_path,{'main.tex':r'\documentclass{'+cls+r'}\begin{document}\begin{subequations}\begin{equation}x=y\end{equation}\end{subequations}\end{document}'})
    assert r['versions'][0]['status']=='parse_error'



def test_ims_funding_keeps_grant_prose_math_citation_and_heading_topology(tmp_path):
    raw=ims(r'\section{Results}Science.\begin{funding}Grant $G$ \cite{k}.\end{funding}\section{Appendix}After.\bibliography{refs}')
    r=parse(tmp_path,{'main.tex':raw,'refs.bib':'@article{k,title={Evidence},year={2025}}'})
    assert r['versions'][0]['status']=='success',r['versions']
    funding=next(n for n in r['elements'] if n['content']=='Funding')
    results=next(n for n in r['elements'] if n['content']=='Results')
    parents={e['element_id']:e['parent_id']for e in r['hierarchy']}
    assert funding['kind']=='heading' and parents[funding['element_id']]==parents[results['element_id']]
    assert r'Grant $G$ \cite{k}.' in contents(r) and 'After.' in contents(r)


@pytest.mark.parametrize('cls,pre',[
    ('article',''),('imsart',r'\newcommand{\fundingname}{Other}'),
    ('imsart',r'\renewenvironment{funding}{\unknownsemantic}{}'),
])
def test_funding_requires_exact_provider_and_no_semantic_override(tmp_path,cls,pre):
    r=parse(tmp_path,{'main.tex':r'\documentclass{'+cls+'}'+pre+r'\begin{document}\begin{funding}Grant.\end{funding}\end{document}'})
    assert r['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('cls',['siamart171218','siamart220329'])
def test_siam_implicit_amstext_keeps_prose_wrapper_and_local_override(tmp_path,cls):
    r=parse(tmp_path,{'main.tex':r'\documentclass{'+cls+r'}\begin{document}\text{Measured $x$}. After.\end{document}'})
    assert r['versions'][0]['status']=='success',r['versions']
    assert 'Measured $x$.' in contents(r)
