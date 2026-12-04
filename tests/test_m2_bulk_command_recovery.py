"""Source-backed command families; no generic unknown-command stripping."""
import pytest
from test_m2_cross_team_recovery import parse, document, contents


def source(body, *, cls='article', pre=''):
    return '\\documentclass{'+cls+'}'+pre+'\\begin{document}'+body+'\\end{document}'


def result(tmp_path, body, *, cls='article', pre='', other=None):
    return parse(tmp_path, {'main.tex':source(body,cls=cls,pre=pre),
        'refs.bib':'@article{k,title={Evidence},author={Doe, Jane},year={2025}}'},other=other)


@pytest.mark.parametrize('layout',[r'\addvspace{10pt}',r'\addvspace{-1.5ex plus 2pt minus 1pt}',
    r'\penalty9999\nobreak',r'\addpenalty{-50}',r'\unskip'])
def test_layout_family_keeps_following_groups_math_citations_and_list_tree(tmp_path,layout):
    r=result(tmp_path,r'\section{Science}'+layout+r'{Measured $x=y$ \cite{k}.}'
        r'\begin{itemize}\item First.\item Second.\end{itemize}\bibliography{refs}')
    assert r['versions'][0]['status']=='success',r['versions']
    assert r'Measured $x=y$ \cite{k}.' in contents(r)
    items=[n for n in r['elements']if n['kind']=='item']
    assert len(items)==2
    assert r['bibtex'][0]['citation_key']=='k'


@pytest.mark.parametrize('layout',[r'\addvspace{\unknown}',r'\penalty\unknown',r'\addpenalty{1+2}'])
def test_layout_dynamic_values_remain_errors(tmp_path,layout):
    r=result(tmp_path,'Before. '+layout+'After.')
    assert r['versions'][0]['status']!='success'


@pytest.mark.parametrize('name', ['unskip','addvspace','penalty','nobreak'])
def test_layout_local_override_is_expanded_instead_of_dropped(tmp_path,name):
    r=result(tmp_path,'Before '+chr(92)+name+' After.',pre='\\newcommand{'+chr(92)+name+'}{Visible override.}')
    assert r['versions'][0]['status']=='success'
    assert 'Visible override.' in contents(r)


def test_unskip_removes_only_trailing_spacing_not_punctuation_or_words(tmp_path):
    r=result(tmp_path,r'Alpha \unskip, beta. Gamma\unskip delta.')
    assert r['versions'][0]['status']=='success'
    assert 'Alpha, beta.'in contents(r) and 'Gammadelta.'in contents(r)


@pytest.mark.parametrize('command,expected',[(r'\MakeUppercase{a {nested} phrase}','A NESTED PHRASE'),
    (r'\MakeLowercase{A {NESTED} PHRASE}','a nested phrase'),
    (r'\MakeUppercase{\romannumeral 12}','XII'),
    (r'\MakeUppercase{\textbf{case}}','CASE')])
def test_literal_case_wrappers_keep_visible_case_and_argument_boundary(tmp_path,command,expected):
    r=result(tmp_path,command+r'. Then $x$ \cite{k}.\bibliography{refs}')
    assert r['versions'][0]['status']=='success',r['versions']
    assert expected+'.'in contents(r) and r'Then $x$ \cite{k}.'in contents(r)


@pytest.mark.parametrize('value',[r'\unknown{Hidden}',r'\romannumeral\dynamic',r'\cite{k}',r'$x$'])
def test_case_wrappers_do_not_guess_dynamic_or_protected_token_semantics(tmp_path,value):
    r=result(tmp_path,r'\MakeUppercase{'+value+'}')
    assert r['versions'][0]['status']!='success'


def test_case_local_override_keeps_its_content(tmp_path):
    r=result(tmp_path,r'\MakeUppercase{Visible}.',pre=r'\newcommand{\MakeUppercase}[1]{Local #1}')
    assert r['versions'][0]['status']=='success' and 'Local Visible.'in contents(r)


def test_informs_author_affiliation_email_abstract_keywords_are_not_discarded(tmp_path):
    r=result(tmp_path,r'\TITLE{Measured Science}\ARTICLEAUTHORS{'
        r'\AUTHOR{Ada, Bob}\AFF{Institute $X$\\\EMAIL{ada@example.org}}'
        r'\AUTHOR{Cara}\AFF{Other \cite{k}}}'
        r'\ABSTRACT{Results $x=y$ \cite{k}.}\KEYWORDS{Models; evidence}'
        r'\section{Results}Body.\bibliography{refs}',cls='informs3',pre=r'\usepackage{hyperref}')
    assert r['versions'][0]['status']=='success',r['versions']
    text=contents(r)
    assert all(s in text for s in ['Measured Science','Ada, Bob','Institute $X$','ada@example.org','Cara',r'Other \cite{k}',r'Results $x=y$ \cite{k}.','Models; evidence','Body.'])
    assert text.index('Ada')<text.index('Institute')<text.index('Cara')<text.index('Other')<text.index('Results $x')
    note=next(n for n in r['versions'][0]['layout_metadata']if n.get('command')=='ARTICLEAUTHORS')
    assert [a['name']for a in note['authors']]==['Ada, Bob','Cara']
    assert note['authors'][0]['affiliations']==[r'Institute $X$\\\EMAIL{ada@example.org}']


@pytest.mark.parametrize('body,cls,pre',[
    (r'\ARTICLEAUTHORS{\AUTHOR{Ada}\AFF{Institute}}','article',''),
    (r'\ARTICLEAUTHORS{\AFF{Orphan}}','informs3',''),
    (r'\ARTICLEAUTHORS{\AUTHOR{Ada}\unknown{Hidden}}','informs3',''),
    (r'\ARTICLEAUTHORS{\AUTHOR{Ada}\AFF{Institute}}','informs3',r'\newcommand{\AUTHOR}[1]{Changed #1}'),
    (r'\EMAIL{orphan@example.org}','informs3','')])
def test_informs_unknown_relationships_providers_or_overrides_fail_safely(tmp_path,body,cls,pre):
    r=result(tmp_path,body,cls=cls,pre=pre)
    assert r['versions'][0]['status']!='success'


def test_informs_outer_local_override_remains_authoritative(tmp_path):
    r=result(tmp_path,r'\ARTICLEAUTHORS{Kept.}',cls='informs3',pre=r'\newcommand{\ARTICLEAUTHORS}[1]{Local #1}')
    assert r['versions'][0]['status']=='success' and 'Local Kept.'in contents(r)


@pytest.mark.parametrize('year',[2024,2025])
@pytest.mark.parametrize('name,label',[('answerYes','[Yes]'),('answerNo','[No]'),('answerNA','[NA]'),('answerTODO','[TODO]'),('justificationTODO','[TODO]')])
def test_neurips_checklist_family_keeps_labels_optional_arguments_and_next_group(tmp_path,year,name,label):
    r=result(tmp_path,chr(92)+name+r'[Shown $x$ \cite{k}]{Following.}\bibliography{refs}',pre=r'\usepackage{neurips_'+str(year)+'}')
    assert r['versions'][0]['status']=='success',r['versions']
    assert label in contents(r) and 'Following.'in contents(r)
    if name in {'answerYes','answerNo','answerNA'}:
        assert r'Shown $x$ \cite{k}'in contents(r)
    else:
        assert 'Shown'not in contents(r)
        assert any('Shown'in n.get('optional','')for n in r['versions'][0]['layout_metadata'])


@pytest.mark.parametrize('name',['answerYes','answerNo','answerNA','answerTODO','justificationTODO'])
def test_neurips_checklist_does_not_guess_provider_and_respects_local_override(tmp_path,name):
    pre=r'\usepackage{neurips_2025}\newcommand{'+chr(92)+name+r'}[1][]{Local #1}'
    r=result(tmp_path,chr(92)+name+r'[Detail].',pre=pre)
    assert r['versions'][0]['status']=='success' and 'Local Detail.'in contents(r)


@pytest.mark.parametrize('pre',[r'',r'\usepackage{neurips_2099}',r'\usepackage{neurips_2025}\newcommand{\textcolor}[2]{Changed #2}'])
def test_neurips_unverified_provider_or_color_override_is_not_silently_dropped(tmp_path,pre):
    r=result(tmp_path,r'\answerYes[Visible].',pre=pre)
    assert r['versions'][0]['status']!='success'


def test_informs4_common_grammar_and_classification_metadata(tmp_path):
    r=result(tmp_path,r'\ARTICLEAUTHORS{\AUTHOR{Ada}\AFF{Institute}}'
        r'\MSCCLASS{Primary: 90C10}\ORMSCCLASS{Programming}\SUBJECTCLASS{Models}\AREAOFREVIEW{Optimization}',cls='informs4')
    assert r['versions'][0]['status']=='success',r['versions']
    assert all(s in contents(r)for s in ['Ada','Institute','90C10','Programming','Models','Optimization'])


@pytest.mark.parametrize('cls,option',[('informs3','blindrev'),('informs4','dblanonrev')])
def test_informs_blind_review_authors_are_not_exposed_as_visible_body(tmp_path,cls,option):
    text='\\documentclass['+option+']{'+cls+'}'+r'\begin{document}\ARTICLEAUTHORS{\AUTHOR{Private}\AFF{Institute}}\end{document}'
    r=parse(tmp_path,{'main.tex':text})
    assert r['versions'][0]['status']!='success'



def test_neurips_default_argument_matches_the_official_definition_spacing(tmp_path):
    one=tmp_path/'provider';two=tmp_path/'definition';one.mkdir();two.mkdir()
    actual=result(one,r'\answerTODO Next.',pre=r'\usepackage{neurips_2025}')
    expected=result(two,r'\answerTODO Next.',pre=r'\newcommand{\answerTODO}[1][]{\textcolor{red}{\bf [TODO]}}')
    assert actual['versions'][0]['status']==expected['versions'][0]['status']=='success'
    assert contents(actual)==contents(expected)
