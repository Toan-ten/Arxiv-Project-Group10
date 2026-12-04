"""Defined acronym/glossary forms: no key echo and no inferred providers."""
import pytest
from src.m2.parser import parse_versions
from src.m2.runner import validate_tables

def parse(tmp_path, body, preamble, versions=None):
    sources=[]
    for v, content in (versions or {1:body}).items():
        p=tmp_path/f'v{v}';p.mkdir()
        (p/'main.tex').write_text(r'\documentclass{article}'+preamble+r'\begin{document}'+content+r'\bibliography{r}\end{document}',encoding='utf8')
        (p/'r.bib').write_text('@article{k,title={Evidence},year={2025}}',encoding='utf8')
        sources.append((v,p))
    result=parse_versions('2508.00001',sources);validate_tables(result);return result

def text(result):
    assert all(v['status']=='success' for v in result['versions']),result['versions']
    return ' '.join(n['content'] or '' for n in result['elements'])

AC=r'\usepackage[nolist]{acronym}\begin{acronym}[TM]\acro{TM}{Tsetlin Machine}\end{acronym}'
GL=r'\usepackage[acronym,nonumberlist,nopostdot,notree,nomain]{glossaries}\newacronym{ml}{ML}{machine learning}'

@pytest.mark.parametrize('pre,call,long,short',[(AC,r'\ac{TM}','Tsetlin Machine','TM'),(GL,r'\gls{ml}','machine learning','ML')])
def test_defined_first_then_repeated_use_preserves_content_and_math(tmp_path,pre,call,long,short):
    out=text(parse(tmp_path,call+r' studies $x=y$ \cite{k}. '+call+' repeats.',pre))
    assert f'{long} ({short}) studies $x=y$ '+r'\cite{k}.' in out
    assert f'{short} repeats.' in out and out.count(long)==1

def test_glossary_plural_capital_and_reset(tmp_path):
    p=GL+r'\newacronym[longplural={analysis tools},shortplural={ATs}]{at}{AT}{analysis tool}'
    out=text(parse(tmp_path,r'\Gls{ml}. \gls{ml}. \glsreset{ml}\gls{ml}. \glspl{at}. \glspl{at}.',p))
    assert 'Machine learning (ML).' in out and 'ML.' in out
    assert 'machine learning (ML).' in out and 'analysis tools (ATs).' in out and 'ATs.' in out

def test_raw_table_and_caption_share_first_use_in_source_order(tmp_path):
    body=r'\begin{table}\begin{tabular}{l}\ac{TM} \\\end{tabular}\caption{The \ac{TM} at $x=y$ \cite{k}.}\end{table}\section{Next \ac{TM}}The \ac{TM} continues.'
    p=parse(tmp_path,body,AC);out=text(p)
    assert out.count('Tsetlin Machine (TM)')==1 and r'\ac{' not in out
    assert r'\caption{The TM at $x=y$ \cite{k}.}' in out
    assert any(n['kind']=='heading' and n['content']=='Next TM' for n in p['elements'])
    assert all(e['version']==1 for e in p['hierarchy']) and p['bibtex'][0]['citation_key']=='k'

def test_first_use_is_independent_per_version_and_render_pass(tmp_path):
    p=parse(tmp_path,'',GL,versions={1:r'\gls{ml} \cite{k}.',2:r'\gls{ml} again \cite{k}.'})
    out=text(p);assert out.count('machine learning (ML)')==2
    assert {e['version'] for e in p['hierarchy']}=={1,2}
    assert all(v['citation_aliases']=={'k':'k'} for v in p['versions'])

def test_glossary_definition_math_and_citation_survive(tmp_path):
    out=text(parse(tmp_path,r'\gls{ml}.',r'\usepackage{glossaries}\newacronym{ml}{ML}{model $x$ \cite{k}}'))
    assert r'model $x$ \cite{k} (ML).' in out

def test_local_override_wins_over_glossary_provider(tmp_path):
    out=text(parse(tmp_path,r'\gls{ml}.',GL+r'\newcommand{\gls}[1]{Local #1}'))
    assert 'Local ml.' in out and 'machine learning' not in out

@pytest.mark.parametrize('context',[r'\iffalse\newacronym{ml}{ML}{machine learning}\fi',r'\newcommand{\unused}{\newacronym{ml}{ML}{machine learning}}',r'{\newacronym{ml}{ML}{machine learning}}'])
def test_inactive_uncalled_or_scoped_definition_is_not_global_evidence(tmp_path,context):
    p=parse(tmp_path,r'\gls{ml}.',r'\usepackage{glossaries}'+context)
    assert p['versions'][0]['status']=='parse_error' and not p['hierarchy']

@pytest.mark.parametrize('pre,body',[
    ('',r'\gls{ml}.'), (GL,r'\gls{unknown}.'),
    (GL,r'\gls[textformat=custom]{ml}.'),(GL,r'\gls{\dynamic}.'),
    (GL+r'\setacronymstyle{short-long}',r'\gls{ml}.'),
    (GL+r'\renewcommand{\glsnamefont}[1]{Lost #1}',r'\gls{ml}.'),
    (GL,r'{\glslocalreset{ml}}\gls{ml}.'),
    (GL,r'\newacronym{ml}{X}{Late}\gls{ml}.'),
    (GL+r'\newacronym{ml}{X}{Other}',r'\gls{ml}.'),
    (GL,r'$\gls{ml}$ then \gls{ml}.'),
])
def test_unknown_or_nondefault_semantics_remain_error(tmp_path,pre,body):
    p=parse(tmp_path,body,pre);assert p['versions'][0]['status']=='parse_error'


def test_unused_definition_and_inline_literal_do_not_mark_first_use(tmp_path):
    p=parse(tmp_path,r'\verb|\gls{ml}| \gls{ml}.',GL+r'\newcommand{\unused}{\gls{ml}}')
    out=text(p);assert r'\verb|\gls{ml}|' in out and 'machine learning (ML).' in out


@pytest.mark.parametrize('preamble,body',[
    (GL+r'\acused{ml}',r'\gls{ml}.'),
    (GL+r'\title{\gls{ml}}',r'\maketitle\gls{ml}.'),
    (r'\usepackage{glossaries}\newacronym{x}{X}{\unknown{Lost}}',r'\begin{table}\begin{tabular}{l}\gls{x}\end{tabular}\end{table}'),
    (GL,r'\begin{figure}\begin{unknown}\gls{ml}\end{unknown}\end{figure}'),
])
def test_unknown_form_or_hidden_execution_context_remains_error(tmp_path,preamble,body):
    assert parse(tmp_path,body,preamble)['versions'][0]['status']=='parse_error'


def test_comment_in_raw_float_does_not_use_acronym(tmp_path):
    out=text(parse(tmp_path,r'\begin{figure}\begin{comment}\gls{ml}\end{comment}\caption{\gls{ml}}\end{figure}',GL))
    assert r'\caption{machine learning (ML)}' in out


def test_acronym_reset_and_source_macro_invocation_preserve_first_use(tmp_path):
    out=text(parse(tmp_path,r'\phrase. \phrase. \acresetall\phrase.',AC+r'\newcommand{\phrase}{\ac{TM}}'))
    assert out.count('Tsetlin Machine (TM)')==2 and 'TM.' in out


def test_caption_glossary_math_and_citation_fields_are_validated(tmp_path):
    pre=r'\usepackage{glossaries}\newacronym{x}{X}{model $x$ \cite{k}}'
    out=text(parse(tmp_path,r'\begin{figure}\caption{\gls{x}}\end{figure}',pre))
    assert r'model $x$ \cite{k} (X)' in out


@pytest.mark.parametrize('call',[r'\glsresetall*'])
def test_unimplemented_star_or_reset_options_are_not_prose(tmp_path,call):
    assert parse(tmp_path,call+r'\gls{ml}.',GL)['versions'][0]['status']=='parse_error'


def test_glossary_definition_cannot_leak_to_sibling_version(tmp_path):
    sources=[]
    for v,preamble in [(1,GL),(2,r'\usepackage{glossaries}')]:
        p=tmp_path/f'v{v}';p.mkdir();(p/'main.tex').write_text(r'\documentclass{article}'+preamble+r'\begin{document}\gls{ml}.\end{document}',encoding='utf8');sources.append((v,p))
    p=parse_versions('2508.00001',sources);validate_tables(p)
    assert [v['status'] for v in p['versions']]==['success','parse_error']
    assert {e['version'] for e in p['hierarchy']}=={1}


def test_glossary_generated_citation_uses_own_version_canonical_key(tmp_path):
    sources=[]
    for v,title in [(1,'One'),(2,'Other')]:
        p=tmp_path/f'v{v}';p.mkdir()
        pre=r'\usepackage{glossaries}\newacronym{x}{X}{model \cite{k}}'
        (p/'main.tex').write_text(r'\documentclass{article}'+pre+r'\begin{document}\gls{x}.\bibliography{r}\end{document}',encoding='utf8')
        (p/'r.bib').write_text('@article{k,title={'+title+'},year={2025}}',encoding='utf8');sources.append((v,p))
    p=parse_versions('2508.00001',sources);text(p)
    nodes={n['element_id']:n for n in p['elements']};bib={b['citation_key']:b for b in p['bibtex']}
    aliases=[v['citation_aliases']['k'] for v in p['versions']]
    assert len(set(aliases))==2
    for v,alias in zip((1,2),aliases):
        assert bib[alias]['title']==('One' if v==1 else 'Other')
        assert any('\\cite{'+alias+'}' in nodes[e['element_id']]['content'] for e in p['hierarchy'] if e['version']==v)



def test_global_acrodef_from_included_preamble_uses_explicit_short_form(tmp_path):
    (tmp_path/'defs.tex').write_text(r'\acrodef{fsq}[FSQ]{Finite Scalar Quantization}',encoding='utf8')
    (tmp_path/'main.tex').write_text(r'\documentclass{article}\usepackage[nolist]{acronym}\input{defs}\begin{document}\ac{fsq}. \ac{fsq}.\end{document}',encoding='utf8')
    out=text(parse_versions('2508.00001',[(1,tmp_path)]))
    assert 'Finite Scalar Quantization (FSQ).' in out and 'FSQ.' in out


def test_explicit_acused_changes_only_named_entry_and_reset_restores_first_use(tmp_path):
    out=text(parse(tmp_path,r'\acused{TM}\ac{TM}. \acresetall\ac{TM}.',AC))
    assert out.startswith('Version 1 root TM.') and out.count('Tsetlin Machine (TM)')==1


@pytest.mark.parametrize('declaration',[r'{\acrodef{x}{Lost}}',r'\newcommand{\unused}{\acrodef{x}{Lost}}',r'\iffalse\acrodef{x}{Lost}\fi'])
def test_acrodef_scoped_or_not_executed_is_not_definition_evidence(tmp_path,declaration):
    assert parse(tmp_path,r'\ac{x}.',r'\usepackage{acronym}'+declaration)['versions'][0]['status']=='parse_error'


def test_scoped_acused_has_verified_global_effect(tmp_path):
    out=text(parse(tmp_path,r'{\acused{TM}}\ac{TM}.',AC))
    assert 'TM.' in out and 'Tsetlin Machine' not in out


@pytest.mark.parametrize('body',[
    r'\gls{ml}.\renewcommand{\gls}[1]{Changed}\gls{ml}.',
    r'{\renewcommand{\gls}[1]{Changed}\gls{ml}}\gls{ml}.',
    r'\let\gls\unknown\gls{ml}.',
])
def test_body_scoped_or_aliased_override_is_not_applied_retroactively(tmp_path,body):
    assert parse(tmp_path,body,GL)['versions'][0]['status']=='parse_error'



def test_acronym_plural_and_capitalized_forms_share_used_state(tmp_path):
    pre=r'\usepackage[nolist]{acronym}\acrodef{la}[LA]{learning automaton}\acrodefplural{la}[LAs]{learning automata}'
    out=text(parse(tmp_path,r'\Acp{la}. \acp{la}. \acresetall\Ac{la}.',pre))
    assert 'Learning automata (LAs).' in out and 'LAs.' in out and 'Learning automaton (LA).' in out



def test_glossary_global_reset_in_group_and_type_filter_are_supported(tmp_path):
    out=text(parse(tmp_path,r'\gls{ml}. {\glsreset{ml}}\gls{ml}. \glsresetall[acronym]\gls*{ml}. \gls{ml}.',GL))
    assert out.count('machine learning (ML)')==3 and out.endswith('ML.')


def test_glossary_index_format_does_not_change_visible_text(tmp_path):
    out=text(parse(tmp_path,r'\gls[format=hyperbf]{ml}.',GL))
    assert 'machine learning (ML).' in out


def test_acronym_does_not_invent_per_entry_reset_api(tmp_path):
    assert parse(tmp_path,r'\acreset{TM}\ac{TM}.',AC)['versions'][0]['status']=='parse_error'
