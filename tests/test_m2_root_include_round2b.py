"""Root/include recovery must be supported by literal same-version evidence."""
import pytest
from src.m2.latex import Gatherer, ParseError, supplement_evidence
from tests.test_m2_cross_team_recovery import parse, document, contents


@pytest.mark.parametrize('setup', [
    r'\setcounter{equation}{0}',
    r'\makeatletter\renewcommand{\theequation}{S\@arabic\c@equation}\makeatother',
    r'\pagenumbering{arabic}',
])
def test_supplement_title_after_literal_frontmatter(tmp_path, setup):
    supplement = document(setup + r'\title{Supplementary Material for Main science}\maketitle Separate text.')
    result = parse(tmp_path, {'a.tex': document(r'\section{Results}Main $x=y$.'), 'b.tex': supplement})
    assert result['versions'][0]['status'] == 'success', result['versions']
    assert result['versions'][0]['root'] == 'a.tex'
    assert 'Separate text' not in contents(result)
    assert 'Main $x=y$.' in contents(result)


@pytest.mark.parametrize('title', ['Supplementary: Main science', 'Supplementary Information of Main science',
                                    r'\LARGE Supplementary Material: Main science'])
def test_explicit_supplement_title_forms(tmp_path, title):
    result = parse(tmp_path, {'a.tex': document('Main science.'), 'b.tex': document('Separate science.', title=title)})
    assert result['versions'][0]['status'] == 'success', result['versions']
    assert result['versions'][0]['root'] == 'a.tex'


def test_counter_formatter_definition_does_not_hide_supplement_role(tmp_path):
    supplement = document('Separate science.', preamble=r'\def\theequation{S\arabic{equation}}', title='Supplementary Information of Main science')
    result = parse(tmp_path, {'a.tex': document('Main.'), 'b.tex': supplement})
    assert result['versions'][0]['status'] == 'success', result['versions']


@pytest.mark.parametrize('pre', [r'\def\arabic#1{\title{Independent}}',
    r'\def\theequation{\title{Independent}}', r'\def\setcounter#1#2{\title{Independent}}',
    r'\def\LARGE{\title{Independent}}', r'\ifunknown\title{Independent}\fi'])
def test_role_dependencies_cannot_be_redefined_or_dynamic(tmp_path, pre):
    supplement = document(r'\setcounter{equation}{0}\title{\LARGE Supplementary Material for Main}\maketitle Other.', preamble=pre)
    result = parse(tmp_path, {'a.tex': document('Main.'), 'b.tex': supplement})
    assert 'found 2' in result['versions'][0]['error']


@pytest.mark.parametrize('other', [document('Other.', title='Supplementary measurements in quantum systems'),
    document(r'Scientific text. \title{Supplementary Material}'), document('Independent science.')])
def test_role_is_not_inferred_from_scientific_title_late_title_or_filename(tmp_path, other):
    result = parse(tmp_path, {'main.tex': document('Main.'), 'supplement.tex': other})
    assert 'found 2' in result['versions'][0]['error']


def test_input_path_retains_order_math_citations_and_own_version(tmp_path):
    main = document(r'\section{Results}Before. \input{part} After. \input{part}',
        preamble=r'\input{imports}')
    result = parse(tmp_path, {'main.tex': main,
        'imports.tex': r'\makeatletter\def\input@path{{figs/}{extra/}}\makeatother',
        'figs/part.tex': r'\subsection{Evidence}Read $x=y$ \cite{k}.',
        'extra/part.tex': 'Wrong fallback.',
        'main.bbl': r'\begin{thebibliography}{1}\bibitem{k}Own reference.\end{thebibliography}'})
    rec = result['versions'][0]
    assert rec['status'] == 'success', result['versions']
    assert rec['included_files'] == ['main.tex', 'imports.tex', 'figs/part.tex']
    text = contents(result)
    assert text.index('Before.') < text.index('Read $x=y$') < text.index('After.')
    assert 'Wrong fallback' not in text
    assert len([e for e in result['hierarchy'] if e['version'] == 1]) > 0
    assert {x['citation_key'] for x in result['bibtex']} == {'k'}


def test_input_path_does_not_override_existing_literal_file(tmp_path):
    result = parse(tmp_path, {'main.tex': document(r'\input{part}', r'\def\input@path{{figs/}}'),
        'part.tex': 'Exact file.', 'figs/part.tex': 'Fallback file.'})
    assert result['versions'][0]['status'] == 'success', result['versions']
    assert 'Exact file.' in contents(result) and 'Fallback file.' not in contents(result)


@pytest.mark.parametrize('setup', [r'\def\input@path{{\dynamic/}}', r'\def\input@path{{../v2/}}',
    r'\def\input@path{{/outside/}}', r'{\def\input@path{{figs/}}}', r'\edef\input@path{{figs/}}',
    r'\let\input@path\unknown', r'\def\input@path#1{{figs/}}'])
def test_unproven_input_path_is_not_a_basename_fallback(tmp_path, setup):
    result = parse(tmp_path, {'main.tex': document(r'\input{part}', setup), 'figs/part.tex': 'Must not leak.'})
    assert result['versions'][0]['status'] == 'parse_error'
    assert not result['elements']


def test_input_path_cycle_and_missing_resource_remain_errors(tmp_path):
    result = parse(tmp_path, {'main.tex': document(r'\input{part}', r'\def\input@path{{figs/}}'),
        'figs/part.tex': r'\input{part}'})
    assert result['versions'][0]['status'] == 'parse_error'
    assert 'cycle' in result['versions'][0]['error']


def test_input_path_is_relative_to_compilation_root_not_fragment(tmp_path):
    result = parse(tmp_path, {'main.tex': document(r'\input{sections/part}', r'\def\input@path{{figs/}}'),
        'sections/part.tex': r'\input{proof}', 'figs/proof.tex': 'Verified proof.',
        'sections/figs/proof.tex': 'Wrong directory.'})
    assert result['versions'][0]['status'] == 'success', result['versions']
    assert 'Verified proof.' in contents(result) and 'Wrong directory' not in contents(result)


def test_primitive_unbraced_input_does_not_search_latex_input_path(tmp_path):
    result = parse(tmp_path, {'main.tex': document('Before. ' + r'\input part ' + 'After.', r'\def\input@path{{figs/}}'),
        'figs/part.tex': 'Not found by primitive.'})
    assert result['versions'][0]['status'] == 'parse_error'
    assert 'Missing compilation resource' in result['versions'][0]['error']


def test_rejected_later_search_directory_cannot_be_bypassed(tmp_path):
    result = parse(tmp_path, {'main.tex': document(r'\input{part}', r'\def\input@path{{figs/}{../v2/}}'),
        'figs/part.tex': 'Must not bypass unsafe search list.'})
    assert result['versions'][0]['status'] == 'parse_error'
    assert not result['elements']


@pytest.mark.parametrize('provider', ['revtex4', 'revtex4-1', 'revtex4-2'])
def test_revtex_preprint_metadata_does_not_hide_supplement_title(tmp_path, provider):
    other = (r'\documentclass{' + provider + r'}\begin{document}\preprint{APS/123-QED}'
             r'\title{Supplementary Information: Main science}\maketitle Separate text.\end{document}')
    result = parse(tmp_path, {'a.tex': document('Main science.'), 'b.tex': other})
    assert result['versions'][0]['status'] == 'success', result['versions']
    assert result['versions'][0]['root'] == 'a.tex'


@pytest.mark.parametrize('other', [
    document(r'\preprint{APS/123-QED}\title{Supplementary Material}'),
    r'\documentclass{revtex4-2}\def\preprint#1{\title{Independent}}\begin{document}\preprint{APS/123-QED}\title{Supplementary Material}\end{document}',
    r'\documentclass{revtex4-2}\begin{document}\preprint{\unknown}\title{Supplementary Material}\end{document}',
])
def test_unproven_preprint_cannot_prove_role(tmp_path, other):
    result = parse(tmp_path, {'a.tex': document('Main.'), 'b.tex': other})
    assert 'found 2' in result['versions'][0]['error']


@pytest.mark.parametrize('target', ['input', 'include', 'IfFileExists', 'InputIfFileExists', '@iffileonpath'])
def test_local_file_loader_override_cannot_activate_input_path(tmp_path, target):
    pre = r'\def\input@path{{figs/}}' + chr(92) + 'def' + chr(92) + target + '{Different content.}'
    result = parse(tmp_path, {'main.tex': document(r'\input{part}', pre), 'figs/part.tex': 'Unproved content.'})
    assert result['versions'][0]['status'] == 'parse_error'
    assert not result['elements']


def test_input_path_and_bibliography_evidence_do_not_leak_between_versions(tmp_path):
    pre = r'\def\input@path{{figs/}}'
    body = r'\input{part}\bibliography{refs}'
    first = {'main.tex': document(body, pre), 'figs/part.tex': r'Own content \cite{k}.',
             'refs.bib': '@article{k,title={Own version work},year={2025}}'}
    second = {'main.tex': document(body, pre)}
    result = parse(tmp_path, first, other=second)
    by_version = {v['version']:v for v in result['versions']}
    assert by_version[1]['status'] == 'success'
    assert by_version[2]['status'] == 'parse_error'
    assert 'Missing compilation resource' in by_version[2]['error']
    assert {e['version'] for e in result['hierarchy']} == {1}
    assert not by_version[2].get('bibliography_evidence')
