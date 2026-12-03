"""Provider-aware graphical environments retain all scientific content."""
import pytest
from src.m2.parser import parse_versions
from src.m2.runner import validate_tables
BIB='@article{k,title={Evidence},author={Doe, Jane},year={2025}}'

def parse(tmp_path,env,body,*,cls='article',pre='',options=''):
 (tmp_path/'main.tex').write_text(r'\documentclass{'+cls+'}'+pre+r'\begin{document}\section{Results}Before.\begin{'+env+'}'+options+body+r'\end{'+env+r'}After.\section{Next}Next text.\bibliography{refs}\end{document}',encoding='utf8')
 (tmp_path/'refs.bib').write_text(BIB,encoding='utf8');p=parse_versions('2508.00001',[(1,tmp_path)]);validate_tables(p);return p

def figure(p):
 assert p['versions'][0]['status']=='success',p['versions']
 return next(n for n in p['elements'] if n['kind']=='figure')

@pytest.mark.parametrize('env',['sidewaysfigure','sidewaysfigure*','sidewaystable','sidewaystable*'])
def test_rotating_floats_keep_caption_math_citation_and_table_cells(tmp_path,env):
 raw=r'\begin{tabular}{lc}Method & Score\\ A & $x=y$\end{tabular}\caption{Measured \pname\cite{k}.}\includegraphics{missing-image.pdf}'
 p=parse(tmp_path,env,raw,pre=r'\usepackage{rotating}\newcommand{\pname}{Model}',options='[p]');f=figure(p)
 if env.startswith('sidewaysfigure'): assert r'\begin{'+env+r'}[p]' in f['content']
 assert r'\begin{tabular}{lc}Method & Score\\ A & $x=y$\end{tabular}' in f['content']
 assert r'\caption{Measured Model\cite{k}.}' in f['content'] and 'missing-image.pdf' in f['content']
 nodes={n['element_id']:n for n in p['elements']};edge=next(e for e in p['hierarchy'] if e['element_id']==f['element_id']);assert edge['version']==1 and nodes[edge['parent_id']]['content']=='Results'
 assert any(n['content']=='After.' for n in p['elements']) and p['bibtex'][0]['citation_key']=='k'

def test_achemso_toc_graphic_preserves_visible_text_image_caption_and_citation(tmp_path):
 raw=r'\begin{center}Graphical summary $x=y$ \cite{k}.\includegraphics{toc-image}\end{center}'
 p=parse(tmp_path,'tocentry',raw,cls='achemso');f=figure(p)
 assert r'\begin{tocentry}' in f['content'] and 'Graphical summary $x=y$' in f['content'] and r'\cite{k}' in f['content'] and r'\includegraphics{toc-image}' in f['content']
 assert p['bibtex'][0]['citation_key']=='k'

@pytest.mark.parametrize('env,cls,pre,options',[
 ('tocentry','article','',''),('sidewaysfigure','article','',''),
 ('tocentry','achemso','','[mystery]'),('sidewaysfigure','article',r'\usepackage{rotating}','[\\unknown]'),
])
def test_wrong_provider_options_or_local_environment_remains_rejected(tmp_path,env,cls,pre,options):
 p=parse(tmp_path,env,r'\caption{Science \cite{k}.}',cls=cls,pre=pre,options=options)
 # The body is still refused; since bdb89c4 its verified bibliography is kept (bibliography_only).
 record=p['versions'][0]
 assert record['status']=='bibliography_only' and record['body_parse_error']['status']=='parse_error'
 assert p['elements']==[] and p['hierarchy']==[]

@pytest.mark.parametrize('env,cls,pre', [('tocentry','achemso',''),('sidewaysfigure','article',r'\usepackage{rotating}')])
def test_graphic_environment_cannot_hide_missing_citation_or_compilation_resource(tmp_path,env,cls,pre):
 assert parse(tmp_path,env,r'\caption{Science \cite{absent}.}',cls=cls,pre=pre)['versions'][0]['status']=='parse_error'
 assert parse(tmp_path,env,r'\input{missing-tex}',cls=cls,pre=pre)['versions'][0]['status']=='parse_error'
@pytest.mark.parametrize('env,cls,package',[('tocentry','achemso',''),('sidewaysfigure','article',r'\usepackage{rotating}')])
def test_explicit_literal_local_environment_preserves_definition_instead_of_becoming_float(tmp_path,env,cls,package):
 pre=package+r'\newenvironment{'+env+'}{Visible start.}{Visible end.}'
 p=parse(tmp_path,env,r'Science $x=y$ \cite{k}.',cls=cls,pre=pre)
 assert p['versions'][0]['status']=='success',p['versions']
 content=' '.join(n['content'] or '' for n in p['elements'])
 assert content.index('Visible start.') < content.index('Science $x=y$') < content.index('Visible end.')
 assert not any(n['kind']=='figure' for n in p['elements'])

@pytest.mark.parametrize('env,cls,package',[('tocentry','achemso',''),('sidewaysfigure','article',r'\usepackage{rotating}')])
def test_dynamic_local_environment_is_not_assumed_to_be_provider_float(tmp_path,env,cls,package):
 pre=package+r'\newenvironment{'+env+r'}{\ifunknown Lost\else Kept\fi}{}'
 p=parse(tmp_path,env,'Science.',cls=cls,pre=pre)
 assert p['versions'][0]['status']=='parse_error'

def test_newly_parseable_versions_cannot_create_duplicate_canonical_keys():
    from copy import deepcopy
    from src.m2.bibliography import parse_bibtex,unify
    original=parse_bibtex('@article{49,title={Earlier unrelated work},author={Other, Author},year={2020}}')[0]
    split=parse_bibtex('@article{49,title={An introduction to variational autoencoders},author={Diederik P Kingma and Max Welling},year={2019}}')[0]
    split['provider']='bibitem_conservative'
    split['raw']='Diederik~P Kingma, Max Welling, et~al.\n\\newblock An introduction to variational autoencoders.'
    unsplit=deepcopy(split);unsplit['authors']=['Diederik P Kingma, Max Welling, et al']
    source={3:[original],5:[split],6:[unsplit]};before=deepcopy(source)
    rows,aliases,_=unify('2507.18376',source)
    assert len(rows)==len({r['citation_key'] for r in rows})==3
    assert len({aliases[v]['49'] for v in source})==3
    for v in source:
        row=next(r for r in rows if r['citation_key']==aliases[v]['49'])
        assert row['authors']==source[v][0]['authors'] and row['year']==source[v][0]['year']
    assert source==before
    assert unify('2507.18376',{6:[unsplit],3:[original],5:[split]})==(rows,aliases,[])