from __future__ import annotations

"""Dấu TeX trong tên tác giả có nhãn, không đổi bộ đọc .bib."""
import pytest
from src.m2.bbl_thebibliography import parse_bbl
from src.m2.bibliography import parse_bibtex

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


@pytest.mark.parametrize('source', [
    r'\ifmmode\check{Z}\else\v{Z}\fi{}nidari\ifmmode\check{c}\else\v{c}\fi{}',
    r'\v{Z}nidari\v{c}',
    r'\ifmmode\check{Z}\else\v{Z}\fi{}nidari\v{c}',
])
def test_labelled_name_selects_only_bounded_text_mode_branch(source):
    raw = r'\begin{thebibliography}{1}\bibitem{k}\bibinfo{author}{\bibfnamefont{M.}~\bibnamefont{' + source + r'}}\end{thebibliography}'
    assert parse_bbl(raw,enriched=True)[0]['authors'] == ['M. Žnidarič']


def test_unknown_author_conditional_remains_missing():
    raw = r'\begin{thebibliography}{1}\bibitem{k}\bibinfo{author}{\ifx\A\B First\else Second\fi}\end{thebibliography}'
    assert parse_bbl(raw,enriched=True)[0]['authors'] is None


"""Đọc trường APA tường minh, giữ dấu lược danh sách tên."""
import pytest
from src.m2.bbl_thebibliography import parse_bibitems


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
