from __future__ import annotations

"""Khóa setup tĩnh thật và ranh giới từ chối cấu trúc động của MS3."""
import hashlib
import json
from pathlib import Path

import pytest

from src.m2.bbl_thebibliography import parse_bbl
from src.m2.latex import ParseError

ROOT = Path(__file__).parent.parent / 'fixtures/m2_bibliography/ms3'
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

from .helpers import rendered, biber
import pytest
from src.m2.bbl_thebibliography import parse_bbl
from src.m2.latex import ParseError

def test_link_guard_newcommand_has_no_trailing_backslash():
    setup = (r'\ifx\href\sentinel\newcommand{\href}[2]{#2}\fi'
             r'\ifx\arxivref\sentinel\newcommand{\arxivref}[2]{\href{http://arxiv.org/abs/#1}{#2}}\fi'
             r'\ifx\doiref\sentinel\newcommand{\doiref}[2]{\href{http://dx.doi.org/#1}{#2}}\fi'
             r'\parskip 0pt\normalsize')
    assert parse_bbl(rendered(r'\bibitem{k}A.\newblock Title.', setup))[0]['title'] == 'Title'
    with pytest.raises(ParseError):
        parse_bbl(rendered(r'\bibitem{k}A.', setup.replace('{#2}', r'{\bibitem{hidden}}', 1)))


def test_literal_natbib_numbering_group_requires_both_boundaries():
    text = (r'\begingroup\makeatletter\NAT@force@numbers\makeatother' +
            rendered(r'\bibitem{k}A.\newblock Title.') + r'\endgroup')
    assert parse_bbl(text)[0]['key'] == 'k'
    with pytest.raises(ParseError):
        parse_bbl(text.removesuffix(r'\endgroup'))


def test_bysame_uses_immediate_complete_predecessor_and_keeps_raw():
    setup = (r'\ifx\undefined\bysame\newcommand{\bysame}'
             r'{\hskip.3em \leavevmode\rule[.5ex]{3em}{.3pt}\hskip0.5em}\fi')
    text = rendered(r'\bibitem{a}A. Doe.\newblock First.'
                    r'\bibitem{b}\bysame.\newblock Second.', setup)
    entries = parse_bbl(text, enriched=True)
    assert entries[1]['authors'] == ['A. Doe']
    assert entries[1]['raw'].startswith(r'\bysame')
    assert entries[1]['field_evidence']['authors']['source']['previous_key'] == 'a'
    assert parse_bbl(rendered(r'\bibitem{b}\bysame.\newblock Second.'), enriched=True)[0]['authors'] is None
    missing = parse_bbl(rendered(r'\bibitem{a}No author evidence.'
                                 r'\bibitem{b}\bysame.\newblock Second.'), enriched=True)
    assert missing[1]['authors'] is None


def test_bibitem_declaration_accepts_balanced_optional_label():
    text = rendered(r'\bibitemdeclare{article}{k}\bibitem[A{B}]{k}A.\newblock Title.')
    assert parse_bbl(text)[0]['key'] == 'k'
    with pytest.raises(ParseError, match='declaration'):
        parse_bbl(text.replace('{article}{k}', '{article}{different}'))


def test_unused_display_helper_can_be_skipped_but_live_or_structural_cannot():
    setup = r'\def\lfhook#1{\setbox0=\hbox{#1}}'
    assert parse_bbl(rendered(r'\bibitem{k}A.\newblock Title.', setup))[0]['title'] == 'Title'
    with pytest.raises(ParseError):
        parse_bbl(rendered(r'\bibitem{k}\lfhook{A}.\newblock Title.', setup))
    with pytest.raises(ParseError):
        parse_bbl(rendered(r'\bibitem{k}A.', setup.replace(r'\setbox0=\hbox{#1}', r'\input{file}')))


def test_empty_declaration_type_still_checks_key():
    assert parse_bbl(rendered(r'\bibitemdeclare{}{k}\bibitem{k}A.'))[0]['key'] == 'k'


def test_static_springer_url_fallbacks_keep_existing_display_forms():
    for setup in (r'\ifx\burl\undefined\def\burl#1{\textsf{#1}}\fi',
                  r'\ifx\burl\undefined\def\burl#1{\href{#1}{\textsf{URL}}}\fi',
                  r'\ifx\doiurl\undefined\def\doiurl#1{\url{https://doi.org/#1}}\fi'):
        assert parse_bbl(rendered(r'\bibitem{k}A.', setup))[0]['key'] == 'k'
    with pytest.raises(ParseError):
        parse_bbl(rendered(r'\bibitem{k}A.', r'\ifx\burl\undefined\def\burl#1{\input{#1}}\fi'))


def test_braced_mcite_alias_has_same_static_wrapper_contract():
    text = (r'\providecommand*{\mcitethebibliography}{\thebibliography}'
            r'\csname @ifundefined\endcsname{endmcitethebibliography}'
            r'{\let\endmcitethebibliography\endthebibliography}{}'
            r'\begin{mcitethebibliography}{1}'
            r'\providecommand*{\mciteSetBstMaxWidthForm}[2]{}'
            r'\mciteSetBstMaxWidthForm{subitem}{(\emph{\alph{mcitesubitemcount}})}'
            r'\bibitem{k}A.\end{mcitethebibliography}')
    assert parse_bbl(text)[0]['key'] == 'k'
    with pytest.raises(ParseError):
        parse_bbl(text.replace(r'{\thebibliography}', r'{\input{hidden}}'))


def test_nbbststyle_only_skips_its_exact_layout_definition():
    setup = r'\providecommand{\nbbststyle}{\raggedright\small\parskip0pt}\nbbststyle'
    assert parse_bbl(rendered(r'\bibitem{k}A.', setup))[0]['key'] == 'k'
    with pytest.raises(ParseError):
        parse_bbl(rendered(r'\bibitem{k}A.', setup.replace(r'\small', r'\input{file}')))
    with pytest.raises(ParseError):
        parse_bbl(rendered(r'\bibitem{k}A.', r'\nbbststyle'))


def test_springer_safehref_display_is_exact_and_never_executes():
    setup = (r'\def\safeHref#1#2#3{\in@{http}{#2}\ifin@\href{#2}{#3}\else\href{#1#2}{#3}\fi}'
             r'\ifx\adsurl\undefined\def\adsurl#1{\safeHref{https://example.org/}{#1}{ADS}}\fi')
    assert parse_bbl(rendered(r'\bibitem{k}A.', setup))[0]['key'] == 'k'
    with pytest.raises(ParseError):
        parse_bbl(rendered(r'\bibitem{k}A.', setup.replace(r'\href{#1#2}{#3}', r'\input{#1#2}')))


def test_removefirstdot_and_empty_endbibitem_are_bounded():
    setup = r'\def\removefirstdot#1{\if.#1{}\else#1\fi}\def\endbibitem {}'
    assert parse_bbl(rendered(r'\bibitem{k}A.', setup))[0]['key'] == 'k'
    with pytest.raises(ParseError):
        parse_bbl(rendered(r'\bibitem{k}A.', setup.replace(r'\else#1', r'\else\input{#1}')))


def test_bysame_ams_punctuation_variant_is_layout_only():
    setup = r'\ifx\undefined\bysame\newcommand{\bysame}{\leavevmode\hbox to3em{\hrulefill}\,}\fi'
    assert parse_bbl(rendered(r'\bibitem{k}A.', setup))[0]['key'] == 'k'


def test_bbl_with_only_bibtex_records_uses_existing_labelled_reader():
    entry = parse_bbl('@article{k,title={A title},author={Doe, Jane},year={2020}}', enriched=True)[0]
    assert (entry['key'], entry['title'], entry['year'], entry['entry_type']) == ('k', 'A title', 2020, 'article')
    with pytest.raises(ParseError, match='content after'):
        parse_bbl('@article{k,title={A title}}' + r'\input{file}')


def test_unwrapped_amsrefs_data_still_validates_whole_input():
    text = r'\bib{k}{article}{author={Doe, Jane},author={Roe, John},title={A title},date={2020}}'
    entry = parse_bbl(text, enriched=True)[0]
    assert entry['authors'] == ['Doe, Jane', 'Roe, John']
    assert entry['title'] == 'A title' and entry['year'] == 2020
    assert entry['raw'] == text
    with pytest.raises(ParseError):
        parse_bbl(text + r'\input{file}')


def test_raw_bibtex_preamble_cannot_hide_structural_content():
    with pytest.raises(ParseError, match='Structural'):
        parse_bbl('@preamble{' + r'\bibitem{hidden}Lost' + '}\n@article{k,title={Keep}}')
