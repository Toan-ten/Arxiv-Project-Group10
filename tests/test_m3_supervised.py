"""Offline contract checks for supervised matching and evaluation."""


import pyarrow as pa
import pytest

pytest.importorskip("sklearn")
pytest.importorskip("rapidfuzz")

from src.m3.supervised import (
    _group,
    automatic_label,
    features,
    normalize,
    prediction_schema,
    reciprocal_rank,
)


def test_null_truth_and_missed_entries_remain_in_mrr_denominator():
    values = [
        reciprocal_rank(["a", "b"], "b"),
        reciprocal_rank(["a"], None),
        reciprocal_rank([], "a"),
    ]
    assert sum(values) / len(values) == pytest.approx(1 / 6)
    assert reciprocal_rank(["a", "b", "c", "d", "e", "f"], "f") == 0


def test_label_identifier_is_limited_to_same_publication_candidates():
    entry = {"url": "https://arxiv.org/abs/2401.12345v2"}
    assert automatic_label(entry, [{"ref_arxiv_id": "2401.12345"}]) == (
        "2401.12345",
        "arxiv_url",
    )
    assert automatic_label(entry, [{"ref_arxiv_id": "2401.54321"}]) == (
        None,
        "no_rule_match",
    )


def test_ambiguous_title_does_not_create_a_positive_label():
    refs = [
        {"ref_arxiv_id": aid, "ref_title": "A shared title"}
        for aid in ["2401.00001", "2401.00002"]
    ]
    assert automatic_label({"title": "A shared title"}, refs)[0] is None


def test_unique_title_and_missing_title_labels():
    refs = [{"ref_arxiv_id": "2401.00001", "ref_title": "Étude des systèmes"}]
    assert automatic_label({"title": "Etude des systemes"}, refs)[0] == "2401.00001"
    assert automatic_label({"title": None}, refs)[0] is None


def test_pair_features_use_date_year_and_ignore_label_identifiers():
    entry = {"title": "A title", "year": 2020, "authors": ["A. Smith"]}
    ref = {
        "ref_title": "A title",
        "ref_submission_date": "2020-06-01",
        "ref_authors": ["Alice Smith"],
    }
    first = features(entry, ref)
    assert first[:6] == [1, 1, 1, 1, 1, 1]
    assert (
        features(
            dict(entry, arxiv_id="x", citation_key="secret"),
            dict(ref, ref_arxiv_id="secret"),
        )
        == first
    )


def test_group_rejects_duplicate_and_outside_member_scope():
    row = {"arxiv_id": "2501.02642", "citation_key": "x"}
    with pytest.raises(ValueError, match="Duplicate"):
        _group([row, row], "citation_key")
    with pytest.raises(ValueError, match="Out-of-scope"):
        _group([dict(row, arxiv_id="2501.02641")], "citation_key")


def test_official_schema_has_one_row_per_entry_fields():
    schema = prediction_schema()
    assert schema.names == [
        "arxiv_id",
        "partition",
        "citation_key",
        "groundtruth_arxiv_id",
        *[f"cand_{i}" for i in range(1, 6)],
    ]
    assert pa.types.is_dictionary(schema.field("partition").type)
    assert schema.field("groundtruth_arxiv_id").nullable
    assert not schema.field("citation_key").nullable


def test_unicode_title_normalization_retains_non_latin_letters():
    assert normalize("Định lý: Étude") == "đinh ly etude"
    assert normalize("研究 系统") == "研究 系统"


def test_end_to_end_shards_scope_partition_and_empty_manual_protocol(tmp_path):
    import pyarrow.parquet as pq

    from src.m3.supervised import run

    bib, refs = [], []
    for i in range(505):
        aid = f"2501.{2642 + i:05d}"
        count = 20 if i < 5 else 1
        for j in range(count):
            title = f"Distinct title for study {i} entry {j}"
            bib.append(
                {
                    "arxiv_id": aid,
                    "citation_key": f"key{j}",
                    "title": title,
                    "authors": ["Ada Smith"],
                    "year": 2020,
                }
            )
            refs.append(
                {
                    "arxiv_id": aid,
                    "ref_arxiv_id": f"2401.{i * 20 + j:05d}",
                    "ref_title": title,
                    "ref_authors": ["Ada Smith"],
                    "ref_submission_date": "2020-01-01",
                }
            )
        refs.append(
            {
                "arxiv_id": aid,
                "ref_arxiv_id": f"2301.{i:05d}",
                "ref_title": "Unrelated competing reference",
                "ref_authors": ["Bob Jones"],
                "ref_submission_date": "1999-01-01",
            }
        )
    refs_path, bib_path = tmp_path / "refs.parquet", tmp_path / "bib.parquet"
    pq.write_table(pa.Table.from_pylist(refs), refs_path)
    pq.write_table(pa.Table.from_pylist(bib), bib_path)
    summary = run(refs_path, bib_path, tmp_path / "result")
    assert summary["status"] == "provisional_missing_manual_labels"
    assert summary["manual_publications"] == 0
    assert summary["automatic_publications"] == 500
    assert summary["partition_publications"] == {"train": 498, "valid": 1, "test": 1}
    assert summary["prediction_rows"] == 500
    run_dir = tmp_path / "result" / summary["experiment_id"]
    rows = pq.read_table(run_dir / "data" / "predictions").to_pylist()
    assert len({(r["arxiv_id"], r["citation_key"]) for r in rows}) == len(rows)
    reserved = set(summary["reserved_manual_publications"])
    assert all(row["arxiv_id"] not in reserved for row in rows)
    assert all(row["cand_1"] == row["groundtruth_arxiv_id"] for row in rows)
    assert all(row["cand_2"] is not None and row["cand_3"] is None for row in rows)
    with pytest.raises(ValueError, match="reviewer"):
        run(
            refs_path,
            bib_path,
            tmp_path / "rejected",
            manual_path=run_dir / "manual_review" / "labels.csv",
        )
import pytest
from src.m3.supervised import audit_auto_vs_manual


def test_audit_auto_vs_manual_reports_per_rule_agreement():
    bib = {
        "A": [
            {"citation_key": "k1", "title": "Exact Match Title", "authors": ["Smith"], "year": 2020},
            {"citation_key": "k2", "title": "No Match Here", "authors": ["Jones"], "year": 2019},
        ]
    }
    refs = {
        "A": [
            {"ref_arxiv_id": "2401.00001", "ref_title": "Exact Match Title", "ref_authors": ["Smith"], "ref_submission_date": "2020-01-01"},
            {"ref_arxiv_id": "2401.00002", "ref_title": "Other Paper", "ref_authors": ["Brown"], "ref_submission_date": "2019-01-01"},
        ]
    }
    manual_pool = ["A"]
    manual_rows = {
        ("A", "k1"): "2401.00001",
        ("A", "k2"): None,
    }
    report = audit_auto_vs_manual(manual_pool, bib, refs, manual_rows)
    assert report["rule_version"] == "auto-v1"
    assert report["entries"] == 2
    assert report["agreements"] >= 1
    assert "per_rule" in report
    assert len(report["entries_detail"]) == 2
    # entry k1 should agree (auto finds exact title match)
    k1 = [e for e in report["entries_detail"] if e["citation_key"] == "k1"][0]
    assert k1["agree"] is True
    assert k1["label_status"] == "matched"
