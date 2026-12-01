"""Provider-checked formatting recovery with scientific tokens intact."""
import pytest
from src.m2.parser import parse_versions
from src.m2.runner import validate_tables

BIB='@article{k,title={Evidence},author={Doe, Jane},year={2025}}'
def render(tmp_path, body, preamble=''):
 (tmp_path/'main.tex').write_text(r'\documentclass{article}'+preamble+r'\begin{document}'+body+r'\end{document}',encoding='utf8')
 (tmp_path/'refs.bib').write_text(BIB,encoding='utf8')
 p=parse_versions('2508.00001',[(1,tmp_path)]);validate_tables(p);return p

def text(p):
 assert p['versions'][0]['status']=='success',p['versions']
 return ' '.join(n['content'] or '' for n in p['elements'])

@pytest.mark.parametrize('package',['soul','soulutf8'])
def test_soul_underline_keeps_nested_content_citation_math_and_following_section(tmp_path,package):
 p=render(tmp_path,r'\section{First}Before \ul{Measured \textbf{result} $x=y$ \cite{k}}. After.\section{Next}Next content.\bibliography{refs}',r'\usepackage{'+package+'}')
 s=text(p);assert 'Measured result $x=y$' in s and r'\cite{k}' in s and '. After.' in s and 'Next content.' in s
 assert p['bibtex'][0]['citation_key']=='k'
 assert all(e['version']==1 for e in p['hierarchy'])

@pytest.mark.parametrize('command,preamble,body',[
 ('ul','',r'\ul{Science}'),
 ('newgeometry','',r'\newgeometry{left=2cm}Science'),
 ('newgeometry',r'\usepackage{geometry}',r'\newgeometry{left=\unknown}Science'),
 ('newgeometry',r'\usepackage{geometry}',r'\newgeometry{mystery=2cm}Science'),
 ('kern','',r'A\kern\unknown B'),
 ('kern','',r'A\kern2ptScience'),
])
def test_unknown_provider_or_dynamic_formatting_remains_error(tmp_path,command,preamble,body):
 p=render(tmp_path,body,preamble);assert p['versions'][0]['status']=='parse_error'

@pytest.mark.parametrize('name,package',[('ul','soul'),('newgeometry','geometry'),('kern','')])
def test_local_definition_precedes_formatting_handler(tmp_path,name,package):
 pre=(r'\usepackage{'+package+'}' if package else '')+r'\newcommand{'+chr(92)+name+r'}[1]{Local #1!}'
 assert 'Local science! Following.' in text(render(tmp_path,'\\'+name+r'{science} Following.',pre))

@pytest.mark.parametrize('options',['left=1.9cm, right=1.9cm, top=2.54cm, bottom=1.9cm','margin={2cm,3cm},includehead','top=.75in,bottom=0.1cm'])
def test_literal_geometry_only_consumes_options_not_body(tmp_path,options):
 p=render(tmp_path,r'Before.\newgeometry{'+options+r'}\section{Results}Measured $x=y$ \cite{k}.\restoregeometry Following.\bibliography{refs}',r'\usepackage{geometry}')
 s=text(p);assert 'Before.' in s and 'Measured $x=y$' in s and 'Following.' in s and r'\cite{k}' in s
 assert any(n['content']=='Results' for n in p['elements'])

@pytest.mark.parametrize('dimension',['0.1em','-2pt','.5ex','+1.25mm'])
def test_literal_kern_keeps_adjacent_brackets_punctuation_and_science(tmp_path,dimension):
 p=render(tmp_path,r'[O\kern'+dimension+r'{\sc ii}] $\lambda3727$ \cite{k}.\section{Next}After.\bibliography{refs}')
 s=text(p);assert '[O ii]' in s and r'$\lambda3727$' in s and r'\cite{k}' in s and 'After.' in s
def test_soul_inside_word_and_source_defined_text_macro(tmp_path):
 p=render(tmp_path,r'\named{K}nowing the Un\ul{k}nown. \cite{k}.\bibliography{refs}',r'\usepackage{soul}\newcommand{\named}[1]{\ul{#1}}')
 s=text(p);assert 'Knowing the Unknown.' in s and r'\cite{k}' in s

@pytest.mark.parametrize('definition',[r'\newcommand{\word}{\word}',r'\newcommand{\word}{\unknown}'])
def test_soul_does_not_hide_recursive_or_unknown_local_macro(tmp_path,definition):
 p=render(tmp_path,r'\ul{\word} Following.',r'\usepackage{soul}'+definition)
 assert p['versions'][0]['status']=='parse_error'