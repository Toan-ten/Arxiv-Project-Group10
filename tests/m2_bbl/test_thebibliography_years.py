from __future__ import annotations

"""Không nhận số trang của journal macro làm năm; năm khoảng để trống."""
from src.m2.bbl_thebibliography import parse_bibitems


def test_aas_publication_year_before_volume_and_page():
    entry=parse_bibitems(r'\bibitem{k}Liu, L., Wu, X., Huang, G., et al.\ 2016, \mnras, 459, 1968. doi:10.1093/mnras/stw807')[0]
    assert entry['year']==2016


def test_academic_year_range_is_not_one_publication_year():
    entry=parse_bibitems(r'\bibitem{k}M. Egert and R. Haller. Lecture notes, 2023/2024.')[0]
    assert entry['year'] is None


def test_access_date_does_not_replace_edition_year():
    entry=parse_bibitems(r"\bibitem{k}Smith, J.O.; \emph{Physical Audio Signal Processing}, December 2008 Edition, online book, \url{http://example.org/book}, accessed 09/2009")[0]
    assert entry['year']==2008
    entry=parse_bibitems(r"\bibitem{k}Online resource, accessed 09/2009")[0]
    assert entry['year'] is None


"""Năm xuất bản đứng trước vùng trang đã che và suffix citation tường minh."""
import pytest
from src.m2.bbl_thebibliography import parse_bbl, parse_bibitems
from src.m2.bbl_fields import _rendered_year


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
