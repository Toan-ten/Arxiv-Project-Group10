"""Only known preamble library imports may replace absent TeX distribution files."""
import pytest
from src.m2.parser import parse_versions
from src.m2.latex import Gatherer, ParseError

@pytest.mark.parametrize('library',['epsf','epsf.tex','xy','xy.tex','xypic','xypic.tex'])
def test_missing_distribution_library_in_preamble_keeps_scientific_body(tmp_path,library):
    (tmp_path/'main.tex').write_text(r'\documentclass{article}\input '+library+'\n'+r'\begin{document}\section{Results}Science $x=y$ \cite{k}.'+r'\begin{figure}\caption{Diagram $a=b$ \cite{k}}\end{figure}'+r'\begin{thebibliography}{9}\bibitem{k}A.\newblock Evidence.\end{thebibliography}\end{document}')
    result=parse_versions('2501.00001',[(1,tmp_path)])
    assert result['versions'][0]['status']=='success',result['versions'][0]['error']
    assert result['bibtex'][0]['citation_key']=='k'
    assert any(n['kind']=='figure' and r'Diagram $a=b$ \cite{k}' in n['content'] for n in result['elements'])
    assert any(n['kind']=='sentence' and r'Science $x=y$ \cite{k}' in n['content'] for n in result['elements'])
    assert all(e['version']==1 for e in result['hierarchy'])
    assert any('TeX distribution library' in x for x in result['versions'][0]['normalization_notes'])

@pytest.mark.parametrize('target',['epsf','xy','xypic','sections/xy','../xy','unknown','xy-custom'])
def test_missing_body_or_nonstandard_inputs_are_not_ignored(tmp_path,target):
    (tmp_path/'main.tex').write_text(r'\documentclass{article}\begin{document}Before.\input{'+target+r'}After.\end{document}')
    result=parse_versions('2501.00001',[(1,tmp_path)])
    assert result['versions'][0]['status']=='parse_error'

@pytest.mark.parametrize('library',['xy','epsf','xypic'])
def test_real_local_file_takes_precedence_over_distribution_assumption(tmp_path,library):
    (tmp_path/(library+'.tex')).write_text(r'\newcommand{\evidence}{Local science}')
    (tmp_path/'main.tex').write_text(r'\documentclass{article}\input{'+library+r'}\begin{document}\evidence.\end{document}')
    result=parse_versions('2501.00001',[(1,tmp_path)])
    assert result['versions'][0]['status']=='success'
    assert any(n['content']=='Local science.' for n in result['elements'])
    assert library+'.tex' in result['versions'][0]['included_files']


def test_missing_library_inside_group_keeps_explicit_error(tmp_path):
    (tmp_path/'main.tex').write_text(r'\documentclass{article}{\input{xy}}\begin{document}Content.\end{document}')
    result=parse_versions('2501.00001',[(1,tmp_path)])
    assert result['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('library',['xy','epsf','xypic'])
def test_prior_local_definitions_need_package_execution_evidence(tmp_path,library):
    (tmp_path/'main.tex').write_text(r'\documentclass{article}\newcommand{\xy}{Local content}\input{'+library+r'}\begin{document}\xy.\end{document}')
    result=parse_versions('2501.00001',[(1,tmp_path)])
    assert result['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('library',['xy','epsf','xypic'])
def test_library_load_cannot_silently_preserve_prior_local_environment(tmp_path,library):
    (tmp_path/'main.tex').write_text(r'\documentclass{article}\newenvironment{'+('epsfbox' if library=='epsf' else 'xy')+r'}{Wrong scientific prefix.}{Wrong suffix.}\input{'+library+r'}\begin{document}\begin{'+('epsfbox' if library=='epsf' else 'xy')+r'}Science.\end{'+('epsfbox' if library=='epsf' else 'xy')+r'}\end{document}')
    result=parse_versions('2501.00001',[(1,tmp_path)])
    assert result['versions'][0]['status']=='parse_error'
