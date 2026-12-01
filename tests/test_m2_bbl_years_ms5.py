"""Không nhận số trang của journal macro làm năm; năm khoảng để trống."""
from src.m2.bibliography import parse_bibitems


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
