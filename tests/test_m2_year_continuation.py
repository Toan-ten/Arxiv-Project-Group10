"""Năm xuất bản đứng trước vùng trang đã che và suffix citation tường minh."""
import pytest
from src.m2.bibliography import parse_bbl, parse_bibitems, _rendered_year


@pytest.mark.parametrize('raw,year', [
    ('Journal. 2024:1--10.', '2024'),
    ('Publisher;2010:113--153.', '2010'),
    ('bioRxiv. 2023:2023-07.', '2023'),
    ('arXiv:1905.10497, pp. 1901--2019, 2020.', '2020'),
])
def test_year_context_uses_masked_page_spans(raw,year):
    assert _rendered_year(raw) == year


def test_apa_year_suffix_is_citation_number_not_publication_date():
    e = parse_bibitems(r'\bibitem{k}\APACinsertmetastar{k}\newblock\APACrefYearMonthDay{2024{\protect\BCnt{1}}}{}{}.', enriched=True)[0]
    assert e['year'] == 2024


def test_harvard_year_font_suffix():
    raw = r'\begin{thebibliography}{1}\harvarditem{Author}{2022{\em a}}{k}Author 2022.\newblock {\em Book}.\end{thebibliography}'
    assert parse_bbl(raw,enriched=True)[0]['year'] == 2022
