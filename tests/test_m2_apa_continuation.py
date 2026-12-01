"""Đọc trường APA tường minh, giữ dấu lược danh sách tên."""
import pytest
from src.m2.bibliography import parse_bibitems


@pytest.mark.parametrize('source,names,truncated', [
    (r'Kassel, J\BPBI A.', ['Kassel, J.A.'], False),
    (r"Cabanac, G. , Labb{\'e}, C. \BCBL {}\ \BBA {} Magazinov, A.", ['Cabanac, G.', 'Labbé, C.', 'Magazinov, A.'], False),
    (r'Klein~Tank, A\BPBI M\BPBI G. , Gocheva, A. \BDBL {}Petrovic, P.', ['Klein Tank, A.M.G.', 'Gocheva, A.', 'Petrovic, P.'], True),
])
def test_apa_author_environment(source,names,truncated):
    raw = r'\APACinsertmetastar{k}\begin{APACrefauthors}' + source + r'\end{APACrefauthors}\newblock\APACrefYear{2017}.\newblock\APACrefbtitle{A recorded book}{A recorded book}.'
    e = parse_bibitems(r'\bibitem{k}' + raw, enriched=True)[0]
    assert e['title'] == 'A recorded book'
    assert e['authors'] is None
    assert e['field_evidence']['authors']['rejected_value'] == names
    assert e['field_evidence']['authors']['suppressed'] == 'holdout_precision_below_0.95'
    assert e['year'] == 2017
    assert not e['field_evidence']['authors']['complete']
    assert e['authors_truncated'] is truncated


def test_unknown_apa_name_command_remains_missing():
    e = parse_bibitems(r'\bibitem{k}\APACinsertmetastar{k}\begin{APACrefauthors}\Unknown{Author}, A.\end{APACrefauthors}', enriched=True)[0]
    assert e['authors'] is None


def test_single_compact_initials_before_year():
    e = parse_bibitems(r'\bibitem{k}Gringarten AC (1978) Unbounded text.', enriched=True)[0]
    assert e['authors'] is None
    assert e['field_evidence']['authors']['rejected_value'] == ['Gringarten AC']
    assert e['field_evidence']['authors']['suppressed'] == 'holdout_precision_below_0.95'
    assert e['title'] is None


@pytest.mark.parametrize('source,names', [
    (r'Baker, F\BPBI B. \BCBT {}\ \BBA {} Kim, S\BHBI H.', ['Baker, F.B.', 'Kim, S.-H.']),
    (r'{R Core Team}.', ['R Core Team']),
    (r'Klopp, E. \BCBT {}\ \BBA {} Kl{\"o}{\ss}ner, S.', ['Klopp, E.', 'Klößner, S.']),
])
def test_apa_joiners_hyphenated_initials_and_explicit_corporate_group(source,names):
    raw = r'\bibitem{k}\APACinsertmetastar{k}\begin{APACrefauthors}' + source + r'\end{APACrefauthors}'
    e = parse_bibitems(raw, enriched=True)[0]
    assert e['authors'] is None
    assert e['field_evidence']['authors']['rejected_value'] == names
    assert e['field_evidence']['authors']['suppressed'] == 'holdout_precision_below_0.95'
