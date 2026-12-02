"""Kiểm parser ngày Kaggle và chặn lịch sử thiếu provenance."""
from pathlib import Path
import tempfile
import unittest

from src.m1.arxiv.kaggle_discovery import _parse_iso_date
from src.m1.storage.corpus import CorpusStorage, StorageError


class TestKaggleDiscovery(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.store = CorpusStorage(self.root / "corpus")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_parse_iso_date(self):
        self.assertEqual(_parse_iso_date("2025-08-15"), "2025-08-15")
        self.assertEqual(_parse_iso_date("2025-08-15T12:00:00Z"), "2025-08-15")
        self.assertEqual(_parse_iso_date("Mon, 2 Apr 2007 19:18:42 GMT"), "2007-04-02")
        self.assertIsNone(_parse_iso_date("invalid-date"))
        self.assertIsNone(_parse_iso_date(None))

    def test_paper_row_rejects_kaggle_history_without_snapshot_provenance(self):
        from src.m1.arxiv import history as arxiv_history
        snap = {
            "mssv": "24120010",
            "arxiv_id": "2508.07872",
            "status": "found",
            "version_status": "resolved",
            "version_ids": ["2508.07872v1", "2508.07872v2"],
            "latest_version_id": "2508.07872v2",
            "title": "Kaggle Multi-version Paper",
            "authors": ["Author A"],
            "published": "2025-08-01",
            "updated": "2025-08-03",
            "revised_dates": ["2025-08-03"],
            "missing_fields": [],
            "comments": None,
            "abstract": None,
            "is_withdrawn": False,
        }
        self.store.record_discovery(snap)
        meta = self.store.read_metadata("24120010", "2508.07872")
        meta["revised_dates"] = snap["revised_dates"]
        meta["versions"][1]["date"] = snap["revised_dates"][0]
        meta["versions"][1]["date_status"] = "verified"
        meta["provenance"]["version_history"] = {
            "provider": "kaggle_snapshot",
            "query_identifier": "2508.07872",
            "retrieved_at": "2026-11-09T00:00:00Z",
            "snapshot": snap["revised_dates"],
        }
        self.store.save_metadata("24120010", "2508.07872", meta)
        # Không có m1-kaggle-reconcile-v2: không được xem là lịch sử đã xác minh.
        with self.assertRaisesRegex(StorageError, "unverified revision history"):
            arxiv_history.paper_row(self.store, "24120010", "2508.07872")

        # Có chính sách nhưng thiếu checksum snapshot/index: bị từ chối là provenance sai.
        meta["provenance"]["version_history"]["provenance_policy"] = "m1-kaggle-reconcile-v2"
        self.store.save_metadata("24120010", "2508.07872", meta)
        with self.assertRaisesRegex(StorageError, "Kaggle history provenance"):
            arxiv_history.paper_row(self.store, "24120010", "2508.07872")

if __name__ == "__main__":
    unittest.main()
