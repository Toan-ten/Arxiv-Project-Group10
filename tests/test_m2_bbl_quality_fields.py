"""Các ranh giới title/type mới và trường hợp phải để trống."""
import pytest

from src.m2.bibliography import parse_bbl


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
