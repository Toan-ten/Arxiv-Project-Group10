from __future__ import annotations

"""Vùng tác giả có ranh giới năm và title sách Harvard có nhóm nguyên vẹn."""
import pytest
from src.m2.bbl_thebibliography import parse_bibitems, parse_bbl

@pytest.mark.parametrize('prefix,expected',[
    ('Gad R. M.', ['Gad R. M.']),
    ('Kitamura S.', ['Kitamura S.']),
    (r'Berre I, Boon WM, Flemisch B, et~al', ['Berre I','Boon WM','Flemisch B']),
])
def test_names_before_year_without_a_title_boundary(prefix,expected):
    entry=parse_bibitems(r'\bibitem{k}'+prefix+' (2021) Unbounded title. Venue 3:19.')[0]
    assert entry['authors']==expected
    assert entry['title'] is None


def test_unknown_name_or_venue_prefix_is_not_assumed_author():
    entry=parse_bibitems(r'\bibitem{k}Scientific Information (2021) 19.')[0]
    assert entry['authors'] is None

@pytest.mark.parametrize('title',['Basic Algebra I','Linear Algebra','The Theory of Relativity'])
def test_harvard_book_title_has_one_balanced_display_group(title):
    raw=(r'\begin{thebibliography}{1}\harvarditem{Author}{1985}{k}'
        r'Author. 1985.\newblock {\em '+title+r'}.\newblock Publisher.\end{thebibliography}')
    assert parse_bbl(raw,enriched=True)[0]['title']==title


@pytest.mark.parametrize('author',[r'\textsc{Dalalyan, A.}',r'Fornari, W., Ardekani, M., and Brandt, L.',r'Author, A.'])
def test_natexlab_inside_parenthesized_author_year_has_a_field_boundary(author):
    raw=r"\begin{thebibliography}{1}\bibitem{k}"+author+r" (2018{\natexlab{a}}).\newblock Actual article title.\newblock Journal.\end{thebibliography}"
    entry=parse_bbl(raw,enriched=True)[0]
    assert entry['authors']
    assert 'natexlab' not in str(entry['authors'])
    assert entry['title']=='Actual article title'
    assert entry['year']==2018


@pytest.mark.parametrize('title', ['Algebraic and Geometric Structures in Special Relativity', '{Relative binary and ternary velocities}', 'Using Large Language Models to Simulate Multiple Humans'])
def test_harvard_chapter_title_ends_before_explicit_container(title):
    raw = r'\begin{thebibliography}{1}\harvarditem{Author}{2006}{k}Author. 2006.\newblock ' + title + r'. In {\em A Container}.\newblock Publisher.\end{thebibliography}'
    assert parse_bbl(raw,enriched=True)[0]['title'] == title.strip('{}')
