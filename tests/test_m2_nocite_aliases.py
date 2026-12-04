"""Regression coverage for version-specific nocite bibliography aliases."""
import pytest

from src.m2.latex import citation_keys
from src.m2.parser import parse_versions
from src.m2.runner import validate_tables


@pytest.mark.parametrize(
    ("first_key", "second_key", "first_title", "second_title", "bibliography_size"),
    [
        ("old", "new", "Shared reference", "Shared reference", 1),
        ("same", "same", "Original reference", "Different reference", 2),
    ],
)
def test_nocite_resolves_to_own_version_after_bibliography_union(
    tmp_path, first_key, second_key, first_title, second_title, bibliography_size
):
    """Merged and conflicting keys must resolve for nocite as they do for cite."""
    sources = []
    for version, key, title in (
        (1, first_key, first_title), (2, second_key, second_title)
    ):
        directory = tmp_path / f"v{version}"
        directory.mkdir()
        (directory / "main.tex").write_text(
            r"\documentclass{article}\begin{document}"
            + r"\section{Introduction}\nocite{" + key + "}"
            + r"\nocite{*}Body.\bibliography{refs}\end{document}",
            encoding="utf8",
        )
        (directory / "refs.bib").write_text(
            "@book{" + key + ",title={" + title + "},author={Alice},year={2020}}",
            encoding="utf8",
        )
        sources.append((version, directory))
    result = parse_versions("2501.03865", sources)
    assert [record["status"] for record in result["versions"]] == ["success", "success"]
    assert len(result["bibtex"]) == bibliography_size
    nodes = {node["element_id"]: node for node in result["elements"]}
    for record, original_key in zip(result["versions"], (first_key, second_key)):
        contents = [
            nodes[edge["element_id"]]["content"]
            for edge in result["hierarchy"]
            if edge["version"] == record["version"]
        ]
        alias = record["citation_aliases"][original_key]
        own_keys = {entry["key"] for entry in record["bibliography_evidence"]}
        referenced = {key for text in contents for key in citation_keys(text)}
        assert r"\nocite{" + alias + "}" in " ".join(contents)
        assert r"\nocite{*}" in " ".join(contents)
        assert referenced - {"*"} == {
            target for source, target in record["citation_aliases"].items()
            if source in own_keys
        }
    validate_tables(result)
