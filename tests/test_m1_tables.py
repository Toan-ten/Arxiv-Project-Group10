"""Hợp đồng chiếu bảng công bố M1 (m1-tables-v3), metadata hiệu lực và venue."""
from __future__ import annotations

import copy
import gzip
import json
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from src.m1.tables import projection as tables
from src.m1.s2 import integration as s2_integration
from src.m1.arxiv.kaggle.snapshot import file_sha256
from src.m1.arxiv.kaggle.index import reuse_or_build_venue_index
from test_semantic_scholar import paper as s2_paper


def corpus_metadata(arxiv_id="2501.02643", **overrides):
    """Metadata corpus như pha arXiv ghi (status partial, chưa có S2)."""
    value = {
        "contract_version": 2, "arxiv_id": arxiv_id, "mssv": "24120260", "status": "partial",
        "title": "Random  transverse\nand longitudinal field Ising chains",
        "authors": ["Tamás Petö", " Ferenc Iglói "],
        "submission_date": "2025-01-05T20:10:17Z", "revised_dates": ["2025-08-12"],
        "venue": None, "version_status": "resolved",
        "versions": [
            {"version": "v1", "versioned_id": arxiv_id + "v1",
             "date": "2025-01-05T20:10:17Z", "date_status": "verified"},
            {"version": "v2", "versioned_id": arxiv_id + "v2",
             "date": "2025-08-12", "date_status": "verified"},
        ],
        "missing_fields": [],
        "provenance": {"arxiv": None, "semantic_scholar": None,
                       "version_history": {"provider": "kaggle_snapshot"}},
    }
    value.update(overrides)
    return value


def s2_result(arxiv_id="2501.02643", *, status="found", **paper_fields):
    paper = None
    if status == "found":
        paper = s2_paper(arxiv_id)
        paper.update(paper_fields)
    return {"arxiv_id": arxiv_id, "status": status, "http_status": 200, "attempts": 1,
            "paper": paper, "error": None}


class TestNormalizers:
    @pytest.mark.parametrize("value, expected", [
        ("2025-01-05", "2025-01-05"),
        ("2025-01-05T20:10:17Z", "2025-01-05"),
        ("2025-01-05T23:30:00-02:00", "2025-01-06"),
        ("2025-01-05T20:10:17", "2025-01-05"),
        (None, None),
    ])
    def test_iso_dates_become_utc_calendar_days(self, value, expected):
        assert tables.normalize_iso_date(value) == expected

    @pytest.mark.parametrize("value", ["", "2025", "2025-13-01", "Jan 5 2025", 20250105])
    def test_non_iso_dates_are_rejected_not_truncated(self, value):
        with pytest.raises(ValueError):
            tables.normalize_iso_date(value)

    def test_text_whitespace_and_controls_collapse_but_latex_is_kept(self):
        raw = "FE\n \n $${}^\\textrm{ANN}$$\x0b\tANN  : model "
        assert tables.clean_text(raw) == "FE $${}^\\textrm{ANN}$$ ANN : model"
        assert tables.clean_text("Wrinkle in In$_2$Se$_3$") == "Wrinkle in In$_2$Se$_3$"
        assert tables.clean_text(" \n ") is None
        assert tables.text_needs_cleaning("a\nb") and not tables.text_needs_cleaning("a b")

    def test_author_null_and_empty_semantics_are_kept(self):
        assert tables.clean_authors(None) is None
        assert tables.clean_authors([]) == []
        assert tables.clean_authors([" A  B ", "\n", "C"]) == ["A B", "C"]

    @pytest.mark.parametrize("journal_ref, paper, expected", [
        ("Phys. Rev. B 111,\n 014201 (2025)", {"venue": "arXiv.org"},
         ("Phys. Rev. B 111, 014201 (2025)", "arxiv_journal_ref")),
        (None, {"journal": {"name": "Nature"}, "venue": "Nat."}, ("Nature", "s2_journal")),
        ("  ", {"journal": {"name": ""}, "venue": "NeurIPS"}, ("NeurIPS", "s2_venue")),
        (None, {"publicationVenue": {"name": "ICML"}}, ("ICML", "s2_publication_venue")),
        (None, None, (None, None)),
    ])
    def test_venue_priority(self, journal_ref, paper, expected):
        assert tables.select_venue(journal_ref, paper) == expected

    @pytest.mark.parametrize("paper, expected", [
        # Dạng thật của S2 cho preprint (2501.02642): cả ba nguồn đều là arXiv.
        ({"journal": {"name": "ArXiv", "volume": "abs/2501.02642"}, "venue": "arXiv.org",
          "publicationVenue": {"name": "arXiv.org"}}, (None, None)),
        ({"journal": {"name": "CoRR"}, "venue": "ArXiv"}, (None, None)),
        ({"journal": {"name": "ArXiv"}, "venue": "Neural Information Processing Systems"},
         ("Neural Information Processing Systems", "s2_venue")),
        ({"journal": {"name": "ArXiv"}, "publicationVenue": {"name": "ICML"}},
         ("ICML", "s2_publication_venue")),
        ({"journal": {"name": "Astronomy &amp; Astrophysics"}},
         ("Astronomy & Astrophysics", "s2_journal")),
        ({"journal": {"name": "M&amp;C 2025 &#38; more"}}, ("M&C 2025 & more", "s2_journal")),
        ({"journal": {"name": "ArXiv Journal of Robotics"}}, ("ArXiv Journal of Robotics", "s2_journal")),
    ])
    def test_s2_venue_placeholders_and_html_entities(self, paper, expected):
        assert tables.select_venue(None, paper) == expected

    def test_journal_ref_is_kept_verbatim_before_s2(self):
        assert tables.select_venue("A&amp;A 690, L5", {"journal": {"name": "ArXiv"}}) == (
            "A&amp;A 690, L5", "arxiv_journal_ref")

    @pytest.mark.parametrize("venue, code", [
        ("ArXiv", "paper_preprint_placeholder_venue"),
        ("arXiv.org", "paper_preprint_placeholder_venue"),
        ("Astronomy &amp; Astrophysics", "paper_html_entity_venue"),
    ])
    def test_validator_rejects_placeholder_and_entity_venues(self, venue, code):
        row = {"arxiv_id": "2501.02642", "title": "T", "authors": ["A"],
               "submission_date": "2025-01-05", "revised_dates": [], "venue": venue}
        report = tables.validate_tables([row], [])
        assert not report["is_valid"]
        assert report["issue_counts"] == {code: 1}


class TestEffectiveMetadata:
    def test_s2_found_completes_partial_corpus_metadata_without_mutating_it(self):
        meta = corpus_metadata()
        before = copy.deepcopy(meta)
        value = s2_integration.effective_metadata(meta, s2_result(venue="Phys. Rev. B"))
        assert meta == before
        assert value["status"] == "complete" and value["missing_fields"] == []
        assert value["s2_status"] == "found" and value["venue"] == "Phys. Rev. B"

    def test_s2_absent_or_not_found_uses_arxiv_evidence_only(self):
        for result, label in ((None, "missing"), (s2_result(status="not_found"), "not_found")):
            value = s2_integration.effective_metadata(corpus_metadata(), result)
            assert value["status"] == "complete" and value["s2_status"] == label

    def test_unverified_version_history_stays_partial(self):
        meta = corpus_metadata(revised_dates=["2025-08-13"])
        value = s2_integration.effective_metadata(meta, s2_result())
        assert value["status"] == "partial" and value["missing_fields"] == ["version_history"]

    def test_s2_identity_mismatch_is_rejected(self):
        with pytest.raises(Exception):
            s2_integration.effective_metadata(corpus_metadata(), s2_result("2501.99999"))


class TestRowsAndValidation:
    def test_paper_row_has_one_date_form_and_clean_text(self):
        row = tables.paper_row(corpus_metadata(), venue="J. Stat. Mech.")
        assert row == {
            "arxiv_id": "2501.02643",
            "title": "Random transverse and longitudinal field Ising chains",
            "authors": ["Tamás Petö", "Ferenc Iglói"],
            "submission_date": "2025-01-05", "revised_dates": ["2025-08-12"],
            "venue": "J. Stat. Mech.",
        }

    def test_reference_rows_merge_duplicate_edges_and_record_conflicts(self):
        items = [
            {"arxiv_id": "hep-th/9901001", "title": "Old\nstyle", "authors": None,
             "submission_date": None, "publication_date": "1999-01-04", "s2_paper_id": "a" * 40},
            {"arxiv_id": "hep-th/9901001", "title": "Different", "authors": ["X"],
             "publication_date": None, "s2_paper_id": "a" * 40},
            {"arxiv_id": None, "title": "No arXiv ID"},
            {"arxiv_id": "2401.00001", "title": "New", "authors": [], "s2_paper_id": None},
        ]
        conflicts = []
        rows = tables.reference_rows("2501.02643", items, conflicts=conflicts)
        assert [r["ref_arxiv_id"] for r in rows] == ["hep-th/9901001", "2401.00001"]
        assert rows[0]["ref_title"] == "Old style" and rows[0]["ref_authors"] == ["X"]
        assert rows[0]["ref_submission_date"] == "1999-01-04"
        assert conflicts == [{"arxiv_id": "2501.02643", "ref_arxiv_id": "hep-th/9901001",
                              "field": "ref_title", "kept": "Old style", "discarded": "Different"}]

    def test_validation_catches_every_known_defect_class(self):
        papers = [tables.paper_row(corpus_metadata(), venue=None),
                  dict(tables.paper_row(corpus_metadata(), venue=None)),
                  {"arxiv_id": "2501.02644v2", "title": "a\nb", "authors": [""],
                   "submission_date": "2025-01-05T00:00:00Z", "revised_dates": ["2025-02", "2025-01-01"],
                   "venue": None}]
        refs = [{"arxiv_id": "2501.09999", "ref_arxiv_id": "bad id", "ref_title": "t\n",
                 "ref_authors": None, "ref_submission_date": "2020", "ref_s2_id": None}] * 2
        report = tables.validate_tables(papers, refs, expected_ids=["2501.02643"])
        assert not report["is_valid"]
        assert set(report["issue_counts"]) >= {
            "paper_duplicate_arxiv_id", "paper_invalid_arxiv_id", "paper_unclean_title",
            "paper_invalid_authors", "paper_invalid_submission_date", "paper_invalid_revised_date",
            "paper_unsorted_revised_dates", "reference_citing_paper_missing",
            "reference_invalid_ref_arxiv_id", "reference_duplicate_edge",
            "reference_unclean_title", "reference_invalid_date"}

    def test_clean_tables_pass(self):
        papers = [tables.paper_row(corpus_metadata(), venue=None)]
        refs = tables.reference_rows("2501.02643", [{"arxiv_id": "2401.00001", "title": "T"}])
        assert tables.validate_tables(papers, refs, expected_ids=["2501.02643"])["is_valid"]


class TestParquetOutput:
    def test_keys_are_declared_and_enforced_not_null(self, tmp_path):
        papers = [tables.paper_row(corpus_metadata(), venue=None)]
        info = tables.write_table(papers, "papers", tmp_path / "papers.parquet")
        schema = pq.read_schema(tmp_path / "papers.parquet")
        assert not schema.field("arxiv_id").nullable and schema.field("venue").nullable
        assert info["rows"] == 1 and info["sha256"] == file_sha256(tmp_path / "papers.parquet")
        with pytest.raises(ValueError, match="NOT NULL"):
            tables.write_table([{**papers[0], "arxiv_id": None}], "papers", tmp_path / "bad.parquet")
        assert not (tmp_path / "bad.parquet").exists()

    def test_shards_share_one_schema_and_refuse_mixing(self, tmp_path):
        rows = tables.reference_rows("2501.02643", [{"arxiv_id": f"2401.{i:05d}"} for i in range(5)])
        shards = tables.write_table_shards(rows, "references", tmp_path / "data", rows_per_shard=2)
        assert [s["path"] for s in shards] == [f"data/references/part-{i:05d}.parquet" for i in range(3)]
        schemas = {str(pq.read_schema(tmp_path / s["path"])) for s in shards}
        assert len(schemas) == 1
        read = pq.read_schema(tmp_path / shards[0]["path"])
        assert [(f.name, f.nullable) for f in read] == [(f.name, f.nullable) for f in tables.references_schema()]
        assert sum(s["rows"] for s in shards) == 5
        with pytest.raises(FileExistsError):
            tables.write_table_shards(rows, "references", tmp_path / "data")


class TestVenueIndex:
    def write_snapshot(self, root: Path, records, compress=False):
        lines = b"".join(json.dumps(r).encode() + b"\n" for r in records) + b'{"id": broken\n'
        path = root / ("snapshot.json.gz" if compress else "snapshot.json")
        path.write_bytes(gzip.compress(lines) if compress else lines)
        return path, file_sha256(path)

    def test_journal_refs_are_read_offline_and_cached_by_snapshot_and_ids(self, tmp_path):
        records = [{"id": "2501.02643", "journal-ref": "Phys. Rev. B 111 (2025)"},
                   {"id": "2501.02644", "journal-ref": None},
                   {"id": "2501.02645", "journal-ref": "A"}, {"id": "2501.02645", "journal-ref": "B"},
                   {"id": "1999.00001", "journal-ref": "ignored"}]
        for compress in (False, True):
            root = tmp_path / str(compress)
            root.mkdir()
            snapshot, sha = self.write_snapshot(root, records, compress)
            ids = ["2501.02643", "2501.02644", "2501.02645", "2501.02646"]
            first = reuse_or_build_venue_index(snapshot, ids, root / "cache", sha)
            index = first["index"]
            assert not first["reused"]
            assert index["journal_refs"] == {"2501.02643": "Phys. Rev. B 111 (2025)", "2501.02644": None}
            assert index["diagnostics"] == {"missing_ids": ["2501.02646"],
                                            "duplicate_ids": ["2501.02645"], "malformed_lines": 1}
            again = reuse_or_build_venue_index(snapshot, list(reversed(ids)), root / "cache", sha)
            assert again["reused"] and again["index_path"] == first["index_path"]

    def test_wrong_snapshot_checksum_is_refused(self, tmp_path):
        snapshot, _ = self.write_snapshot(tmp_path, [{"id": "2501.02643"}])
        with pytest.raises(ValueError):
            reuse_or_build_venue_index(snapshot, ["2501.02643"], tmp_path / "cache", "0" * 64)
