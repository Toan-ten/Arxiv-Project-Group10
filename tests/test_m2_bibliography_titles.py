"""Chuẩn hóa title BBL giữ ký hiệu toán, bằng chứng và đường đọc BibTeX."""
import pytest

from src.m2.bibliography import parse_bbl, parse_bibitems, parse_bibtex, title_plain


@pytest.mark.parametrize("source, expected", [
    (r"\emph{A {nested} \textit{title}}", "A nested title"),
    (r"{\it Title} with \mathrm{Li} and \pathdoi{doi:10.1234/x}",
     "Title with Li and doi:10.1234/x"),
    (r"The ${\mathrm{LiHo}}_{x}{\mathrm{Y}}_{1\ensuremath{-}x}$ magnet",
     r"The ${{LiHo}}_{x}{{Y}}_{1{-}x}$ magnet"),
    (r"Strong {\(\mathbf{D}^{\mathrm{perf}}(X)\)}", r"Strong $\mathbf{D}^{{perf}}(X)$"),
    (r"Spaces $\mathbb{R}$ and $\mathcal{F}_{i}$", r"Spaces $\mathbb{R}$ and $\mathcal{F}_{i}$"),
    (r"Energy \ensuremath{E=mc^{2}} and $\alpha_{i}+\beta$",
     r"Energy $E=mc^{2}$ and $\alpha_{i}+\beta$"),
    (r"Unknown \semantic{A {nested} value} stays", r"Unknown \semantic{A {nested} value} stays"),
    (r"Price \$5 and $x_{\{i\}}$", r"Price \$5 and $x_{\{i\}}$"),
])
def test_title_formatting_keeps_math_groups_and_unknown_arguments(source, expected):
    assert title_plain(source) == expected
    assert title_plain(expected) == expected


@pytest.mark.parametrize("source", [
    r"A. Author.\newblock \emph{A $\mathrm{Li}_{2}$ title}.\newblock Venue, 2021.",
    r"A. Author, ``\emph{A $\mathrm{Li}_{2}$ title},'' \emph{Venue}, 2021.",
    r"\bibinfo{author}{A. Author}\bibinfo{title}{\emph{A $\mathrm{Li}_{2}$ title}}\bibinfo{year}{2021}",
])
def test_rendered_and_labelled_titles_share_normalization_and_keep_evidence(source):
    expected = r"A ${Li}_{2}$ title"
    inline = parse_bibitems(r"\bibitem{k}" + source)[0]
    for enriched in (False, True):
        entry = parse_bbl(r"\begin{thebibliography}{1}\bibitem{k}" + source
                          + r"\end{thebibliography}", enriched=enriched)[0]
        assert entry["title"] == inline["title"] == expected
        assert entry["raw"] == source
        assert entry["fields"]["title"] == r"\emph{A $\mathrm{Li}_{2}$ title}"
        if enriched:
            assert entry["field_evidence"]["title"]["value"] == expected
            assert entry["field_evidence"]["title"]["source"] == entry["fields"]["title"]


@pytest.mark.parametrize("label", [r"\path{doi:10.1234/x}", r"\pathdoi{10.1234/x}",
                                    "doi:10.1234/x", "10.1234/x"])
def test_doi_only_link_does_not_supply_title(label):
    raw = r"A. Author.\newblock \href{https://doi.org/10.1234/x}{" + label + "}."
    entry = parse_bbl(r"\begin{thebibliography}{1}\bibitem{k}" + raw
                      + r"\end{thebibliography}", enriched=True)[0]
    assert entry["title"] is None
    assert entry["raw"] == raw


@pytest.mark.parametrize("source", [
    r"\APACrefatitle{\emph{A $\mathrm{Li}$ title}}",
    r"\showarticletitle{\emph{A $\mathrm{Li}$ title}}",
    r"\batitle{\emph{A $\mathrm{Li}$ title}}",
])
def test_publisher_titles_share_normalization(source):
    entry = parse_bbl(r"\begin{thebibliography}{1}\bibitem{k}" + source
                      + r"\end{thebibliography}", enriched=True)[0]
    assert entry["title"] == r"A ${Li}$ title"
    assert entry["field_evidence"]["title"]["source"] == r"\emph{A $\mathrm{Li}$ title}"


def test_bibtex_reader_repairs_glued_font_control_word_from_source():
    entry = parse_bibtex(r"@article{k,title={\emph{A title} with $\mathrm{Li}_{2}$},"
                         r"author={Author, A.},year={2021}} ")[0]
    assert entry["title"] == r"A title with ${Li}_{2}$"
    assert entry["authors"] == ["Author, A."]
    assert entry["year"] == 2021
    assert entry["provider"] == "bibtex"
    assert entry["fields"]["title"] == r"\emph{A title} with $\mathrm{Li}_{2}$"
