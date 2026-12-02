import tempfile
from pathlib import Path
import unittest

from src.m1.tables.export import export_to_parquet, validate_exported_tables


class TestExportTables(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.td.cleanup()

    def test_validate_exported_tables_nullable_semantics(self):
        """R1: validate_exported_tables correctly accepts None, [], and list[str]."""
        # Valid cases with None and []
        papers = [
            {"arxiv_id": "2508.07871", "title": "P1", "authors": None, "submission_date": "2025-08-01", "revised_dates": None, "venue": None},
            {"arxiv_id": "2508.07872", "title": "P2", "authors": [], "submission_date": "2025-08-01", "revised_dates": [], "venue": None},
            {"arxiv_id": "2508.07873", "title": "P3", "authors": ["Alice"], "submission_date": "2025-08-01", "revised_dates": ["2025-08-02"], "venue": "NeurIPS"},
        ]
        refs = [
            {"arxiv_id": "2508.07871", "ref_arxiv_id": "2101.00001", "ref_title": "R1", "ref_authors": None, "ref_submission_date": None, "ref_s2_id": "s1"},
            {"arxiv_id": "2508.07872", "ref_arxiv_id": "2101.00002", "ref_title": "R2", "ref_authors": [], "ref_submission_date": None, "ref_s2_id": "s2"},
            {"arxiv_id": "2508.07873", "ref_arxiv_id": "2101.00003", "ref_title": "R3", "ref_authors": ["Bob"], "ref_submission_date": "2021-01-01", "ref_s2_id": "s3"},
        ]
        val = validate_exported_tables(papers, refs)
        self.assertTrue(val["is_valid"])
        self.assertEqual(val["total_papers"], 3)
        self.assertEqual(val["total_references"], 3)

        # Invalid cases: non-list non-null authors
        bad_papers = [{"arxiv_id": "2508.07871", "title": "P1", "authors": "Alice", "submission_date": "2025-08-01", "revised_dates": [], "venue": None}]
        val_bad = validate_exported_tables(bad_papers, refs)
        self.assertFalse(val_bad["is_valid"])
        self.assertTrue(any("authors must be a list or None" in i for i in val_bad["issues"]))

        # Invalid cases: non-string elements in list
        bad_papers2 = [{"arxiv_id": "2508.07871", "title": "P1", "authors": [123], "submission_date": "2025-08-01", "revised_dates": [], "venue": None}]
        val_bad2 = validate_exported_tables(bad_papers2, refs)
        self.assertFalse(val_bad2["is_valid"])
        self.assertTrue(any("authors elements must be strings" in i for i in val_bad2["issues"]))

        # Invalid references: non-list non-null ref_authors
        bad_refs = [{"arxiv_id": "2508.07871", "ref_arxiv_id": "2101.00001", "ref_title": "R1", "ref_authors": 123, "ref_submission_date": None, "ref_s2_id": "s1"}]
        val_bad_ref = validate_exported_tables(papers, bad_refs)
        self.assertFalse(val_bad_ref["is_valid"])
        self.assertTrue(any("ref_authors must be a list or None" in i for i in val_bad_ref["issues"]))

    def test_export_to_parquet_creates_file(self):
        records = [{"arxiv_id": "2508.07872", "title": "Test"}]
        out_path = Path(self.td.name) / "test.parquet"
        export_to_parquet(records, out_path)
        self.assertTrue(out_path.exists() or out_path.with_suffix(".jsonl").exists())

    def test_reference_rows_require_exported_source_paper(self):
        result = validate_exported_tables([], [{
            "arxiv_id": "2508.07872", "ref_arxiv_id": "2101.00001", "ref_title": None,
            "ref_authors": None, "ref_submission_date": None, "ref_s2_id": None,
        }])
        self.assertFalse(result["is_valid"])
        self.assertTrue(any("source paper is absent" in issue for issue in result["issues"]))


if __name__ == "__main__":
    unittest.main()
