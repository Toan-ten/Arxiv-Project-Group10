"""Khóa setup tĩnh thật và ranh giới từ chối cấu trúc động của MS3."""
import hashlib
import json
from pathlib import Path

import pytest

from src.m2.bibliography import parse_bbl
from src.m2.latex import ParseError

ROOT = Path(__file__).parent / 'fixtures/m2_bibliography/ms3'
CASES = json.loads((ROOT / 'manifest.json').read_text())


@pytest.mark.parametrize('case', CASES, ids=lambda c: c['fixture'])
def test_static_source_fragments(case):
    data = (ROOT / case['fixture']).read_bytes()
    assert hashlib.sha256(data).hexdigest() == case['fixture_sha256']
    entries = parse_bbl(data.decode(), enriched=True)
    assert len(entries) == 1
    assert entries[0]['key'] == case['expected_key']
    assert entries[0]['raw']
    assert all(f in entries[0]['field_evidence'] for f in ('title', 'authors', 'year'))


@pytest.mark.parametrize('setup', [
    r'\setlength\itemsep{\value{counter}}',
    r'\definecolor{x}{rgb}{\input{file},0,0}',
    r'\def\cfudot#1{\bibitem{hidden}#1}',
    r'\def\polhk#1{\input{file}}',
    r'\providecommand{\bibitemdeclare}[2]{\bibitem{#2}}',
    r'\@ifundefined{X}{\newcommand{\X}{\bibitem{hidden}}}{}',
    r'\expandafter\ifx\csname doi\endcsname\relax\def\doi#1{\bibitem{hidden}}\fi',
])
def test_dynamic_setup_is_rejected(setup):
    with pytest.raises(ParseError):
        parse_bbl(setup + r'\begin{thebibliography}{1}\bibitem{k}A.\end{thebibliography}')


@pytest.mark.parametrize('body', [
    r'\iftrue\bibitem{k}A.\fi',
    r'\ifmmode\bibitem{k}A.\else\bibitem{other}B.\fi',
    r'\newif\ifchoice\ifchoice\bibitem{k}A.\fi',
    r'\bibitemdeclare{article}{wrong}\bibitem{k}A.',
])
def test_dynamic_items_are_rejected(body):
    with pytest.raises(ParseError):
        parse_bbl(r'\begin{thebibliography}{1}' + body + r'\end{thebibliography}')


def test_biblatex_missing_and_static_preamble():
    text = (r'\refsection{0}\datalist[entry]{nty/global//global/global}'
            r"\preamble{\def\cprime{$'$}}"
            r'\entry{k}{article}{}\field{title}{Known title}\endentry'
            r'\enddatalist\missing{unavailable}\endrefsection')
    entries = parse_bbl(text, enriched=True)
    assert [e['key'] for e in entries] == ['k']
    assert entries[0]['title'] == 'Known title'
    with pytest.raises(ParseError):
        parse_bbl(text.replace(r"\def\cprime{$'$}", r'\input{other}'))


def test_amsrefs_repeated_editor_and_conflicting_title():
    text = (r'\begin{bibdiv}\begin{biblist}\bib{k}{book}{'
            r'editor={A. Editor},editor={B. Editor},title={Known title},date={2020}}'
            r'\end{biblist}\end{bibdiv}')
    entry = parse_bbl(text)[0]
    assert entry['fields']['editor'] == 'A. Editor and B. Editor'
    assert entry['authors'] is None
    with pytest.raises(ParseError, match='Conflicting AMSRefs field'):
        parse_bbl(text.replace('date={2020}', 'title={Another title}'))


def test_existing_href_and_path_fallback_remains_supported():
    setup = (r'\expandafter\ifx\csname href\endcsname\relax'
             r'\def\href#1#2{#2}\def\path#1{#1}\fi')
    entry = parse_bbl(r'\begin{thebibliography}{1}' + setup
                      + r'\bibitem{k}Alice.\newblock Known title.'
                      + r'\end{thebibliography}')[0]
    assert entry['key'] == 'k' and entry['title'] == 'Known title'
