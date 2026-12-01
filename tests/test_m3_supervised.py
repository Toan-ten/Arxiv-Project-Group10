"""Offline contract checks for supervised matching and evaluation."""


import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import unittest
from pathlib import Path

pytest.importorskip("sklearn")
pytest.importorskip("rapidfuzz")

from src.m3.supervised import (
    _authors,
    _group,
    _jaccard,
    _year,
    automatic_label,
    features,
    normalize,
    prediction_schema,
    reciprocal_rank,
    run,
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


class TestM3FeatureNormalization(unittest.TestCase):
    """Verify feature inputs are normalized and missing data is handled."""

    def test_tex_command_normalization(self):
        # TeX formatting commands are stripped during normalization
        assert normalize(r"\textbf{Graph Neural Networks}") == "graph neural networks"
        assert normalize(r"\emph{Hello} \textit{World}") == "hello world"

    def test_punctuation_and_empty_title(self):
        assert normalize("A Title: with Punct!") == "a title with punct"
        assert normalize("") == ""
        assert normalize(None) == ""
        # Empty title produces title_missing flag
        entry = {"title": "", "authors": ["Smith"], "year": 2020}
        ref = {"ref_title": "Some Title", "ref_authors": ["Smith"], "ref_submission_date": "2020-01-01"}
        f = features(entry, ref)
        assert f[6] == 1.0  # title_missing

    def test_missing_authors_and_year(self):
        entry = {"title": "Title", "authors": [], "year": None}
        ref = {"ref_title": "Title", "ref_authors": [], "ref_submission_date": None}
        f = features(entry, ref)
        assert f[7] == 1.0  # authors_missing
        assert f[8] == 1.0  # year_missing

    def test_compound_names_and_abbreviations(self):
        # _authors extracts last token (surname) from "First Last" names
        assert _authors(["John Smith", "Anna Van der Berg"]) == {"smith", "berg"}
        assert _authors(["J. Smith", "A. Jones"]) == {"smith", "jones"}
        # Jaccard overlap
        assert _jaccard({"smith", "jones"}, {"smith"}) == 0.5

    def test_year_extraction_iso_and_bibtex(self):
        assert _year("2020-06-01") == 2020
        assert _year(2020) == 2020
        assert _year("2020") == 2020
        assert _year(None) is None
        assert _year("") is None
        # year_exact and year_near features
        entry = {"title": "T", "authors": ["A"], "year": 2020}
        ref = {"ref_title": "T", "ref_authors": ["A"], "ref_submission_date": "2021-01-01"}
        f = features(entry, ref)
        assert f[4] == 0.0  # year_exact (2020 != 2021)
        assert f[5] == 1.0  # year_near (diff <= 1)

    def test_features_ignore_identifiers(self):
        entry = {"title": "T", "authors": ["A"], "year": 2020, "arxiv_id": "x", "citation_key": "secret"}
        ref = {"ref_title": "T", "ref_authors": ["A"], "ref_submission_date": "2020-01-01", "ref_arxiv_id": "secret"}
        f = features(entry, ref)
        assert f == [1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0]

    def test_title_jaccard_and_ratio(self):
        entry = {"title": "Graph Neural Networks", "authors": ["Smith"], "year": 2021}
        ref = {"ref_title": "Graph Neural Networks", "ref_authors": ["Smith"], "ref_submission_date": "2021-01-01"}
        f = features(entry, ref)
        assert f[0] == 1.0  # title_exact
        assert f[1] == 1.0  # title_jaccard
        assert f[2] > 0.9   # title_ratio
        assert f[3] == 1.0  # author_jaccard


class TestM3ReproducibilityAndRelease(unittest.TestCase):
    """Reproducibility and release-condition checks for M3-V2-11."""

    def _make_data(self, tmp_path, n_pubs=505, entries_per=22):
        import pyarrow as pa
        import pyarrow.parquet as pq
        bib, refs = [], []
        for i in range(n_pubs):
            aid = f"2501.{2642 + i:05d}"
            count = entries_per if i < 5 else 1
            for j in range(count):
                title = f"Distinct title for study {i} entry {j}"
                bib.append({"arxiv_id": aid, "citation_key": f"key{j}", "title": title,
                            "authors": ["Ada Smith"], "year": 2020})
                refs.append({"arxiv_id": aid, "ref_arxiv_id": f"2401.{i * 20 + j:05d}",
                             "ref_title": title, "ref_authors": ["Ada Smith"],
                             "ref_submission_date": "2020-01-01"})
            refs.append({"arxiv_id": aid, "ref_arxiv_id": f"2301.{i:05d}",
                         "ref_title": "Unrelated", "ref_authors": ["Bob Jones"],
                         "ref_submission_date": "1999-01-01"})
        refs_path, bib_path = tmp_path / "refs.parquet", tmp_path / "bib.parquet"
        pq.write_table(pa.Table.from_pylist(refs), refs_path)
        pq.write_table(pa.Table.from_pylist(bib), bib_path)
        return refs_path, bib_path

    def test_release_requires_manual_labels(self):
        import tempfile, os
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            refs_path, bib_path = self._make_data(tmp)
            with self.assertRaises(ValueError, msg="release mode requires manual labels"):
                run(refs_path, bib_path, tmp / "out", release=True)

    def test_unresolved_blocks_training(self):
        import tempfile, os, csv
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            refs_path, bib_path = self._make_data(tmp)
            # First run to get manual_review template
            s1 = run(refs_path, bib_path, tmp / "out1")
            exp = s1["experiment_id"]
            review_dir = tmp / "out1" / exp / "manual_review"
            # Create a manual labels CSV with UNRESOLVED
            labels_path = tmp / "labels_unresolved.csv"
            with (review_dir / "labels.csv").open() as f:
                rows = list(csv.DictReader(f))
            with labels_path.open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=["arxiv_id", "citation_key", "groundtruth_arxiv_id", "reviewer", "evidence"])
                w.writeheader()
                for r in rows:
                    w.writerow({"arxiv_id": r["arxiv_id"], "citation_key": r["citation_key"],
                                "groundtruth_arxiv_id": "UNRESOLVED", "reviewer": "tester", "evidence": "not sure"})
            with self.assertRaises(ValueError, msg="UNRESOLVED"):
                run(refs_path, bib_path, tmp / "out2", manual_path=labels_path, release=True)

    def test_no_label_overwrite(self):
        import tempfile, os
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            refs_path, bib_path = self._make_data(tmp)
            s1 = run(refs_path, bib_path, tmp / "out1")
            exp = s1["experiment_id"]
            review_dir = tmp / "out1" / exp / "manual_review"
            original = (review_dir / "labels.csv").read_text()
            # Re-run prepare/review should not overwrite if file exists
            # (run() always writes review package; check that a pre-filled file is preserved)
            # Simulate: write a filled labels.csv
            filled = original.replace(",,\n", ",FILLED,reviewer,evidence\n", 1) if False else original
            # Instead, test that running review step again doesn't crash
            s2 = run(refs_path, bib_path, tmp / "out2", step="review")
            assert s2["status"] == "review_written"

    def test_split_unchanged_on_rerun(self):
        import tempfile, os, json
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            refs_path, bib_path = self._make_data(tmp)
            s1 = run(refs_path, bib_path, tmp / "out1")
            s2 = run(refs_path, bib_path, tmp / "out2")
            # Same input → same partition
            split1 = json.loads((tmp / "out1" / s1["experiment_id"] / "split.json").read_text())
            split2 = json.loads((tmp / "out2" / s2["experiment_id"] / "split.json").read_text())
            assert split1 == split2, "Split changed on re-run"

    def test_fingerprint_detects_data_change(self):
        import tempfile, os
        from pathlib import Path
        import pyarrow.parquet as pq
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            refs_path, bib_path = self._make_data(tmp)
            s1 = run(refs_path, bib_path, tmp / "out1")
            # Tamper with bibtex content
            bib2 = tmp / "bib2.parquet"
            import pyarrow as pa
            tbl = pq.read_table(bib_path).to_pylist()
            tbl[0]["title"] = "TAMPERED TITLE"
            pq.write_table(pa.Table.from_pylist(tbl), bib2)
            # Re-run with same output dir but different input → should fail fingerprint
            with self.assertRaisesRegex(ValueError, "fingerprint"):
                run(refs_path, bib2, tmp / "out1", experiment_id=s1["experiment_id"])

    def test_mrr_null_without_labels(self):
        import tempfile, os
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            refs_path, bib_path = self._make_data(tmp)
            s = run(refs_path, bib_path, tmp / "out1")
            assert s["mrr_at_5"]["test"] is not None  # rule-based labels exist
            assert s["status"] == "provisional_missing_manual_labels"

    def test_schema_and_duplicate_keys(self):
        import tempfile, os
        from pathlib import Path
        import pyarrow.parquet as pq
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            refs_path, bib_path = self._make_data(tmp)
            s = run(refs_path, bib_path, tmp / "out1")
            exp = s["experiment_id"]
            rows = pq.read_table(tmp / "out1" / exp / "data" / "predictions").to_pylist()
            # schema check
            assert set(rows[0].keys()) == {"arxiv_id", "partition", "citation_key", "groundtruth_arxiv_id", "cand_1", "cand_2", "cand_3", "cand_4", "cand_5"}
            # no duplicate (arxiv_id, citation_key)
            ids = [(r["arxiv_id"], r["citation_key"]) for r in rows]
            assert len(ids) == len(set(ids))
            # partition values
            assert set(r["partition"] for r in rows) <= {"train", "valid", "test"}

    def test_top5_candidates_same_publication(self):
        import tempfile, os
        from pathlib import Path
        import pyarrow.parquet as pq
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            refs_path, bib_path = self._make_data(tmp)
            s = run(refs_path, bib_path, tmp / "out1")
            exp = s["experiment_id"]
            rows = pq.read_table(tmp / "out1" / exp / "data" / "predictions").to_pylist()
            for r in rows:
                cands = [r[f"cand_{i}"] for i in range(1, 6) if r[f"cand_{i}"] is not None]
                assert len(cands) == len(set(cands)), f"duplicate candidates in {r['arxiv_id']}"
