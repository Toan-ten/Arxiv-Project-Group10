"""Dấu TeX trong tên tác giả có nhãn, không đổi bộ đọc .bib."""
import pytest
from src.m2.bibliography import parse_bbl, parse_bibtex

@pytest.mark.parametrize("source,expected", [
    (r"Igl{\'o}i", "Iglói"), (r"Lajk\'o", "Lajkó"),
    (r'M{\"u}ller', "Müller"), (r"Kov\'acs", "Kovács"),
    (r"Dvo{\v r}{\'a}k", "Dvořák"), (r"Fran{\c c}ois", "François"),
    (r"{\L}ukasz", "Łukasz"), (r"Garc{\'\i}a", "García"),
])
def test_labelled_accented_names(source, expected):
    raw = (r"\begin{thebibliography}{1}\bibitem{k}"
           + r"\bibinfo{author}{\bibfnamefont{F.}~\bibnamefont{" + source
           + r"}}\bibinfo{title}{Known title}\end{thebibliography}")
    entry = parse_bbl(raw, enriched=True)[0]
    assert entry["authors"] == ["F. " + expected]
    assert source in entry["raw"]


def test_unknown_author_macro_is_not_invented():
    entry = parse_bbl(r"\begin{thebibliography}{1}\bibitem{k}"
        r"\bibinfo{author}{\unknown{Person}}\end{thebibliography}", enriched=True)[0]
    assert entry["authors"] is None


def test_native_bibtex_accent_normalization_unchanged():
    entry = parse_bibtex(r"@article{k, author={F. Igl{\'o}i}, title={T}}")[0]
    assert entry["authors"] == [r"F. Igl\'oi"]


@pytest.mark.parametrize('source,expected', [
    (r'Holger~Bock \surnamestart Axelsen\surnameend', 'Holger Bock Axelsen'),
    (r'Robert \surnamestart Gl{\"u}ck\surnameend', 'Robert Glück'),
    (r'Tetsuo \surnamestart Yokoyama\surnameend', 'Tetsuo Yokoyama'),
])
def test_paired_surname_presentation_markers(source, expected):
    raw = r"\begin{thebibliography}{1}\bibitem{k}\bibinfo{author}{"+source+r"}\end{thebibliography}"
    assert parse_bbl(raw,enriched=True)[0]['authors']==[expected]


def test_unpaired_surname_marker_is_not_dropped():
    raw=r"\begin{thebibliography}{1}\bibitem{k}\bibinfo{author}{A. \surnamestart Author}\end{thebibliography}"
    assert parse_bbl(raw,enriched=True)[0]['authors'] is None
