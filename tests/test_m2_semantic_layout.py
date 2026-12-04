"""Layout declarations consume no scientific arguments or local overrides."""
import pytest
from src.m2.parser import parse_versions
from src.m2.runner import validate_tables

def parse(tmp_path,body,pre=''):
 (tmp_path/'main.tex').write_text(r'\documentclass{article}'+pre+r'\begin{document}\section{Results}'+body+r'\section{Next}Next content.\bibliography{refs}\end{document}',encoding='utf8')
 (tmp_path/'refs.bib').write_text('@article{k,title={Evidence},author={Doe, Jane},year={2025}}',encoding='utf8')
 p=parse_versions('2508.00001',[(1,tmp_path)]);validate_tables(p);return p

def text(p):
 assert p['versions'][0]['status']=='success',p['versions']
 return ' '.join(n['content'] or '' for n in p['elements'])

@pytest.mark.parametrize('command',['eject','flushleft','flushright'])
def test_layout_declaration_keeps_following_group_math_citation_and_heading(tmp_path,command):
 p=parse(tmp_path,'Before.\\'+command+r'{\textbf{Visible} $x=y$ \cite{k}.} Following.')
 s=text(p);assert 'Before.' in s and 'Visible $x=y$' in s and r'\cite{k}' in s and 'Following.' in s and 'Next content.' in s
 assert p['bibtex'][0]['citation_key']=='k'
 nodes={n['element_id']:n for n in p['elements']};edge=next(e for e in p['hierarchy'] if 'Visible' in (nodes[e['element_id']]['content'] or ''))
 assert edge['version']==1 and nodes[edge['parent_id']]['content']=='Results'

@pytest.mark.parametrize('command',['eject','flushleft','flushright'])
def test_local_macro_has_precedence_over_layout_meaning(tmp_path,command):
 p=parse(tmp_path,'\\'+command+r'{science} Following.',r'\newcommand{'+chr(92)+command+r'}[1]{Local #1!}')
 assert 'Local science! Following.' in text(p)

@pytest.mark.parametrize('command',['eject','flushleft','flushright'])
def test_layout_does_not_hide_unknown_command_or_citation(tmp_path,command):
 p=parse(tmp_path,'\\'+command+r'{\unknown Science.}')
 assert p['versions'][0]['status']=='parse_error'
 p=parse(tmp_path,'\\'+command+r'{Science \cite{missing}.}')
 assert p['versions'][0]['status']=='parse_error'

def test_alignment_declaration_does_not_consume_the_label_as_argument(tmp_path):
 p=parse(tmp_path,r'{\flushleft\bf Abstract:} Scientific statement.\begin{equation}E=mc^2\end{equation}{\flushleft\bf Acknowledgements}. Thanks \cite{k}.')
 s=text(p);assert 'Abstract:' in s and 'Scientific statement.' in s and 'Acknowledgements' in s and 'Thanks' in s
 assert any(n['kind']=='block_formula' and 'E=mc^2' in n['content'] for n in p['elements'])

def test_missing_include_stays_an_error_after_layout(tmp_path):
 assert parse(tmp_path,r'\eject\input{missing}')['versions'][0]['status']=='parse_error'