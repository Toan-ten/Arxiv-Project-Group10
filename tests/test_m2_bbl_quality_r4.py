"""Fixture tối thiểu tự viết cho các nhóm lỗi BBL, không dùng TeX runtime."""
import hashlib

import pytest

from src.m2.bibliography import parse_bbl
from src.m2.latex import ParseError


def rendered(body, setup=''):
    return setup + r'\begin{thebibliography}{1}' + body + r'\end{thebibliography}'


@pytest.mark.parametrize('encoding,name', [('utf-8', 'André'), ('cp1252', 'André'), ('latin-1', 'André')])
def test_clean_byte_decoding_keeps_source_provenance(encoding, name):
    raw = rendered(r'\bibitem{k}' + name + r'.\newblock A title.').encode(encoding)
    entry = parse_bbl(raw, enriched=True)[0]
    assert entry['authors'] is None
    assert entry['field_evidence']['authors']['rejected_value'] == [name]
    assert entry['field_evidence']['authors']['suppressed'] == 'holdout_precision_below_0.95'
    assert not entry['field_evidence']['authors']['complete']
    assert entry['source_provenance']['sha256'] == hashlib.sha256(raw).hexdigest()
    assert entry['source_provenance']['encoding'] == ('utf-8' if encoding == 'utf-8' else 'cp1252')


@pytest.mark.parametrize('data', [b'bad\x00', b'bad\x81', b'bad\x1b'])
def test_undecodable_or_control_bytes_rejected(data):
    with pytest.raises(ParseError, match='encoding'):
        parse_bbl(data)


def test_link_guard_newcommand_has_no_trailing_backslash():
    setup = (r'\ifx\href\sentinel\newcommand{\href}[2]{#2}\fi'
             r'\ifx\arxivref\sentinel\newcommand{\arxivref}[2]{\href{http://arxiv.org/abs/#1}{#2}}\fi'
             r'\ifx\doiref\sentinel\newcommand{\doiref}[2]{\href{http://dx.doi.org/#1}{#2}}\fi'
             r'\parskip 0pt\normalsize')
    assert parse_bbl(rendered(r'\bibitem{k}A.\newblock Title.', setup))[0]['title'] == 'Title'
    with pytest.raises(ParseError):
        parse_bbl(rendered(r'\bibitem{k}A.', setup.replace('{#2}', r'{\bibitem{hidden}}', 1)))


def test_biber_annotation_is_retained_as_opaque_auxiliary():
    text = (r'\refsection{0}\datalist[entry]{none}\entry{k}{article}{}'
            r'\field{title}{Title}\annotation{item}{author}{default}{1}{}{0}{highlight}'
            r'\endentry\enddatalist\endrefsection')
    entry = parse_bbl(text)[0]
    assert entry['title'] == 'Title'
    assert entry['biblatex_metadata']['auxiliary'][0] == {
        'kind': 'annotation', 'arguments': ['item', 'author', 'default', '1', '', '0', 'highlight']}


def test_literal_natbib_numbering_group_requires_both_boundaries():
    text = (r'\begingroup\makeatletter\NAT@force@numbers\makeatother' +
            rendered(r'\bibitem{k}A.\newblock Title.') + r'\endgroup')
    assert parse_bbl(text)[0]['key'] == 'k'
    with pytest.raises(ParseError):
        parse_bbl(text.removesuffix(r'\endgroup'))


def biber(entries, section='0', tail=''):
    return (r'\refsection{' + section + r'}\datalist[entry]{none}' + entries +
            r'\enddatalist' + tail + r'\endrefsection')


def test_biber_star_suffix_is_literal_and_duplicates_still_fail():
    entries = r'\entry{k*1}{article}{}\field{title}{Title}\endentry'
    assert parse_bbl(biber(entries))[0]['key'] == 'k*1'
    with pytest.raises(ParseError, match='identity'):
        parse_bbl(biber(entries + entries))
    with pytest.raises(ParseError, match='identity'):
        parse_bbl(biber(entries.replace('k*1', '*')))


def test_biber_non_global_scope_is_preserved():
    text = biber(r'\entry{k}{article}{}\endentry', '2')
    with pytest.raises(ParseError, match='global refsection'):
        parse_bbl(text)
    entry = parse_bbl(text, allow_missing_global=True)[0]
    assert entry['biblatex_metadata']['refsection_id'] == '2'


def test_biber_missing_family_leaves_whole_author_list_null():
    entry = parse_bbl(biber(r'\entry{k}{article}{}'
        r'\name{author}{1}{}{{{hash=x}{given={Unknown}}}}\endentry'), enriched=True)[0]
    assert entry['authors'] is None
    assert not entry['field_evidence']['authors']['complete']
    assert 'given={Unknown}' in entry['biblatex_metadata']['auxiliary'][0]['raw']


def test_keyalias_evidence_is_scoped_and_validated():
    entry = parse_bbl(biber(r'\entry{k}{article}{}\endentry', tail=r'\keyalias{alternate}{k}'))[0]
    assert entry['key'] == 'k'
    assert entry['biblatex_metadata']['key_aliases'] == ['alternate']
    with pytest.raises(ParseError, match='keyalias'):
        parse_bbl(biber(r'\entry{k}{article}{}\endentry', tail=r'\keyalias{alternate}{missing}'))
    with pytest.raises(ParseError, match='keyalias'):
        parse_bbl(biber(r'\entry{k}{article}{}\endentry', tail=r'\keyalias{a}{b}\keyalias{b}{a}'))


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


def test_header_tail_accepts_only_validated_preamble():
    header = (r"\begingroup\makeatletter\@ifundefined{ver@biblatex.sty}"
              r"{\@latex@error{Missing 'biblatex' package}"
              r"{The bibliography requires the 'biblatex' package.}\aftergroup\endinput}{}\endgroup")
    tail = biber(r'\entry{k}{article}{}\endentry')
    assert parse_bbl(header + r'\preamble{\providecommand{\noopsort}[1]{}}' + tail)[0]['key'] == 'k'
    with pytest.raises(ParseError):
        parse_bbl(header + r'\preamble{\input{file}}' + tail)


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


@pytest.mark.parametrize('payload', [r'\providecommand{\hidden}{\bibitem{x}Lost}', r'\providecommand{\hidden}{\input{file}}'])
def test_biber_preamble_cannot_hide_structural_content(payload):
    text = biber(r'\preamble{' + payload + r'}\entry{k}{article}{}\endentry')
    with pytest.raises(ParseError, match='Structural'):
        parse_bbl(text)


def test_raw_bibtex_preamble_cannot_hide_structural_content():
    with pytest.raises(ParseError, match='Structural'):
        parse_bbl('@preamble{' + r'\bibitem{hidden}Lost' + '}\n@article{k,title={Keep}}')
