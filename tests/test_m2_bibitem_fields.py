"""Kiểm tra ranh giới trường hiển thị, số định danh và toán trong title."""
import pytest

from src.m2.bibliography import parse_bbl, parse_bibitems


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
