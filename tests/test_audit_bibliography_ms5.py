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
