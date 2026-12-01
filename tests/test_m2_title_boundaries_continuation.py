"""Ranh giới title đã đối chiếu BBL khi S2 gợi ý gán sai trường."""
import pytest
from src.m2.bibliography import parse_bibitems


@pytest.mark.parametrize('source,title,has_author', [
    (r'Barp, A., Simon-Gabriel, C.J., Girolami, M., Mackey, L.: Targeted separation and convergence with kernel discrepancies.\newblock arXiv preprint arXiv:2209.12835 (2022)', 'Targeted separation and convergence with kernel discrepancies', True),
    (r'A.~Eichhorn and A.~Held, \href{http://dx.doi.org/10.1007/test}{``Black holes in asymptotically safe gravity and beyond,\'\'} in {\em Regular Black Holes}, C. Bambi, ed., pp.~131--183.\newblock Springer Nature Singapore, Singapore, 12, 2023.'.replace(r"\'", "'"), 'Black holes in asymptotically safe gravity and beyond', True),
    (r'A.~Author and C.~Writer, {\em {Testing gravity with Inspirals}}, \href{http://dx.doi.org/10.1007/test}{pp.~275--359}.\newblock Springer Nature Singapore, Singapore, 1, 2024.', 'Testing gravity with Inspirals', False),
])
def test_title_before_newblock_venue(source,title,has_author):
    e = parse_bibitems(r'\bibitem{k}' + source, enriched=True)[0]
    assert e['title'] == title
    if has_author:
        assert e['authors']
    else:
        assert e['authors'] is None
        proof = e['field_evidence']['authors']
        assert proof['rejected_value'] == ['A. Author', 'C. Writer']
        assert proof['method'] == 'rendered_newblock'
        assert proof['suppressed'] == 'holdout_precision_below_0.95'
        assert not proof['complete']


def test_colon_in_an_arbitrary_prefix_does_not_create_a_title():
    e = parse_bibitems(r'\bibitem{k}Warning: Some unverified text.\newblock arXiv:2209.12835 (2022)', enriched=True)[0]
    assert e['title'] is None


@pytest.mark.parametrize('prefix,title', [
    ('Desgagné, A. and Angers, J.-F.', 'Conflicting information'),
    ('Bhatia, K., Ma, Y.-A. and Jordan, M. I.', 'Bayesian robustness'),
    ('---', 'Trans-dimensional Markov chain Monte Carlo'),
])
def test_hyphenated_initials_and_explicit_repeated_author_boundary(prefix,title):
    raw = r'\bibitem{k}' + prefix + ' (2024) ' + title + r'.\newblock \textit{Journal}, 1--19.'
    e = parse_bibitems(raw, enriched=True)[0]
    assert e['title'] == title
    assert e['year'] == 2024
    if prefix == '---':
        assert e['authors'] is None
    else:
        assert e['authors']


@pytest.mark.parametrize('field,title', [
    ('title', 'The asymptotic theory of extreme order statistics'),
    ('title', 'Quantum Information Meets Quantum Matter'),
    ('booktitle', None),
])
def test_revtex_href_noop_is_a_complete_distinct_control_word(tmp_path,field,title):
    from src.m2.parser import parse_versions
    label = title or 'Solid State Physics'
    body = r'\bibitem{k}\bibinfo{author}{A. Author}\href@noop {} {\emph{\bibinfo{' + field + '}{' + label + r'}}} (\bibinfo{year}{2020})'
    (tmp_path/'main.tex').write_text(r'\documentclass{article}\begin{document}See \cite{k}.\bibliography{missing}\end{document}')
    (tmp_path/'main.bbl').write_text(r'\begin{thebibliography}{1}' + body + r'\end{thebibliography}')
    e = parse_bibitems(body,enriched=True)[0]
    assert e['title'] == title
    result = parse_versions('2501.00001',[(1,tmp_path)])
    assert result['versions'][0]['status'] == 'success'
    assert result['bibtex'][0]['year'] == 2020
    assert result['bibtex'][0]['title'] == title


@pytest.mark.parametrize('raw', [
    r'A. Author.\newblock A title.\newblock \href{https://example.org}\@empty [\href{https://arxiv.org/abs/0909.0856}{arXiv:0909.0856}]',
    r'A. Author.\newblock A title.\newblock \href{https://example.org}\ \Eprint{https://arxiv.org/abs/2409.11407}{arXiv:2409.11407}',
    r'\bibinfo{author}{A. Author}\href{https://example.org}{\newblock\bibinfo{title}{A title}} (\bibinfo{year}{2020})',
])
def test_optional_link_title_probe_never_parses_a_truncated_or_dynamic_link(raw):
    entry = parse_bibitems(r'\bibitem{k}' + raw,enriched=True)[0]
    assert entry['title'] == 'A title'
    assert entry['authors']
