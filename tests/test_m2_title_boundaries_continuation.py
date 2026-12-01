"""Ranh giới title đã đối chiếu BBL khi S2 gợi ý gán sai trường."""
import pytest
from src.m2.bibliography import parse_bibitems


@pytest.mark.parametrize('source,title', [
    (r'Barp, A., Simon-Gabriel, C.J., Girolami, M., Mackey, L.: Targeted separation and convergence with kernel discrepancies.\newblock arXiv preprint arXiv:2209.12835 (2022)', 'Targeted separation and convergence with kernel discrepancies'),
    (r'A.~Eichhorn and A.~Held, \href{http://dx.doi.org/10.1007/test}{``Black holes in asymptotically safe gravity and beyond,\'\'} in {\em Regular Black Holes}, C. Bambi, ed., pp.~131--183.\newblock Springer Nature Singapore, Singapore, 12, 2023.'.replace(r"\'", "'"), 'Black holes in asymptotically safe gravity and beyond'),
    (r'A.~Author and C.~Writer, {\em {Testing gravity with Inspirals}}, \href{http://dx.doi.org/10.1007/test}{pp.~275--359}.\newblock Springer Nature Singapore, Singapore, 1, 2024.', 'Testing gravity with Inspirals'),
])
def test_title_before_newblock_venue(source,title):
    e = parse_bibitems(r'\bibitem{k}' + source, enriched=True)[0]
    assert e['title'] == title
    assert e['authors']


def test_colon_in_an_arbitrary_prefix_does_not_create_a_title():
    e = parse_bibitems(r'\bibitem{k}Warning: Some unverified text.\newblock arXiv:2209.12835 (2022)', enriched=True)[0]
    assert e['title'] is None
