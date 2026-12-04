"""Parser B has an independent byte pin and strict native audit, never A reuse."""
import copy
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import m2_parser_candidate as candidate
from scripts import m2_colab_recovery as recovery
from src.m2 import runner
from tests.test_m2_colab_export import fixture_archive

REPO = Path(__file__).resolve().parents[1]
MANIFEST = REPO / "config/m2_parser_b_candidate.json"


def test_candidate_is_explicit_not_a_production_commit():
    identity = candidate.verify_candidate(REPO, MANIFEST)
    assert identity["development_only"]
    assert identity["production_release_commit"] is None
    assert identity["allow_a_checkpoint_reuse"] is False
    assert identity["parser_fingerprint"] != "4e88c7fb0d3463c4c6815b5afff3f64066815068dd4c34db1e92528966d60b70"


@pytest.mark.parametrize("mutation", ["fingerprint", "file_hash", "inventory", "reuse", "base", "status", "helper"])
def test_changed_candidate_identity_is_rejected(tmp_path, mutation):
    data = json.loads(MANIFEST.read_text())
    if mutation == "fingerprint": data["parser_fingerprint"] = "0" * 64
    elif mutation == "file_hash": data["source_files"]["src/m2/parser.py"] = "0" * 64
    elif mutation == "inventory": data["source_files"].pop("src/m2/parser.py")
    elif mutation == "reuse": data["allow_a_checkpoint_reuse"] = True
    elif mutation == "base": data["base_commit"] = "0" * 40
    elif mutation == "helper": data["qualification_helpers"]["scripts/m2_colab_recovery.py"] = "0" * 64
    else: data["status"] = "production"
    path = tmp_path / "candidate.json"; path.write_text(json.dumps(data))
    with pytest.raises(ValueError): candidate.verify_candidate(REPO, path)


@pytest.fixture
def native(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "VersionExecutor", lambda seconds: lambda ver, func, args: func(*args))
    corpus, _, _, _ = fixture_archive(tmp_path)
    paper = next(corpus.iterdir())
    source = paper / "v1/main.tex"
    source.write_text(source.read_text().replace("Preserved", r"\hrule height 1pt width 4pt Preserved"), encoding="utf8")
    for filename in ("manifest.json", "metadata.json"):
        path = paper / filename
        metadata = recovery.read(path)
        metadata["versions"]["v1"]["file_checksums"]["main.tex"] = recovery.sha(source)
        path.write_bytes(runner.encoded(metadata))
    rows = runner.selection(corpus)
    attempt = runner.run(corpus, tmp_path / "native")
    return attempt, rows, corpus, tmp_path / "native"


def test_b_candidate_audits_parquet_and_verified_resume(native, monkeypatch):
    attempt, rows, corpus, out = native
    dimensions = next(m["dimensions"] for m in attempt["versions_detail"][0]["layout_metadata"] if m["command"] == "hrule")
    assert dimensions == [("height", "1pt"), ("width", "4pt")]
    audit = candidate.audit_candidate_attempt(attempt, rows, REPO, MANIFEST)
    assert audit["verified"] and audit["candidate_identity"]["development_only"]
    paths = list(Path(attempt["run_root"]).glob("papers/*/result.json"))
    before = {str(p): p.read_bytes() for p in paths}
    monkeypatch.setattr(runner, "parse_versions", Mock(side_effect=AssertionError("must reuse verified native cache")))
    resumed = runner.run(corpus, out)
    assert candidate.audit_candidate_attempt(resumed, rows, REPO, MANIFEST)["verified"]
    assert before == {str(p): p.read_bytes() for p in paths}


@pytest.mark.parametrize("mutation, message", [
    ("foreign_parser", "Foreign parser"),
    ("selection", "selection differs"),
    ("provenance", "Run provenance mismatch"),
    ("value", "Attempt differs from checkpoints"),
    ("dimension_value", "Attempt differs from checkpoints"),
    ("parquet", "Parquet checksum mismatch"),
    ("checkpoint", "Paper checkpoint checksum mismatch"),
    ("own_version", "Citation lacks bibliography evidence in its own version"),
    ("alias", "Citation lacks bibliography evidence in its own version"),
])
def test_b_candidate_preserves_strict_guards(native, mutation, message):
    attempt, rows, _, _ = native
    attempt = copy.deepcopy(attempt)
    root = Path(attempt["run_root"])
    if mutation == "foreign_parser": attempt["provenance"]["parser_fingerprint"] = "4e88c7fb0d3463c4c6815b5afff3f64066815068dd4c34db1e92528966d60b70"
    elif mutation == "selection": rows = rows[:-1]
    elif mutation == "provenance": attempt["provenance"]["git_commit"] = "0" * 40
    elif mutation == "value": attempt["versions_detail"][0]["root"] = "not-the-root.tex"
    elif mutation == "dimension_value":
        item = next(m for m in attempt["versions_detail"][0]["layout_metadata"] if m["command"] == "hrule")
        item["dimensions"][0] = ("height", "99pt")
    elif mutation == "parquet":
        with (root / "data/elements/part-00000.parquet").open("ab") as f: f.write(b"corrupt")
    else:
        path = next((root / "papers").glob("*/result.json"))
        envelope = recovery.read(path)
        if mutation == "checkpoint": envelope["sha256"] = "0" * 64
        else:
            record = envelope["payload"]["versions"][0]
            if mutation == "own_version":
                envelope["payload"]["versions"][1]["bibliography_evidence"] = record["bibliography_evidence"]
                record["bibliography_evidence"] = []
            else: record["citation_aliases"] = {"k": "other_version_key"}
            envelope["sha256"] = runner.digest(runner.encoded(envelope["payload"]))
        path.write_bytes(runner.encoded(envelope))
    with pytest.raises(ValueError, match=message):
        candidate.audit_candidate_attempt(attempt, rows, REPO, MANIFEST)


def test_candidate_m3_reads_only_bibtex_from_its_own_native_run(native):
    from src.m3.corpus import load_bibtex, join_publications
    import pyarrow.parquet as pq
    attempt, rows, _, _ = native
    assert candidate.audit_candidate_attempt(attempt, rows, REPO, MANIFEST)["verified"]
    data = Path(attempt["run_root"]) / "data"
    actual = load_bibtex(str(data))
    expected = pq.read_table(data / "bibtex/part-00000.parquet").to_pylist()
    assert actual == expected and actual
    assert all("citation_key" in r and "element_id" not in r for r in actual)
    joined = join_publications([], actual)
    assert list(joined) == [rows[0][0]]
    assert joined[rows[0][0]][0] == actual
    assert joined[rows[0][0]][1] == []  # Missing S2 references are not fabricated.


def test_recovered_version_dedup_keeps_own_key_evidence_for_m3(tmp_path):
    from src.m2.parser import parse_versions
    sources = []
    for version, key, body in [(1, "first", r"Recovered $\ $ material."),
                               (2, "later", r"Existing scientific $E=mc^2$ result.")]:
        root = tmp_path / f"v{version}"
        root.mkdir()
        (root / "main.tex").write_text(r"\documentclass{article}\begin{document}" + body
            + r"\cite{" + key + r"}.\bibliography{refs}\end{document}", encoding="utf8")
        (root / "refs.bib").write_text("@article{" + key
            + ",title={Same evidence},author={Doe, Jane},year={2025}}", encoding="utf8")
        sources.append((version, root))
    single = parse_versions("2508.00001", [sources[1]])
    both = parse_versions("2508.00001", sources)
    runner.validate_tables(both)
    records = {r["version"]: r for r in both["versions"]}
    assert all(r["status"] == "success" for r in records.values())
    assert single["versions"][0]["citation_aliases"] == {"later": "later"}
    assert records[2]["citation_aliases"] == {"later": "first"}
    assert {e["key"] for e in records[2]["bibliography_evidence"]} == {"later"}
    assert len(both["bibtex"]) == 1 and both["bibtex"][0]["citation_key"] == "first"
    own = {e["element_id"] for e in both["hierarchy"] if e["version"] == 2}
    text = " ".join(n["content"] or "" for n in both["elements"] if n["element_id"] in own)
    assert r"Existing scientific $E=mc^2$ result." in text and r"\cite{first}" in text
    assert "Recovered" not in text
    # Old A-only publication union cannot supply the newly canonical key.
    assert "first" not in {e["citation_key"] for e in single["bibtex"]}
