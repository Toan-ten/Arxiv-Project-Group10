"""Ngoại lệ chuẩn hóa .bib chỉ lấy đối số từ nguồn nguyên vẹn."""
import pytest

from src.m2.bibliography import native_title_plain, parse_bibtex, plain, title_plain


@pytest.mark.parametrize('source', [
    r'Ab Initio Description of the Exotic Unbound $^7\mathrm{He}$ Nucleus',
    r'Surface and bulk transitions in three-dimensional $\mathrm{O}(n)$ models',
    r'On Nodal Sets and Nodal Domains on $\mathbb{S}^2$ and $\mathbb{R}^2$',
    r'{Discovery of a \raisebox{-0.5ex}\textasciitilde5 Day Characteristic Timescale}',
    r'{\bf An explicitly formatted title}',
])
def test_native_title_uses_source_groups_and_same_reader_as_bbl(source):
    entry = parse_bibtex('@article{k,title={' + source + '},year={2013}}')[0]
    assert entry['title'] == title_plain(source)
    assert entry['fields']['title'] == source
    assert entry['year'] == 2013
    assert 'mathbbS' not in entry['title'] and 'mathrmHe' not in entry['title']


@pytest.mark.parametrize('source', [
    r'An {Ordinary} Title', r"F. Igl{\'o}i",
    r'An unknown \Custom{symbol}', r'$\alpha + {x}$ theory',
    r'An \emph{ordinary} title',
])
def test_native_titles_outside_approved_exception_are_unchanged(source):
    assert native_title_plain(source) == plain(source)


def test_malformed_source_control_word_is_never_split_to_invent_a_glyph():
    source = r'421\raisebox{-0.5ex}\textasciitildes transient'
    assert native_title_plain(source) == r'421\textasciitildes transient'
