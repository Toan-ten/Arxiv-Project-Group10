from __future__ import annotations

"""Các ranh giới title/type mới và trường hợp phải để trống."""
import pytest

from src.m2.bbl_thebibliography import parse_bbl


def read(raw):
    return parse_bbl(r'\begin{thebibliography}{1}\bibitem{k}' + raw +
                     r'\end{thebibliography}', enriched=True)[0]


def test_unqualified_enquote_rules_remain_disabled():
    entry = read(r'A.~Doe, \enquote{{A title}}, \emph{A venue} (2024).')
    assert entry['title'] is None
    assert entry['authors'] is None


def test_ams_emphasis_requires_entire_name_prefix():
    entry = read(r'A.~Doe and B.~Roe, \emph{A title}, Venue (2024).')
    assert entry['title'] == 'A title'
    assert entry['authors'] == ['A. Doe', 'B. Roe']
    assert entry['field_evidence']['authors']['method'] == 'authors_ams_prefix'
    assert read(r'Context with 2024, \emph{A venue}, 3 (2024).')['title'] is None
    assert read(r'A.~Doe \emph{et~al.}, ``A title,'' Venue (2024).')['title'] is None


@pytest.mark.parametrize('raw', [r'\bibinfo{author}{A. Doe}, \bibinfo{journal}{A venue} (2024).',
                                  r'\bibinfo{journal}{Another venue}, 2024.'])
def test_article_type_only_from_explicit_journal_label(raw):
    entry = read(raw)
    assert entry['entry_type'] == 'article'
    assert entry['title'] is None
    assert entry['field_evidence']['entry_type']['method'] == 'type_bibinfo_journal'


@pytest.mark.parametrize('raw', [r'A. Doe, Proc. of Something (2024).',
                                  r'A. Doe, \bibinfo{booktitle}{A collection}, 2024.',
                                  r'A. Doe, \bibinfo{eprint}{1234.56789}, 2024.'])
def test_unevaluated_type_patterns_abstain(raw):
    assert read(raw)['entry_type'] == 'misc'


def test_new_fields_do_not_merge_previously_distinct_success_keys():
    from src.m2.bibliography import unify
    first = read(r'A.~Doe, \emph{A title}, Venue (2020).')
    later = read(r'A.~Doe, \emph{A title}, Venue (2021).')
    later['key'] = 'later'
    rows, aliases, _ = unify('2501.00001', {1: [first], 2: [later]})
    assert [r['citation_key'] for r in rows] == ['k', 'later']
    assert aliases == {1: {'k': 'k'}, 2: {'later': 'later'}}
    assert all(r['title'] == 'A title' and r['authors'] == ['A. Doe'] for r in rows)
    assert all('_identity_fields' not in r for r in rows)
    # Cùng raw vẫn ghép như trước khi thêm title/authors.
    same = dict(first, key='renamed')
    rows, aliases, _ = unify('2501.00001', {1: [first], 2: [same]})
    assert len(rows) == 1 and aliases[2] == {'renamed': 'k'}


"""Ứng viên R6 phải có ranh giới nguồn và gate đo độc lập."""
import pytest

from src.m2.bbl_fields import _r6_candidate_fields, _rendered_people


@pytest.mark.parametrize('text,names', [
    ('A. Doe and B. Roe,', ['A. Doe', 'B. Roe']),
    ('Doe, A., Roe, B.', ['Doe, A.', 'Roe, B']),
    ('Jane Doe, Bob Roe and Charles Smith.', ['Jane Doe', 'Bob Roe', 'Charles Smith']),
])
def test_people_reader_consumes_whole_prefix(text, names):
    parsed, cut = _rendered_people(text)
    # Dấu chấm cuối không đổi danh tính tên.
    assert [name.rstrip('.') for name in parsed] == [name.rstrip('.') for name in names]
    assert not cut


@pytest.mark.parametrize('text', ['Venue 42 (2024)', r'A. Doe \unknown{x}', 'A. Doe, A title, Venue (2024)'])
def test_people_reader_rejects_non_person_residue(text):
    assert _rendered_people(text)[0] is None


def test_enquote_and_lncs_candidates_require_person_boundary():
    fields = _r6_candidate_fields(r'A. Doe, \enquote{A study of widgets}, \emph{Venue} (2024).')
    assert fields['title'][:2] == ('A study of widgets', 'title_enquote')
    assert fields['authors'][0] == ['A. Doe']
    fields = _r6_candidate_fields(r'Doe, A.: A study of widgets. Venue 42 (2024).')
    assert fields['title'][:2] == ('A study of widgets', 'title_lncs_colon')
    assert _r6_candidate_fields(r'Unstructured: \enquote{Title}, Venue (2024).') == {}


def test_acm_book_and_structural_type_candidates():
    fields = _r6_candidate_fields(r'\bibinfo{booktitle}{A book}\bibinfo{publisher}{Publisher}')
    assert fields['title'][0] == 'A book'
    assert fields['entry_type'][:2] == ('book', 'type_booktitle_publisher')
    assert _r6_candidate_fields(r'\bibinfo{booktitle}{A collection}') == {}
    fields = _r6_candidate_fields(r'\bibinfo{title}{Chapter}\bibinfo{booktitle}{Proceedings of a conference}\bibinfo{publisher}{Publisher}')
    assert fields['entry_type'][0] == 'inproceedings'
    assert _r6_candidate_fields(r'\bibinfo{school}{University} Ph.D. thesis')['entry_type'][0] == 'phdthesis'
    assert _r6_candidate_fields(r'\bibinfo{eprint}{1234.56789}')['entry_type'][0] == 'unpublished'
    assert 'entry_type' not in _r6_candidate_fields(r'\bibinfo{eprint}{1234.56789}\bibinfo{journal}{Venue}')


def test_suppression_retains_value_source_and_legacy_identity(monkeypatch):
    from src.m2 import bbl_fields as bbl_formats
    from src.m2.bbl_thebibliography import parse_bbl
    from src.m2.bibliography import unify
    source = (r'\begin{thebibliography}{1}\bibitem{k}Jane Doe.'
              r'\newblock A title with enough words.\newblock Venue (2024).'
              r'\end{thebibliography}')
    monkeypatch.setattr(bbl_formats, 'R6_ENABLED_METHODS', frozenset())
    monkeypatch.setattr(bbl_formats, 'R6_SUPPRESSED_METHODS', frozenset())
    original = parse_bbl(source, enriched=True)[0]
    monkeypatch.setattr(bbl_formats, 'R6_SUPPRESSED_METHODS', frozenset({('authors', 'rendered_newblock')}))
    entry = parse_bbl(source, enriched=True)[0]
    assert entry['authors'] is None
    assert entry['field_evidence']['authors']['value'] is None
    assert entry['field_evidence']['authors']['rejected_value'] == original['authors']
    assert entry['field_evidence']['authors']['source'] == original['field_evidence']['authors']['source']
    assert not entry['field_evidence']['authors']['complete']
    assert entry['_identity_fields']['authors'] == original['authors']
    assert entry['raw'] == original['raw']
    same = dict(entry, key='renamed')
    _, aliases, _ = unify('2501.00001', {1: [entry], 2: [same]})
    assert aliases == {1: {'k': 'k'}, 2: {'renamed': 'k'}}


def test_candidate_cannot_fill_without_explicit_gate(monkeypatch):
    from src.m2 import bbl_fields as bbl_formats
    from src.m2.bbl_thebibliography import parse_bbl
    source = (r'\begin{thebibliography}{1}\bibitem{k}A. Doe, '
              r'\enquote{A study of widgets}, \emph{Venue} (2024).\end{thebibliography}')
    monkeypatch.setattr(bbl_formats, 'R6_ENABLED_METHODS', frozenset())
    monkeypatch.setattr(bbl_formats, 'R6_SUPPRESSED_METHODS', frozenset())
    assert parse_bbl(source, enriched=True)[0]['title'] is None
    monkeypatch.setattr(bbl_formats, 'R6_ENABLED_METHODS', frozenset({('title', 'title_enquote')}))
    entry = parse_bbl(source, enriched=True)[0]
    assert entry['title'] == 'A study of widgets'
    assert entry['field_evidence']['title']['method'] == 'title_enquote'
    assert entry['authors'] is None
    assert entry['_identity_fields']['title'] is None


def test_inverted_name_separator_is_not_part_of_family():
    assert _rendered_people('Doe, A., and Roe, B.')[0] == ['Doe, A.', 'Roe, B.']


def test_enquote_candidate_checks_link_display_as_venue():
    raw = (r'A. Doe, \enquote{A study of widgets}, '
           r'\href{https://doi.org/10.1234/example}{\emph{Venue} 42 (2024) 1}.')
    fields = _r6_candidate_fields(raw)
    assert fields['title'][0] == 'A study of widgets'
    assert fields['authors'][0] == ['A. Doe']
    assert _r6_candidate_fields(raw.replace(r'\emph{Venue}', 'unstructured prose')) == {}


def test_comma_and_is_one_natural_name_separator():
    assert _rendered_people('Jane Doe, Bob Roe, and Charles Smith.')[0] == ['Jane Doe', 'Bob Roe', 'Charles Smith']


def test_inline_bibitem_uses_gate_and_preserves_pre_enrichment_identity():
    from src.m2.bbl_thebibliography import parse_bibitems
    from src.m2.bibliography import unify
    raw = r'\bibitem{k}Alice, Bob, and Carol.\newblock A title.'
    legacy = parse_bibitems(raw)[0]
    enriched = parse_bibitems(raw, enriched=True)[0]
    assert enriched['authors'] is None
    assert enriched['field_evidence']['authors']['rejected_value'] == ['Alice', 'Bob', 'Carol']
    assert enriched['_identity_fields']['authors'] == legacy['authors']
    assert enriched['raw'] == legacy['raw']
    _, before, _ = unify('2501.00001', {1: [legacy], 2: [dict(legacy, key='later')]})
    _, after, _ = unify('2501.00001', {1: [enriched], 2: [dict(enriched, key='later')]})
    assert before == after


def test_year_removal_keeps_last_person_initial_period():
    from src.m2.bbl_thebibliography import parse_bibitems
    raw = (r'\bibitem{k}Doe, A., and Roe, B. (2024).'
           r'\newblock A title.\newblock Venue 1.')
    entry = parse_bibitems(raw, enriched=True)[0]
    assert entry['authors'] == ['Doe, A.', 'Roe, B.']
    assert entry['field_evidence']['authors']['method'] == 'authors_verified_newblock'
