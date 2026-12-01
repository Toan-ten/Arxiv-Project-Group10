"""Kiểm tra ranh giới trường hiển thị, số định danh và toán trong title."""
import pytest

from src.m2.bbl_thebibliography import parse_bbl, parse_bibitems


@pytest.mark.parametrize("quoted", ["``A title, with punctuation,''", "“A title, with punctuation,”"])
@pytest.mark.parametrize("enriched", [False, True])
def test_ieee_quote_keeps_author_and_title_evidence(quoted, enriched):
    raw = r"A.~Author, B.~Writer, and C.~Reader, " + quoted + r" \emph{A venue}, 2024."
    entry = parse_bbl(r"\begin{thebibliography}{1}\bibitem{k}" + raw
                      + r"\end{thebibliography}", enriched=enriched)[0]
    assert entry["title"] == "A title, with punctuation"
    assert entry["authors"] == ["A. Author", "B. Writer", "C. Reader"]
    assert entry["raw"] == raw
    if enriched:
        assert entry["field_evidence"]["title"]["method"] == "rendered_quote"
        assert entry["field_evidence"]["title"]["source"] == "A title, with punctuation"


@pytest.mark.parametrize("raw", [
    r"A. Author, ``Possibly a title,'' unknown tail, 2024.",
    r"``No author,'' \emph{Venue}, 2024.",
    r"A. Author, {a note with ``quoted words''}, \emph{Venue}, 2024.",
    r"A. Author, ``Unclosed quote, \emph{Venue}, 2024.",
])
def test_uncertain_quotation_does_not_supply_title(raw):
    assert parse_bibitems(r"\bibitem{k}" + raw)[0]["title"] is None


def test_ieee_truncated_list_keeps_incomplete_evidence():
    entry = parse_bbl(r"\begin{thebibliography}{1}\bibitem{k}"
                      r"A.~Author \emph{et~al.}, ``Known title,'' in \emph{Venue}, 2024."
                      r"\end{thebibliography}", enriched=True)[0]
    assert entry["title"] == "Known title"
    assert entry["field_evidence"]["authors"]["complete"] is False


@pytest.mark.parametrize("tail, expected", [
    (r"arXiv:1905.10497, 2019.", 2019),
    (r"\url{https://arxiv.org/abs/1905.10497}, 2019.", 2019),
    (r"\doi{10.2010/2011.1905}, 2019.", 2019),
    (r"Journal 8:1958--1967, 2016.", 2016),
    (r"Journal, pp. 2019, 2021.", 2021),
    (r"Journal, volume 2019, 2021.", 2021),
    (r"Journal 3 (2017) 2019.", 2017),
    (r"Journal, 2021, pp. 2008--2026.", 2021),
    (r"Journal, 2021, pages 2008–2026.", 2021),
    (r"Journal, 2021, p. 2008-2026.", 2021),
    (r"Journal, 2021, pp. 2008.", 2021),
    (r"ISBN: 978-1-2019-2008-1, ISSN 2010-2026, 2021.", 2021),
    (r"Journal vol. 2008, no. 2010, 2021.", 2021),
    (r"Journal, 2019; reprinted 2019.", 2019),
    (r"Journal, 2018; revised 2021.", 2021),
    (r"Journal, 2018; revised 2021, pp. 2008--2026.", 2021),
    (r"Journal, 2018; revised 2021, https://host/2010.", 2021),
    (r"Journal, 2018; revised 2021, accepted.", None),
    (r"Journal (2018); revised 2021.", 2018),
    (r"Journal (2018); reprinted (2018), 2021.", 2018),
    (r"arXiv:1905.10497.", None),
    (r"\doi{10.2010/2011.1905}.", None),
    (r"Journal, pp. 2019.", None),
    (r"First edition (2018), revised (2021).", None),
])
def test_year_uses_publication_context(tail, expected):
    entry = parse_bbl(r"\begin{thebibliography}{1}\bibitem{k}"
                      r"A. Author.\newblock A title about 1905.\newblock "
                      + tail + r"\end{thebibliography}", enriched=True)[0]
    assert entry["year"] == expected
    if expected:
        assert entry["field_evidence"]["year"]["method"] == "rendered_publication_year"


def test_labelled_year_overrides_unrelated_rendered_numbers():
    entry = parse_bbl(r"\begin{thebibliography}{1}\bibitem{k}"
                      r"\bibinfo{title}{A study of 1905}\bibinfo{year}{2021}"
                      r"\doi{10.2010/a}\end{thebibliography}", enriched=True)[0]
    assert entry["year"] == 2021
    assert entry["field_evidence"]["year"]["method"] == "labelled_macro"
