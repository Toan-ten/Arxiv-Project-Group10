from __future__ import annotations

"""Định dạng title ngoài toán và ký hiệu có nội dung."""
import pytest
from src.m2.bbl_fields import title_plain

@pytest.mark.parametrize('raw,expected',[
    (r'\enquote{Known \emph{title}}','Known title'),
    (r'\BIBforeignlanguage{en}{Neural-{Based} {Predictive} {Control}}','Neural-Based Predictive Control'),
    (r'\color{blue}Review: Time-dependent density-functional theory','Review: Time-dependent density-functional theory'),
    (r'Differential cryptanalysis of \uppercase{D}\uppercase{E}\uppercase{S}-like cryptosystems','Differential cryptanalysis of DES-like cryptosystems'),
    (r'Safe \href{https://example.org}{linked title}','Safe linked title'),
    (r'IMF B\textsubscript{y} conditions','IMF B$_{y}$ conditions'),
    (r'Nickelate \ce{La2NiO4}',r'Nickelate $\ce{La2NiO4}$'),
    (r'\mathcal{A} title',r'$\mathcal{A}$ title'),
    (r'100\% \textdegree C', '100% °C'),
])
def test_bounded_title_formatting(raw,expected):
    assert title_plain(raw)==expected


def test_unknown_title_macro_keeps_groups():
    assert title_plain(r'\Unknown{Li}')==r'\Unknown{Li}'


def test_bounded_raisebox_does_not_drop_visible_text():
    assert title_plain(r'4 kpc <\raisebox{-0.5ex}~R')=='4 kpc < R'
    assert title_plain(r'A \raisebox{1pt}{B}')=='A B'


def test_literal_roman_title_number():
    assert title_plain(r'Series, \uppercase\expandafter{\romannumeral 1}')=='Series, I'
    assert title_plain(r'\uppercase\expandafter{\romannumeral\number}')==r'\uppercase\expandafter{\romannumeral\number}'



def test_math_text_and_uppercase_do_not_rename_semantic_commands():
    assert title_plain(r'A $\text{mass gap}$ title')==r'A $\text{mass gap}$ title'
    assert title_plain(r'\uppercase{A $\alpha$ title}')==r'A $\alpha$ TITLE'



def test_cleanup_never_glues_unknown_control_word_to_new_display_text():
    assert title_plain(r'\urlprefix\url{https://example.org}') is None
    assert title_plain(r'\Unknown\textit{Li}') is None
    assert title_plain(r'\Unknown{Li}')==r'\Unknown{Li}'



def test_literal_title_spacing_preserves_word_boundary_and_math():
    assert title_plain(r'200\hspace{0.167em}$\mu$s')==r'200 $\mu$s'
    assert title_plain(r'A\hspace{0pt}B')=='AB'
    assert title_plain(r'A\hspace{\unknown}B')==r'A\hspace{\unknown}B'


@pytest.mark.parametrize('glyph,expected',[(r'\textasciitilde','~'),(r'\textdegree','°'),(r'\textless','<')])
def test_raisebox_single_known_glyph_is_not_reparsed_as_layout(glyph,expected):
    assert title_plain(r'A \raisebox{-0.5ex}'+glyph+' B')=='A '+expected+'B'
