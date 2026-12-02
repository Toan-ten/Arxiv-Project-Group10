"""Kiểm cấu hình S2, sao lưu archive cohort và đếm bài hoàn tất M1.

Các ca S2 chạy trong batch arXiv đã bỏ cùng đường S2 trong pha arXiv; S2 429 được
kiểm ở pha S2 riêng (tests/test_m1_phases.py, tests/test_s2_batch_optimization.py).
"""
import io
import json
import os
from pathlib import Path
import shutil
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch
from typing import Tuple

from src.m1.s2 import integration as adapter
from src.m1.s2 import client as s2
from src.m1.runtime.cohort import cohort_pairs
from src.m1.runtime.cohort_runner import FastProductionRunner
from src.m1.storage.corpus import arxiv_id_to_folder_key

import test_pipeline as fx

PAIR = ("24120260", "2501.02642")
OTHER = ("24120260", "2501.02643")
THIRD = ("24120260", "2501.02644")


class TestSemanticScholar429Qualification(unittest.TestCase):
    sleep = fx.PipelineTests.sleep
    open_response = fx.PipelineTests.open_response
    manifest = fx.PipelineTests.manifest
    paper_path = fx.PipelineTests.paper_path

    @staticmethod
    def write_fresh_metadata(paper_dir, mssv="24120010", arxiv_id="2508.07872"):
        retrieved_at = "2026-11-09T00:00:00+00:00"
        payload = {
            "contract_version": 2, "arxiv_id": arxiv_id, "mssv": mssv,
            "status": "partial", "title": "Paper", "authors": ["Author"],
            "submission_date": "2025-08-01", "revised_dates": [], "venue": None,
            "version_status": "resolved", "versions": [{"version": "v1",
                "versioned_id": f"{arxiv_id}v1", "date": "2025-08-01",
                "date_status": "verified"}], "missing_fields": [],
            "provenance": {
                "arxiv": {"query_identifier": arxiv_id, "retrieved_at": retrieved_at,
                    "snapshot": {"mssv": mssv, "arxiv_id": arxiv_id, "status": "found"}},
                "semantic_scholar": None, "version_history": {"provider": "arxiv_atom_versioned"},
            },
        }
        (paper_dir / "metadata.json").write_text(json.dumps(payload), encoding="utf-8")

    def setUp(self):
        fx.PipelineTests.setUp(self)
        self.s2_outcomes = []
        self.s2_requests = []
        self.s2_starts = []
        self.transport = Mock()
        self.transport.open.side_effect = self._s2_open

        patches = [
            patch.object(s2, "_opener", self.transport),
            patch.object(s2.time, "monotonic", lambda: self.now),
            patch.object(s2.time, "sleep", self.sleep),
            patch.dict(os.environ, {"SEMANTIC_SCHOLAR_API_KEY": ""}),
            patch.object(socket, "create_connection", side_effect=AssertionError("Real network forbidden")),
            patch.object(socket.socket, "connect", side_effect=AssertionError("Real network forbidden")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._close_remaining)

    def _close_remaining(self):
        for outcome in self.outcomes + self.s2_outcomes:
            if hasattr(outcome, "close"):
                outcome.close()

    def _s2_open(self, request, timeout):
        self.s2_starts.append(self.now)
        self.s2_requests.append(request)
        self.assertTrue(self.s2_outcomes, "Unexpected S2 request without outcome queued")
        val = self.s2_outcomes.pop(0)
        if isinstance(val, BaseException):
            raise val
        return val

    def test_s2_configuration_parameter_validation(self):
        """Verify that max_attempts, min_interval, max_retry_wait, backoff_base, backoff_cap
        are all accepted, validated, and normalized by s2_integration.configuration().
        """
        valid_cfg = {
            "timeout": 30.0,
            "max_attempts": 5,
            "min_interval": 3.5,
            "reference_limit": 100,
            "max_retry_wait": 300.0,
            "backoff_base": 5.0,
            "backoff_cap": 60.0,
        }
        res = adapter.configuration(valid_cfg)
        self.assertEqual(res["max_attempts"], 5)
        self.assertEqual(res["min_interval"], 3.5)
        self.assertEqual(res["max_retry_wait"], 300.0)
        self.assertEqual(res["backoff_base"], 5.0)
        self.assertEqual(res["backoff_cap"], 60.0)

        # max_attempts must be >= 1 integer
        with self.assertRaises(ValueError):
            adapter.configuration(dict(valid_cfg, max_attempts=0))
        with self.assertRaises(ValueError):
            adapter.configuration(dict(valid_cfg, max_attempts="5"))

        # min_interval must be positive finite float/int
        with self.assertRaises(ValueError):
            adapter.configuration(dict(valid_cfg, min_interval=-1.0))
        with self.assertRaises(ValueError):
            adapter.configuration(dict(valid_cfg, min_interval=0.0))

        # max_retry_wait must be positive finite float/int
        with self.assertRaises(ValueError):
            adapter.configuration(dict(valid_cfg, max_retry_wait=-5.0))

        # backoff_base must not exceed backoff_cap
        with self.assertRaises(ValueError):
            adapter.configuration(dict(valid_cfg, backoff_base=70.0, backoff_cap=60.0))

    def _create_mock_valid_archive(self, runner: FastProductionRunner, number: int = 151) -> Tuple[Path, str]:
        """Helper to create a cryptographically valid readable tar.gz archive with sidecars on Drive."""
        import tarfile, io
        arch_dir = runner.archives_dir
        arch_dir.mkdir(parents=True, exist_ok=True)
        arch_name = f"cohort_{number:04d}_corpus.tar.gz"
        arch_path = arch_dir / arch_name

        tar_stream = io.BytesIO()
        with tarfile.open(fileobj=tar_stream, mode="w:gz") as tar:
            data = b"dummy latex content for backup testing"
            ti = tarfile.TarInfo("test_paper/main.tex")
            ti.size = len(data)
            tar.addfile(ti, io.BytesIO(data))
        arch_path.write_bytes(tar_stream.getvalue())
        orig_sha = runner._compute_sha256(arch_path)

        sha_path = arch_dir / f"{arch_name}.sha256"
        sha_path.write_text(f"{orig_sha}  {arch_name}\n", encoding="utf-8")

        manifest_path = arch_dir / f"cohort_{number:04d}_corpus.manifest.json"
        manifest_path.write_text(json.dumps({
            "cohort_number": number,
            "archive_filename": arch_name,
            "archive_sha256": orig_sha,
            "archive_state": "checkpoint_partial",
        }), encoding="utf-8")
        return arch_path, orig_sha

    def test_backup_cohort_archive_reuses_backup_when_archive_is_unchanged(self):
        """Repeated backups of identical bytes reuse the verified immutable copy."""
        local_dir = Path(tempfile.mkdtemp(prefix="test_local_"))
        drive_dir = Path(tempfile.mkdtemp(prefix="test_drive_"))
        self.addCleanup(lambda: shutil.rmtree(local_dir, ignore_errors=True))
        self.addCleanup(lambda: shutil.rmtree(drive_dir, ignore_errors=True))

        runner = FastProductionRunner(local_dir, drive_dir, timeout=15.0)
        arch_path, orig_sha = self._create_mock_valid_archive(runner, 151)

        b1 = runner.backup_cohort_archive(151)
        self.assertIsNotNone(b1)
        b2 = runner.backup_cohort_archive(151)
        self.assertIsNotNone(b2)

        self.assertEqual(b1["backup_archive"], b2["backup_archive"])
        self.assertTrue(b2.get("reused"))
        p1 = Path(b1["backup_archive"])
        p2 = Path(b2["backup_archive"])
        self.assertTrue(p1.exists(), "First backup archive must exist")
        self.assertTrue(p2.exists(), "Second backup archive must exist simultaneously")
        self.assertEqual(runner._compute_sha256(p1), orig_sha)
        self.assertEqual(runner._compute_sha256(p2), orig_sha)

    def test_backup_cohort_archive_same_mtime_and_hash_reuses_copy(self):
        """Same mtime and same content do not create a redundant generation."""
        local_dir = Path(tempfile.mkdtemp(prefix="test_local_"))
        drive_dir = Path(tempfile.mkdtemp(prefix="test_drive_"))
        self.addCleanup(lambda: shutil.rmtree(local_dir, ignore_errors=True))
        self.addCleanup(lambda: shutil.rmtree(drive_dir, ignore_errors=True))

        runner = FastProductionRunner(local_dir, drive_dir, timeout=15.0)
        arch_path, orig_sha = self._create_mock_valid_archive(runner, 151)

        fixed_mtime = 1700000000
        os.utime(arch_path, (fixed_mtime, fixed_mtime))

        b1 = runner.backup_cohort_archive(151)
        os.utime(arch_path, (fixed_mtime, fixed_mtime))
        b2 = runner.backup_cohort_archive(151)

        self.assertIn("1700000000", Path(b1["backup_archive"]).name)
        self.assertIn("1700000000", Path(b2["backup_archive"]).name)
        self.assertEqual(b1["backup_archive"], b2["backup_archive"])
        self.assertTrue(b2.get("reused"))
        self.assertTrue(Path(b1["backup_archive"]).exists())
        self.assertTrue(Path(b2["backup_archive"]).exists())

    def test_backup_cohort_archive_never_overwrites_existing_backup_file(self):
        """3. Existing backup files are never overwritten even if collision occurs."""
        local_dir = Path(tempfile.mkdtemp(prefix="test_local_"))
        drive_dir = Path(tempfile.mkdtemp(prefix="test_drive_"))
        self.addCleanup(lambda: shutil.rmtree(local_dir, ignore_errors=True))
        self.addCleanup(lambda: shutil.rmtree(drive_dir, ignore_errors=True))

        runner = FastProductionRunner(local_dir, drive_dir, timeout=15.0)
        arch_path, orig_sha = self._create_mock_valid_archive(runner, 151)

        mtime = int(arch_path.stat().st_mtime)
        short_sha = orig_sha[:12]
        colliding_tar = runner.archives_dir / f"cohort_0151_corpus.bak_{mtime}_{short_sha}.tar.gz"
        colliding_content = b"pre-existing unmodifiable backup content"
        colliding_tar.write_bytes(colliding_content)

        b = runner.backup_cohort_archive(151)
        self.assertIsNotNone(b)
        self.assertNotEqual(b["backup_archive"], str(colliding_tar))
        self.assertEqual(colliding_tar.read_bytes(), colliding_content, "Pre-existing backup must remain untouched")
        self.assertTrue(Path(b["backup_archive"]).exists())

    def test_backup_cohort_archive_sidecars_match_digest_and_name(self):
        """4. Each backup has a matching SHA-256 sidecar and validated manifest sidecar."""
        local_dir = Path(tempfile.mkdtemp(prefix="test_local_"))
        drive_dir = Path(tempfile.mkdtemp(prefix="test_drive_"))
        self.addCleanup(lambda: shutil.rmtree(local_dir, ignore_errors=True))
        self.addCleanup(lambda: shutil.rmtree(drive_dir, ignore_errors=True))

        runner = FastProductionRunner(local_dir, drive_dir, timeout=15.0)
        arch_path, orig_sha = self._create_mock_valid_archive(runner, 151)

        b = runner.backup_cohort_archive(151)
        backup_tar = Path(b["backup_archive"])
        backup_sha = Path(b["backup_sha256_file"])
        backup_manifest = Path(b["backup_manifest_file"])

        self.assertTrue(backup_sha.exists())
        sha_text = backup_sha.read_text(encoding="utf-8")
        self.assertIn(f"{orig_sha}  {backup_tar.name}", sha_text)

        self.assertTrue(backup_manifest.exists())
        mf_data = json.loads(backup_manifest.read_text(encoding="utf-8"))
        self.assertEqual(mf_data["archive_filename"], backup_tar.name)
        self.assertEqual(mf_data["archive_sha256"], orig_sha)
        self.assertTrue(mf_data.get("is_backup"))

    def test_backup_cohort_archive_fails_closed_on_corrupt_or_mismatched_sidecar(self):
        """5. A corrupted or mismatched sidecar causes a clear failure without leaving partial backup files."""
        local_dir = Path(tempfile.mkdtemp(prefix="test_local_"))
        drive_dir = Path(tempfile.mkdtemp(prefix="test_drive_"))
        self.addCleanup(lambda: shutil.rmtree(local_dir, ignore_errors=True))
        self.addCleanup(lambda: shutil.rmtree(drive_dir, ignore_errors=True))

        runner = FastProductionRunner(local_dir, drive_dir, timeout=15.0)
        arch_path, orig_sha = self._create_mock_valid_archive(runner, 151)

        # A. Corrupt sha256 sidecar
        sha_file = runner.archives_dir / "cohort_0151_corpus.tar.gz.sha256"
        sha_file.write_text("0123456789abcdef" * 4 + "  cohort_0151_corpus.tar.gz\n", encoding="utf-8")

        with self.assertRaises(ValueError) as cm:
            runner.backup_cohort_archive(151)
        self.assertIn("Original sha256 sidecar is corrupt or mismatched", str(cm.exception))

        # Ensure no dangling backup files created
        backup_files = list(runner.archives_dir.glob("*.bak_*"))
        self.assertEqual(backup_files, [], "Fail-closed must leave zero backup files")

        # B. Corrupt manifest sidecar
        sha_file.write_text(f"{orig_sha}  cohort_0151_corpus.tar.gz\n", encoding="utf-8")
        manifest_file = runner.archives_dir / "cohort_0151_corpus.manifest.json"
        manifest_file.write_text(json.dumps({"archive_sha256": "bad_sha", "cohort_number": 151}), encoding="utf-8")

        with self.assertRaises(ValueError) as cm:
            runner.backup_cohort_archive(151)
        self.assertIn("Original manifest sidecar archive_sha256 mismatch", str(cm.exception))

        backup_files = list(runner.archives_dir.glob("*.bak_*"))
        self.assertEqual(backup_files, [])

    def test_backup_cohort_archive_readable_after_primary_replaced(self):
        """6. Historical backup remains readable after the primary archive is replaced."""
        import tarfile
        local_dir = Path(tempfile.mkdtemp(prefix="test_local_"))
        drive_dir = Path(tempfile.mkdtemp(prefix="test_drive_"))
        self.addCleanup(lambda: shutil.rmtree(local_dir, ignore_errors=True))
        self.addCleanup(lambda: shutil.rmtree(drive_dir, ignore_errors=True))

        runner = FastProductionRunner(local_dir, drive_dir, timeout=15.0)
        arch_path, orig_sha = self._create_mock_valid_archive(runner, 151)

        b = runner.backup_cohort_archive(151)
        backup_tar = Path(b["backup_archive"])

        # Replace primary archive with completely new content
        arch_path.write_bytes(b"completely different primary archive content")
        self.assertNotEqual(runner._compute_sha256(arch_path), orig_sha)

        # Historical backup remains valid, untouched and extractable
        self.assertEqual(runner._compute_sha256(backup_tar), orig_sha)
        with tarfile.open(backup_tar, "r:gz") as tar:
            members = tar.getnames()
            self.assertIn("test_paper/main.tex", members)
            f = tar.extractfile("test_paper/main.tex")
            self.assertEqual(f.read(), b"dummy latex content for backup testing")

    def test_count_m1_completed_papers_integration_with_s2_stages(self):
        """BUG-009: Test count_m1_completed_papers integration across multi-stage M1 states."""
        local_dir = Path(tempfile.mkdtemp(prefix="test_local_"))
        drive_dir = Path(tempfile.mkdtemp(prefix="test_drive_"))
        self.addCleanup(lambda: shutil.rmtree(local_dir, ignore_errors=True))
        self.addCleanup(lambda: shutil.rmtree(drive_dir, ignore_errors=True))

        runner = FastProductionRunner(local_dir, drive_dir, timeout=15.0)
        c151_pairs = cohort_pairs(151)
        store = runner.store

        # 1. Initially, all 100 papers are missing/unprocessed
        init_stats = runner.count_m1_completed_papers(151)
        self.assertEqual(init_stats["found_m1_complete"], 0)
        self.assertEqual(init_stats["confirmed_not_found"], 0)
        self.assertEqual(init_stats["unprocessed"], 100)
        self.assertEqual(init_stats["integrity_failures"], 0)
        self.assertEqual(init_stats["discovery_failed"], 0)
        self.assertFalse(init_stats["is_cohort_complete"])

        # 2. Papers 0..3 (4 papers): Complete M1 (source + S2 metadata + S2 references)
        #    Papers 4..8 (5 papers): Source complete, but S2 metadata & references pending
        #    Paper 9: Negative discovery confirmed (not_found on arXiv)
        def _write_paper(mssv, aid, complete_m1=True):
            store.record_discovery({
                "mssv": mssv,
                "arxiv_id": aid,
                "status": "found",
                "version_status": "resolved",
                "version_ids": [f"{aid}v1"],
                "latest_version_id": f"{aid}v1",
                "title": f"Paper Title {aid}",
                "authors": ["Author One"],
                "published": "2025-08-01",
                "updated": "2025-08-01",
                "missing_fields": [],
            })
            dest = store.begin_version(mssv, aid, "v1")
            dest.mkdir(parents=True, exist_ok=True)
            content = b"\\documentclass{article}\\begin{document}Hello\\end{document}\n"
            (dest / "main.tex").write_bytes(content)
            store.record_source_result({
                "mssv": mssv,
                "arxiv_id": aid,
                "versioned_id": f"{aid}v1",
                "status": "success",
                "files": ["main.tex"],
                "downloaded_bytes": len(content),
                "error": None,
            })
            if complete_m1:
                meta = store.read_metadata(mssv, aid)
                meta["status"] = "complete"
                meta["title"] = f"Paper Title {aid}"
                meta["authors"] = ["Author One"]
                meta["submission_date"] = "2025-08-01"
                meta["revised_dates"] = []
                meta["venue"] = "NeurIPS"
                meta["missing_fields"] = []
                meta["version_status"] = "resolved"
                meta["versions"] = [{"version": "v1", "versioned_id": f"{aid}v1", "date": "2025-08-01", "date_status": "verified"}]
                meta["provenance"]["semantic_scholar"] = {
                    "query_identifier": aid,
                    "s2_paper_id": f"s2_{aid}",
                    "retrieved_at": "2025-08-01T00:00:00Z",
                    "snapshot": {"arxiv_id": aid, "status": "found"},
                }
                store.save_metadata(mssv, aid, meta)

                refs = store.read_references(mssv, aid)
                refs["status"] = "complete"
                refs["provenance"]["query_identifier"] = aid
                refs["provenance"]["retrieved_at"] = "2025-08-01T00:00:00Z"
                refs["coverage"] = {
                    "complete": True,
                    "continuation": None,
                    "reported_total": 1,
                    "retrieved_count": 1,
                }
                refs["items"] = [{
                    "arxiv_id": "2101.00001",
                    "title": "Ref Title",
                    "authors": ["Author Two"],
                    "submission_date": "2021-01-01",
                    "publication_date": "2021-01-01",
                    "year": 2021,
                    "venue": "ICML",
                    "s2_paper_id": f"s2_ref_{aid}",
                    "missing_fields": [],
                    "raw": {},
                }]
                store.save_references(mssv, aid, refs)

        for idx in range(4):
            mssv, aid = c151_pairs[idx]
            _write_paper(mssv, aid, complete_m1=True)

        for idx in range(4, 9):
            mssv, aid = c151_pairs[idx]
            _write_paper(mssv, aid, complete_m1=False)

        # Paper 9: negative discovery
        mssv9, aid9 = c151_pairs[9]
        store.record_discovery({
            "mssv": mssv9,
            "arxiv_id": aid9,
            "status": "not_found",
            "version_status": "not_applicable",
            "version_ids": [],
            "latest_version_id": None,
            "title": None,
            "authors": None,
            "published": None,
            "updated": None,
            "missing_fields": [],
        })

        # Verify counts:
        # found_m1_complete: 4 (papers 0..3)
        # confirmed_not_found: 1 (paper 9)
        # unprocessed: 5 (papers 4..8) + 90 (unprocessed papers 10..99) = 95
        # integrity_failures: 0
        # discovery_failed: 0
        # is_cohort_complete: False
        stats = runner.count_m1_completed_papers(151)
        self.assertEqual(stats["found_m1_complete"], 4)
        self.assertEqual(stats["confirmed_not_found"], 1)
        self.assertEqual(stats["unprocessed"], 95)
        self.assertEqual(stats["integrity_failures"], 0)
        self.assertEqual(stats["discovery_failed"], 0)
        self.assertFalse(stats["is_cohort_complete"])

        # Source count must be exactly 10 (9 with TeX + 1 not_found)
        self.assertEqual(runner.count_source_completed_papers(151), 10)

        # 3. Test integrity failure detection: tamper paper 0 main.tex
        p0_tex = runner.corpus_dir / arxiv_id_to_folder_key(c151_pairs[0][1]) / "v1" / "main.tex"
        p0_tex.write_bytes(b"tampered content")

        tampered_stats = runner.count_m1_completed_papers(151)
        self.assertEqual(tampered_stats["integrity_failures"], 1)
        self.assertEqual(tampered_stats["found_m1_complete"], 3)
        self.assertFalse(tampered_stats["is_cohort_complete"])
