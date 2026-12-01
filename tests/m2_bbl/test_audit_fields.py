from __future__ import annotations

"""Nguồn tường minh và mẫu phản chứng cho logic kiểm định độc lập parser."""
import pytest
from scripts.audit_m2_bibliography import source_evidence, classify_missing, formatting_outside_math

@pytest.mark.parametrize('raw,year',[
    (r'\bib{k}{incollection}{date={1995},booktitle={Conference (1993)}}', '1995'),
    (r'\harvarditem{Author}{1990}{key}Author 1990.\newblock Erratum (1991).', '1990'),
    (r'Authors.\newblock Title.\newblock J. 2008;3(5):e2088.', '2008'),
    (r'Authors.\newblock Title.\newblock Journal, June 2006.\newblock ISSN 1003-2169, 1993-033X.', '2006'),
])
def test_year_evidence_excludes_container_year_and_identifiers(raw,year):
    assert source_evidence(raw)['year']['source']==year

@pytest.mark.parametrize('raw', [r'\bibinfo{title}{{}}',r'\bibinfo{year}{n.d.}',r'\field{year}{}'])
def test_empty_or_undated_label_is_absent(raw):
    field='title' if 'title' in raw else 'year'
    evidence=source_evidence(raw)
    assert field not in evidence
    assert classify_missing(raw,field,evidence)['classification']=='ABSENT'


def test_source_year_range_needs_review():
    raw=r'\bibinfo{year}{2002-2013}'
    evidence=source_evidence(raw)
    assert classify_missing(raw,'year',evidence)['classification']=='REVIEW'


def test_math_is_not_presentation_failure():
    assert formatting_outside_math(r'A $\mathrm{Li}_{2}$ title')==[]
    assert formatting_outside_math(r'A \emph{title}')==['emph']
    assert formatting_outside_math(r'A $\mathrmLi$ title')


def test_nested_other_entry_quote_is_not_title_proof():
    raw=r"A book. {\bibitem{b}B, ``Other title,'' \emph{Venue}.}"
    assert 'title' not in source_evidence(raw)



def test_access_year_does_not_override_source_publication_year():
    raw=r"{World Health Organization}.\newblock Depression, 2023.\newblock Accessed: September 14, 2024."
    assert source_evidence(raw)['year']['source']=='2023'
    only_access=r"Author. Resource, accessed September 2024."
    assert 'year' not in source_evidence(only_access)


@pytest.mark.parametrize('raw',[r'\bibinfo{booktitle}{Book title}',r'\field{booktitle}{Proceedings}',r'\bibinfo{author}{A. Author}\bibinfo{booktitle}{Report title}'])
def test_container_title_label_does_not_prove_work_title_is_absent(raw):
    evidence=source_evidence(raw)
    assert classify_missing(raw,'title',evidence)['classification']=='REVIEW'


@pytest.mark.parametrize('raw', [
    r'\field{title}{Recorded title}\field{urlyear}{2024}',
    r'\field{year}{2016.}',
    r'\bibinfo{year}{2024 [Online]}',
])
def test_nonpublication_or_noninteger_labels_do_not_prove_a_lost_integer_year(raw):
    evidence = source_evidence(raw)
    assert 'year' not in evidence


@pytest.mark.parametrize('source', [r'\textit{arXiv:2411.14935} (2024)', r'{DOI}: 10.5281/zenodo.15859709', r'arXiv preprint arXiv:2209.12835 (2022)'])
def test_metadata_display_does_not_prove_a_lost_title(source):
    assert 'title' not in source_evidence(r'Author.\newblock ' + source)


def test_apa_uses_explicit_roles_instead_of_ordinary_newblocks():
    raw = r'\APACinsertmetastar{k}\APACrefbtitle{Recorded book}{Recorded book}\newblock\APACrefYear{2017}'
    evidence = source_evidence(raw)
    assert evidence['title']['source'] == 'Recorded book'
    assert evidence['year']['source'] == '2017'
    assert 'authors' not in evidence


"""Kiểm thử công cụ kiểm định; các mẫu nhỏ chạy hoàn toàn ngoại tuyến."""
import io
import json
from copy import deepcopy
from pathlib import Path
import tarfile

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from scripts import audit_m2_bibliography as audit_module
from src.m2.latex import ParseError
from scripts.audit_m2_bibliography import (
    archive_files, audit, classify_missing, main, match_row, scan_corpus,
    source_evidence,
)


def make_tar(path, files):
    with tarfile.open(path, "w:gz") as archive:
        for name, data in files.items():
            data = data.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))


def bbl(raw):
    return r"\begin{thebibliography}{1}\bibitem{x}" + raw + r"\end{thebibliography}"


@pytest.fixture
def fixed_parser(monkeypatch):
    """Cố định kết quả đọc nguồn để test audit độc lập với sửa lỗi parser."""
    def install(entries=None, error=None):
        def parse(text, **kwargs):
            if error:
                raise ParseError(error)
            return deepcopy(entries)
        monkeypatch.setattr(audit_module, "parse_bbl", parse)
        monkeypatch.setattr(audit_module, "parse_bibitems", parse)
    return install


def test_scan_group_a_and_inline_comments(tmp_path):
    tar = tmp_path / "corpus.tar.gz"
    make_tar(tar, {"2501-00001/v1/main.tex": "% \\begin{thebibliography}{1}\nText",
                   "2501-00001/v1/main.bbl": bbl("A."),
                   "2501-00001/v2/main.tex": bbl("A."),
                   "2501-00001/v2/refs.bib": "@article{x,title={T}}"})
    versions, documents = scan_corpus([tar])
    assert versions[("2501.00001", 1)] == dict(tex=1, bib=0, bbl=1, inline=False)
    assert versions[("2501.00001", 2)]["inline"]
    assert [d["kind"] for d in documents] == ["bbl", "inline"]
    assert all(len(d["sha256"]) == 64 for d in documents)
    with pytest.raises(ValueError, match="lặp"):
        scan_corpus([tar, tar])


def test_malformed_body_does_not_block_bbl_inventory(tmp_path):
    tar = tmp_path / "corpus.tar.gz"
    make_tar(tar, {"paper/v1/main.tex": r"Broken \verb|inline \begin{thebibliography}{1}",
                   "paper/v1/main.bbl": bbl("A.")})
    versions, documents = scan_corpus([tar])
    assert versions[("paper", 1)]["scan_warnings"][0]["error"] == "Unclosed inline verbatim"
    assert len(documents) == 1
    assert documents[0]["kind"] == "bbl"


@pytest.mark.parametrize("name", ["../outside.tex", "/absolute.bbl"])
def test_tar_does_not_extract_unsafe_paths(tmp_path, name):
    tar = tmp_path / "corpus.tar.gz"
    make_tar(tar, {name: "bad"})
    with pytest.raises(ValueError, match="không an toàn"):
        list(archive_files(tar))
    assert not (tmp_path / "outside.tex").exists()


def test_missing_classification_requires_independent_evidence():
    raw = r"A. Author, ``Actual {nested} title,'' \emph{Venue}, 2019."
    evidence = source_evidence(raw)
    assert classify_missing(raw, "title", evidence)["classification"] == "LOST"
    assert evidence["title"]["source"] == "Actual {nested} title,"
    absent = r"\bibinfo{author}{A. Author}\bibinfo{journal}{Venue}\bibinfo{year}{2020}"
    assert classify_missing(absent, "title", source_evidence(absent))["classification"] == "ABSENT"
    assert classify_missing("Ambiguous text", "title", {})["classification"] == "REVIEW"
    nested = r"\bibinfo {title} {A {nested} title}"
    assert source_evidence(nested)["title"]["source"] == "A {nested} title"
    assert "title" not in source_evidence("A. Author. A note says ``not a title''. 2020.")


@pytest.mark.parametrize("identifier", ["arXiv:1905.10497", "10.1234/1905.1", "https://host/1905"])
def test_year_evidence_masks_identifiers(identifier):
    evidence = source_evidence(identifier + ", 2019.")
    assert evidence["year"]["source"] == "2019"
    assert "year" not in source_evidence(identifier)
    assert "year" not in source_evidence("pp. 1905--2019")
    assert "year" not in source_evidence("(2018), revised (2019).")


def test_aliases_and_identity_are_scoped_to_publication():
    row = dict(citation_key="old", title="Title", authors=["Author"], doi="10.1/x")
    entry = dict(key="new", title="Title", authors=["Author"], doi="10.1/x")
    assert match_row(entry, [row], {"new": "old"}) == (row, "version_alias")
    assert match_row(entry, [row]) == (row, "identity_candidate")
    assert match_row(entry, [row, dict(row, citation_key="another")]) == (None, "ambiguous_identity")
    assert match_row(entry, []) == (None, "unmatched")


def test_audit_counts_and_keeps_blocked_sources_visible(fixed_parser):
    versions = {("paper", 1): dict(tex=1, bib=0, bbl=1, inline=False)}
    document = dict(arxiv_id="paper", version=1, kind="bbl", path="main.bbl", sha256="abc",
                    text=bbl(r"A. Author, ``Title,'' \emph{Venue}, arXiv:1905.10497, 2019."))
    fixed_parser([dict(key="x", raw=r"A. Author, ``Title,'' \emph{Venue}, arXiv:1905.10497, 2019.",
                       title=None, authors=None, year=1905)])
    result = audit(versions, [document], [], [dict(arxiv_id="paper", version=1, status="parse_error")])
    assert result["scope"]["group_a_papers"] == 1
    assert result["metrics"]["1_body_error_bibliography_loss"]["papers_without_rows_readable_bbl"] == 1
    assert result["metrics"]["2_quoted_title_loss"]["source_entries"] == 1
    assert result["metrics"]["3_wrong_year"]["entries"][0]["expected"] == 2019
    assert result["missing_field_counts"]["source_parser"]["LOST"] == 2
    blocked = dict(document, text=r"\newif\ifunknown" + document["text"])
    fixed_parser(error="Unsupported setup")
    result = audit(versions, [blocked], [], [])
    assert result["metrics"]["5_bbl_unreadable"]["files"] == 1
    assert result["missing_field_counts"]["blocked_source"] == {"LOST": 0, "ABSENT": 0, "REVIEW": 3}


def test_malformed_url_remains_a_blocked_source_without_crashing(fixed_parser):
    fixed_parser(error="Unclosed group")
    document = dict(arxiv_id="paper", version=1, kind="inline", path="main.tex", sha256="abc",
                    text=bbl(r"A. Author \url{<https://host"))
    result = audit({}, [document], [], [])
    assert result["files"][0]["status"] == "parse_error"
    assert result["missing_field_counts"]["blocked_source"]["REVIEW"] == 3


def test_audit_classifies_fixed_table_fields_and_parser_fields(fixed_parser):
    entries = [
        dict(key="labelled", raw=r"\bibinfo{title}{Known title}\bibinfo{year}{2020}",
             title=None, authors=None, year=None),
        dict(key="ambiguous", raw="Unrecognized citation", title=None, authors=None, year=None),
    ]
    fixed_parser(entries)
    rows = [dict(arxiv_id="paper", citation_key=e["key"], title=None, authors=None, year=None)
            for e in entries]
    document = dict(arxiv_id="paper", version=1, kind="bbl", path="main.bbl", sha256="abc",
                    text="Fixed parser input")
    result = audit({}, [document], rows, [dict(arxiv_id="paper", version=1, status="success")])
    for scope in ("source_parser", "table_source_occurrence"):
        assert result["missing_field_counts"][scope] == {"LOST": 2, "ABSENT": 1, "REVIEW": 3}
    assert result["missing_field_counts"]["table_unmatched_source"] == {"LOST": 0, "ABSENT": 0, "REVIEW": 0}
    assert result["metrics"]["6_bibinfo_and_keys"]["unresolved_keys"] == 0


def test_encoding_replacement_is_review_not_lost():
    raw = r"\bibinfo{title}{Damaged " + "\ufffd" + " title}"
    result = classify_missing(raw, "title", source_evidence(raw))
    assert result["classification"] == "REVIEW"


def test_cli_roundtrip_and_immutable_inputs(tmp_path, fixed_parser):
    fixed_parser([dict(key="x", raw=r"A.\newblock Title.\newblock 2020.",
                       title="Title", authors=["A"], year=2020)])
    inputs = tmp_path / "input"
    inputs.mkdir()
    tar = inputs / "cohort_0001_corpus.tar.gz"
    make_tar(tar, {"paper/v1/main.bbl": bbl(r"A.\newblock Title.\newblock 2020.")})
    table = inputs / "bibtex.parquet"
    pq.write_table(pa.Table.from_pylist([dict(arxiv_id="paper", citation_key="x", title=None,
                                            authors=None, year=None)]), table)
    outcomes = inputs / "version_outcomes.json"
    outcomes.write_text(json.dumps([dict(arxiv_id="paper", version=1, status="success")]))
    before = {p: p.read_bytes() for p in inputs.iterdir()}
    output = tmp_path / "audit.json"
    argv = ["--corpus", str(inputs), "--bibtex", str(table), "--outcomes", str(outcomes), "--output", str(output)]
    assert main(argv) == 0
    result = json.loads(output.read_text())
    assert result["provenance"]["corpus"][0]["sha256"]
    assert result["missing_field_counts"]["table_source_occurrence"] == {"LOST": 3, "ABSENT": 0, "REVIEW": 0}
    with pytest.raises(SystemExit):
        main(argv)
    with pytest.raises(SystemExit):
        main(argv[:-1] + [str(inputs / "unsafe.json")])
    assert all(p.read_bytes() == data for p, data in before.items())
