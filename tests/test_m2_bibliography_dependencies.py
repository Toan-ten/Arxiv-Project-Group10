"""Missing library evidence is required by used entries, including expanded cites."""
import pytest
from src.m2.parser import parse_versions
from src.m2.bibliography import parse_bibtex

GOOD='@article{k,title={Scientific evidence},author={Doe, Jane},year={2025},journal={Verified Journal}}'
BAD='@article{unused,title={Other},author={Other},year={2024},journal=external}'

def parse(root,body,bib,preamble=''):
    (root/'main.tex').write_text(r'\documentclass{article}'+preamble+r'\begin{document}'+body+r'\bibliography{IEEEabrv,refs}\end{document}')
    (root/'refs.bib').write_text(bib)
    return parse_versions('2508.10247',[(1,root)])

@pytest.mark.parametrize('bad',[BAD,BAD.replace('journal=external','month=jul')])
def test_unresolved_strings_in_unused_entries_do_not_require_missing_library(tmp_path,bad):
    p=parse(tmp_path,r'\section{Results}Science $x=y$ \cite{k}.',GOOD+'\n'+bad)
    assert p['versions'][0]['status']=='success',p['versions'][0]['error']
    assert len(p['bibtex'])==1 and p['bibtex'][0]['title']=='Scientific evidence'
    assert p['bibtex'][0]['journal']=='Verified Journal'
    assert any(r'Science $x=y$ \cite{k}'in n['content']for n in p['elements'])

@pytest.mark.parametrize('body,preamble',[(r'Science \cite{unused}.',''),(r'Science \myevidence.',r'\newcommand{\myevidence}{\cite{unused}}'),(r'\nocite{*}.',''),(r'\allrefs.',r'\newcommand{\allrefs}{\nocite{*}}')])
def test_required_unknown_entries_and_wildcards_still_fail(tmp_path,body,preamble):
    p=parse(tmp_path,body,GOOD+'\n'+BAD,preamble)
    assert p['versions'][0]['status']=='parse_error'
    assert not p['hierarchy'] and not p['bibtex']


def test_expanded_wildcard_requires_missing_library_even_without_unknown_strings(tmp_path):
    p=parse(tmp_path,r'\allrefs.',GOOD,r'\newcommand{\allrefs}{\nocite{*}}')
    assert p['versions'][0]['status']=='parse_error'


def test_unknown_string_dependency_propagates_through_defined_string(tmp_path):
    p=parse(tmp_path,r'\cite{k}.','@string{j=external}\n'+GOOD.replace('{Verified Journal}','j'))
    assert p['versions'][0]['status']=='parse_error'


def test_missing_string_in_inherited_crossref_parent_is_not_lost(tmp_path):
    bib='@proceedings{parent,title={Meeting},journal=external}\n@inproceedings{k,author={Doe, Jane},year={2025},crossref={parent}}'
    p=parse(tmp_path,r'\cite{k}.',bib)
    assert p['versions'][0]['status']=='parse_error'


def test_expanded_self_contained_entry_remains_usable(tmp_path):
    p=parse(tmp_path,r'Science \myevidence.',GOOD+'\n'+BAD,r'\newcommand{\myevidence}{\cite{k}}')
    assert p['versions'][0]['status']=='success',p['versions'][0]['error']
    assert {r['citation_key']for r in p['bibtex']}=={'k'}


@pytest.mark.parametrize('definition',['@string{j=external}','@string{a=external}\n@string{j=a}'])
def test_cross_file_string_dependencies_remain_required(tmp_path,definition):
    (tmp_path/'strings.bib').write_text(definition)
    p=parse(tmp_path,r'\cite{k}.',GOOD.replace('{Verified Journal}','j'))
    # The actual source must name both files; no version/global search is allowed.
    source=(tmp_path/'main.tex').read_text().replace('{IEEEabrv,refs}','{IEEEabrv,strings,refs}')
    (tmp_path/'main.tex').write_text(source)
    p=parse_versions('2508.10247',[(1,tmp_path)])
    assert p['versions'][0]['status']=='parse_error'


def test_tracking_does_not_modify_entry_metadata_or_default_api():
    text='@string{j="Verified Journal"}\n'+GOOD.replace('{Verified Journal}','j')+'\n'+BAD
    state={};unknown=set()
    parsed=parse_bibtex(text,resolution_state=state,unresolved_strings=unknown)
    assert parsed==parse_bibtex(text)
    assert state['entries']['k']==set() and state['entries']['unused']=={'external'}
    assert unknown=={'external'}
