"""Offline qualification for independent M1 phase checkpoints and reconciliation."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.m1.config import M1Config
from src.m1.storage.layout import DriveLayout
from src import m1_phases
from src.m1.s2 import client as semantic_scholar
from src.m1.runtime.cohort import cohort_pairs
from src.m1.runtime.cohort_runner import FastProductionRunner
from src.m1.storage.corpus import _atomic_json


MSSV = "24120260"
STAMP = "2026-11-11T00:00:00Z"


def _metadata(arxiv_id: str, *, found: bool) -> dict:
    paper = None
    if found:
        from test_semantic_scholar import paper as fixture_paper

        paper = fixture_paper(arxiv_id)
    return {
        "arxiv_id": arxiv_id,
        "status": "found" if found else "not_found",
        "http_status": 200,
        "attempts": 1,
        "paper": paper,
        "error": None,
    }


def _references(arxiv_id: str, *, found: bool) -> dict:
    if found:
        return {
            "contract_version": 2,
            "arxiv_id": arxiv_id,
            "status": "complete",
            "provenance": {
                "provider": "semantic_scholar",
                "query_identifier": "ARXIV:" + arxiv_id,
                "s2_paper_id": None,
                "retrieved_at": STAMP,
            },
            "coverage": {
                "complete": True,
                "continuation": None,
                "reported_total": 0,
                "retrieved_count": 0,
            },
            "items": [],
            "error": None,
        }
    return {
        "contract_version": 2,
        "arxiv_id": arxiv_id,
        "status": "not_found",
        "provenance": {
            "provider": "semantic_scholar",
            "query_identifier": "ARXIV:" + arxiv_id,
            "s2_paper_id": None,
            "retrieved_at": STAMP,
        },
        "coverage": {
            "complete": False,
            "continuation": None,
            "reported_total": None,
            "retrieved_count": 0,
        },
        "items": [],
        "error": {
            "type": "http_error",
            "message": "not_found",
            "http_status": 404,
            "attempts": 1,
            "offset": 0,
        },
    }


class TestMemberSelection(unittest.TestCase):
    def test_full_and_pilot_selections_are_stable_and_share_one_group_fingerprint(self):
        full = m1_phases.build_member_selection(MSSV)
        pilot = m1_phases.build_member_selection(MSSV, 1)
        self.assertEqual((len(full["cohorts"]), len(full["pairs"])), (50, 5000))
        self.assertEqual((pilot["cohorts"], len(pilot["pairs"])), ([full["cohorts"][0]], 100))
        self.assertEqual(pilot["pairs"], full["pairs"][:100])
        self.assertEqual(full["group_fingerprint"], pilot["group_fingerprint"])
        expected = hashlib.sha256(
            json.dumps(full["pairs"], ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest()
        self.assertEqual(full["fingerprint"], expected)

    def test_writer_lock_covers_subset_and_full_assignment(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "drive" / MSSV
            root.mkdir(parents=True)
            full = m1_phases.build_member_selection(MSSV)
            pilot = m1_phases.build_member_selection(MSSV, 1)
            with m1_phases._member_writer_lock(root, full):
                with self.assertRaisesRegex(m1_phases.M1PhaseError, "lock"):
                    with m1_phases._member_writer_lock(root, pilot):
                        pass

    def test_incompatible_checkpoint_for_same_scope_is_reported_and_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "drive" / MSSV
            root.mkdir(parents=True)
            selection = m1_phases.build_member_selection(MSSV, 1)
            prior_root = m1_phases._persist_selection(root, selection)
            prior_bytes = (prior_root / "selection.json").read_bytes()
            changed = dict(selection, fingerprint="0" * 64)
            with self.assertRaisesRegex(m1_phases.M1PhaseError, "fingerprint khác"):
                m1_phases._persist_selection(root, changed)
            self.assertEqual((prior_root / "selection.json").read_bytes(), prior_bytes)


class TestIndependentS2Phase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.drive = self.base / "drive" / MSSV
        self.local = self.base / "local" / MSSV
        self.selection = m1_phases.build_member_selection(MSSV, 1)
        self.first_id = self.selection["pairs"][0][1]
        self.metadata_calls = []
        self.metadata_batches = []
        self.reference_calls = []
        self.first_response_is_429 = True

        def fetch_metadata(ids, **_kwargs):
            self.assertLessEqual(len(ids), M1Config().s2.metadata_batch_size)
            self.metadata_batches.append(list(ids))
            self.metadata_calls.extend(ids)
            if self.first_id in ids and self.first_response_is_429:
                self.first_response_is_429 = False
                return [{
                    "arxiv_id": arxiv_id,
                    "status": "rate_limited",
                    "http_status": 429,
                    "attempts": 1,
                    "paper": None,
                    "error": "rate limited fixture",
                } for arxiv_id in ids]
            return [_metadata(arxiv_id, found=False) for arxiv_id in ids]

        def fetch_references(arxiv_id, **_kwargs):
            self.reference_calls.append(arxiv_id)
            return _references(arxiv_id, found=False)

        self.patches = [
            patch.object(semantic_scholar, "RateLimiter", return_value=object()),
            patch.object(semantic_scholar, "fetch_metadata", side_effect=fetch_metadata),
            patch.object(semantic_scholar, "fetch_references", side_effect=fetch_references),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def run_s2(self, **options):
        api_key = options.pop("semantic_scholar_api_key", "offline-s2-fixture-key")
        # Các ca này kiểm đường phân trang và tắt tự tiếp tục trừ khi ca bật rõ.
        options.setdefault("budget_seconds", 60)
        options.setdefault("auto_resume_429", False)
        options.setdefault("reference_strategy", "paginated")
        return m1_phases.run_m1_s2_member(
            MSSV,
            drive_root=self.drive,
            local_root=self.local,
            cohort_limit=1,
            semantic_scholar_api_key=api_key,
            config=M1Config.from_options(**options),
        )

    def test_s2_requires_key_before_creating_phase_state(self):
        with patch.object(m1_phases, "FastProductionRunner") as runner_class:
            with self.assertRaisesRegex(ValueError, "SEMANTIC_SCHOLAR_API_KEY"):
                self.run_s2(semantic_scholar_api_key=" ")
        runner_class.assert_not_called()
        self.assertFalse(DriveLayout(self.drive).checkpoints.exists())

    def _failed_references_429(self, arxiv_id):
        return {
            "contract_version": 2,
            "arxiv_id": arxiv_id,
            "status": "failed",
            "provenance": {
                "provider": "semantic_scholar",
                "query_identifier": "ARXIV:" + arxiv_id,
                "s2_paper_id": None,
                "retrieved_at": STAMP,
            },
            "coverage": {
                "complete": False,
                "continuation": {"offset": 0},
                "reported_total": None,
                "retrieved_count": 0,
            },
            "items": [],
            "error": {
                "type": "rate_limited", "message": "http_429",
                "http_status": 429, "attempts": 1, "offset": 0,
            },
        }

    def test_s2_before_arxiv_stops_on_429_then_resumes_without_arxiv_or_duplicate_ids(self):
        with patch.object(semantic_scholar, "_key_from_environment", return_value="offline-s2-fixture-key"):
            first = self.run_s2()
            self.assertTrue(first["stopped"])
            self.assertEqual(first["stop_reason"]["http_status"], 429)
            self.assertEqual(len(self.metadata_calls), 50)
            self.assertEqual(self.metadata_calls[0], self.first_id)
            self.assertEqual(self.reference_calls, [])
            self.assertFalse(any(self.local.rglob("manifest.json")))

            second = self.run_s2()

        self.assertFalse(second["stopped"])
        self.assertEqual(second["selection_fingerprint"], self.selection["fingerprint"])
        self.assertEqual(second["metadata_complete"], 100)
        self.assertEqual(second["references_complete"], 100)
        self.assertEqual(self.metadata_calls.count(self.first_id), 2)
        self.assertEqual(len(self.metadata_calls), 150)
        self.assertEqual([len(batch) for batch in self.metadata_batches], [50, 50, 50])
        self.assertEqual(len(self.reference_calls), 100)
        checkpoint = (
            DriveLayout(self.drive).checkpoint_dir(self.selection)
            / "s2" / "cohort_0151" / "checkpoint.json"
        )
        saved = json.loads(checkpoint.read_text(encoding="utf-8"))
        self.assertEqual(saved["status"], "complete")
        self.assertEqual(saved["papers"][self.first_id]["metadata_status"], "not_found")
        metadata_file = checkpoint.parent / "papers" / (self.first_id.replace(".", "-") + "/metadata.json")
        metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
        self.assertEqual(metadata["history"][0]["status"], "rate_limited")

    def test_bounded_auto_resume_after_references_429_uses_verified_checkpoint(self):
        first_429 = {"value": True}
        resume_snapshots = []
        self.first_response_is_429 = False

        def fetch_references(arxiv_id, **kwargs):
            resume = kwargs.get("resume_from")
            if resume is not None:
                resume_snapshots.append(resume)
            if arxiv_id == self.first_id and first_429["value"]:
                first_429["value"] = False
                return self._failed_references_429(arxiv_id)
            return _references(arxiv_id, found=False)

        with (
            patch.object(semantic_scholar, "fetch_references", side_effect=fetch_references),
            patch.object(semantic_scholar, "_key_from_environment", return_value="offline-s2-fixture-key"),
            patch.object(m1_phases.random, "uniform", return_value=300.0),
            patch.object(m1_phases.time, "sleep") as sleep,
        ):
            result = self.run_s2(
                auto_resume_429=True,
                auto_resume_429_max_per_cohort=1,
                auto_resume_429_max_per_session=2,
                auto_resume_429_cooldown_min_seconds=300,
                auto_resume_429_cooldown_max_seconds=600,
                budget_seconds=3600,
            )

        self.assertFalse(result["stopped"])
        self.assertEqual(result["metadata_complete"], 100)
        self.assertEqual(result["references_complete"], 100)
        self.assertEqual(result["auto_resume_429"]["resume_attempts"], 1)
        self.assertEqual(sleep.call_args.args, (300.0,))
        self.assertEqual(len(resume_snapshots), 1)
        self.assertEqual(resume_snapshots[0]["error"]["http_status"], 429)
        event = result["auto_resume_429"]["events"][0]
        self.assertEqual(event["stage"], "s2_references")
        self.assertTrue(event["checkpoint_saved"])
        self.assertEqual(event["outcome"], "resumed")
        self.assertEqual(event["affected_ids"], [self.first_id])
        evidence_path = Path(result["auto_resume_429"]["events_path"])
        saved_events = json.loads(evidence_path.read_text(encoding="utf-8"))
        self.assertEqual(saved_events["selection_fingerprint"], self.selection["fingerprint"])
        self.assertEqual(saved_events["events"], result["auto_resume_429"]["events"])
        observations = list(
            (DriveLayout(self.drive).session_dir(result["session_id"]) / "stages").glob(
                "*_s2_retry_wait_*.json"
            )
        )
        self.assertEqual(len(observations), 1)
        wait = json.loads(observations[0].read_text(encoding="utf-8"))
        self.assertEqual(wait["configuration"]["trigger_stage"], "s2_references")
        self.assertEqual(wait["result"]["trigger_http_status"], 429)

    def test_bounded_auto_resume_after_metadata_429_retries_only_unfinished_metadata(self):
        with (
            patch.object(semantic_scholar, "_key_from_environment", return_value="offline-s2-fixture-key"),
            patch.object(m1_phases.random, "uniform", return_value=300.0),
            patch.object(m1_phases.time, "sleep") as sleep,
        ):
            result = self.run_s2(auto_resume_429=True, budget_seconds=3600)

        self.assertFalse(result["stopped"])
        self.assertEqual(result["metadata_complete"], 100)
        self.assertEqual(result["references_complete"], 100)
        self.assertEqual(result["auto_resume_429"]["resume_attempts"], 1)
        self.assertEqual(sleep.call_args.args, (300.0,))
        self.assertEqual(len(self.metadata_batches), 3)
        self.assertEqual(self.metadata_calls.count(self.first_id), 2)
        first_event = result["auto_resume_429"]["events"][0]
        self.assertEqual(first_event["stage"], "s2_metadata")
        self.assertTrue(first_event["checkpoint_saved"])
        self.assertEqual(first_event["outcome"], "resumed")
        self.assertEqual(len(first_event["affected_ids"]), 50)

    def test_auto_resume_limit_stops_after_one_retry_and_keeps_checkpoint(self):
        reference_calls = []
        self.first_response_is_429 = False

        def fetch_references(arxiv_id, **_kwargs):
            reference_calls.append(arxiv_id)
            if arxiv_id == self.first_id:
                return self._failed_references_429(arxiv_id)
            return _references(arxiv_id, found=False)

        with (
            patch.object(semantic_scholar, "fetch_references", side_effect=fetch_references),
            patch.object(semantic_scholar, "_key_from_environment", return_value="offline-s2-fixture-key"),
            patch.object(m1_phases.random, "uniform", return_value=300.0),
            patch.object(m1_phases.time, "sleep"),
        ):
            result = self.run_s2(auto_resume_429=True, budget_seconds=3600)

        self.assertTrue(result["stopped"])
        self.assertEqual(result["auto_resume_429"]["resume_attempts"], 1)
        self.assertEqual(result["auto_resume_429"]["events"][-1]["deferred_reason"], "cohort_resume_limit")
        self.assertEqual(reference_calls.count(self.first_id), 2)

    def test_auto_resume_does_not_retry_http_403(self):
        self.first_response_is_429 = False
        def fetch_references(arxiv_id, **_kwargs):
            result = self._failed_references_429(arxiv_id)
            result["error"].update(type="http_error", message="http_403", http_status=403)
            return result

        with (
            patch.object(semantic_scholar, "fetch_references", side_effect=fetch_references),
            patch.object(semantic_scholar, "_key_from_environment", return_value="offline-s2-fixture-key"),
            patch.object(m1_phases.time, "sleep") as sleep,
        ):
            result = self.run_s2(auto_resume_429=True, budget_seconds=3600)

        self.assertTrue(result["stopped"])
        self.assertEqual(result["stop_reason"]["http_status"], 403)
        self.assertEqual(result["auto_resume_429"]["resume_attempts"], 0)
        self.assertEqual(result["auto_resume_429"]["events"], [])
        sleep.assert_not_called()

    def test_auto_resume_uses_retry_after_and_stops_when_session_budget_is_insufficient(self):
        self.first_response_is_429 = False

        def fetch_references(arxiv_id, **_kwargs):
            return self._failed_references_429(arxiv_id)

        limiter = type("LimiterWithRetryAfter", (), {"cooldown_remaining_seconds": 450.0})()
        with (
            patch.object(semantic_scholar, "RateLimiter", return_value=limiter),
            patch.object(semantic_scholar, "fetch_references", side_effect=fetch_references),
            patch.object(semantic_scholar, "_key_from_environment", return_value="offline-s2-fixture-key"),
            patch.object(m1_phases.random, "uniform", return_value=300.0),
            patch.object(m1_phases.time, "sleep") as sleep,
        ):
            result = self.run_s2(auto_resume_429=True, budget_seconds=60)

        self.assertTrue(result["stopped"])
        event = result["auto_resume_429"]["events"][0]
        self.assertTrue(event["checkpoint_saved"])
        self.assertEqual(event["deferred_reason"], "session_budget")
        self.assertEqual(event["cooldown_seconds"], 450.0)
        sleep.assert_not_called()

    def test_batch_length_mismatch_fails_before_any_metadata_evidence_write(self):
        with (
            patch.object(semantic_scholar, "fetch_metadata", return_value=[
                _metadata(self.first_id, found=False),
            ]),
            patch.object(semantic_scholar, "_key_from_environment", return_value="offline-s2-fixture-key"),
        ):
            with self.assertRaisesRegex(m1_phases.M1PhaseError, "batch không khớp"):
                self.run_s2()
        checkpoint = (
            DriveLayout(self.drive).checkpoint_dir(self.selection)
            / "s2" / "cohort_0151" / "checkpoint.json"
        )
        saved = json.loads(checkpoint.read_text(encoding="utf-8"))
        self.assertEqual(saved["files"], {})

    def test_invalid_batch_is_split_and_each_id_is_checkpointed(self):
        sizes = []

        def fetch_metadata(ids, **_kwargs):
            sizes.append(len(ids))
            if len(ids) == 50 and ids[0] == self.first_id:
                return [{"arxiv_id": aid, "status": "invalid_response",
                         "http_status": 200, "attempts": 1, "paper": None,
                         "error": "invalid_batch_length_or_structure"} for aid in ids]
            return [_metadata(aid, found=False) for aid in ids]

        with (
            patch.object(semantic_scholar, "fetch_metadata", side_effect=fetch_metadata),
            patch.object(semantic_scholar, "_key_from_environment", return_value="offline-s2-fixture-key"),
        ):
            result = self.run_s2()
        self.assertFalse(result["stopped"])
        self.assertEqual(sizes, [50, 25, 25, 50])
        checkpoint = (
            DriveLayout(self.drive).checkpoint_dir(self.selection)
            / "s2" / "cohort_0151" / "checkpoint.json"
        )
        saved = json.loads(checkpoint.read_text(encoding="utf-8"))
        self.assertEqual(len([name for name in saved["files"] if name.endswith("metadata.json")]), 100)

    def test_checkpoint_checksum_mismatch_fails_closed_and_preserves_file(self):
        with patch.object(semantic_scholar, "_key_from_environment", return_value="offline-s2-fixture-key"):
            self.first_response_is_429 = False
            self.run_s2()
        checkpoint = (
            DriveLayout(self.drive).checkpoint_dir(self.selection)
            / "s2" / "cohort_0151" / "checkpoint.json"
        )
        saved = json.loads(checkpoint.read_text(encoding="utf-8"))
        relative = next(name for name in saved["files"] if name.endswith("/metadata.json"))
        evidence = checkpoint.parent / "papers" / relative
        evidence.write_text("{}\n", encoding="utf-8")
        before = evidence.read_bytes()
        with patch.object(semantic_scholar, "_key_from_environment", return_value="offline-s2-fixture-key"):
            with self.assertRaisesRegex(m1_phases.M1PhaseError, "Checksum"):
                self.run_s2()
        self.assertEqual(evidence.read_bytes(), before)

    def test_partial_reference_page_resumes_from_saved_continuation(self):
        second_id = self.selection["pairs"][50][1]
        stopped_once = {"value": False}
        partial_once = {"value": False}
        resumes = []

        def fetch_metadata(ids, **_kwargs):
            if second_id in ids and not stopped_once["value"]:
                stopped_once["value"] = True
                return [{"arxiv_id": arxiv_id, "status": "rate_limited", "http_status": 429,
                         "attempts": 1, "paper": None, "error": "rate limited fixture"}
                        for arxiv_id in ids]
            return [_metadata(arxiv_id, found=False) for arxiv_id in ids]

        def fetch_references(arxiv_id, **kwargs):
            resume = kwargs.get("resume_from")
            if resume is not None:
                resumes.append(resume["coverage"]["continuation"])
            if arxiv_id == self.first_id and not partial_once["value"]:
                partial_once["value"] = True
                result = _references(arxiv_id, found=True)
                result.update(status="partial", coverage={
                    "complete": False, "continuation": {"offset": 0},
                    "reported_total": 1, "retrieved_count": 0,
                }, error={"type": "timeout", "message": "timeout", "http_status": None,
                         "attempts": 1, "offset": 0})
                return result
            return _references(arxiv_id, found=False)

        with (
            patch.object(semantic_scholar, "RateLimiter", return_value=object()),
            patch.object(semantic_scholar, "fetch_metadata", side_effect=fetch_metadata),
            patch.object(semantic_scholar, "fetch_references", side_effect=fetch_references),
            patch.object(semantic_scholar, "_key_from_environment", return_value="offline-s2-fixture-key"),
        ):
            first = self.run_s2()
            self.assertTrue(first["stopped"])
            second = self.run_s2()

        self.assertFalse(second["stopped"])
        self.assertEqual(resumes, [{"offset": 0}])
        self.assertEqual(second["references_complete"], 100)


class TestArxivAndAuditGates(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.drive = self.base / "drive" / MSSV
        self.local = self.base / "local" / MSSV
        self.selection = m1_phases.build_member_selection(MSSV, 1)
        self.cohort = self.selection["cohorts"][0]

    def tearDown(self):
        self.temp.cleanup()

    def test_starting_state_fingerprint_is_captured_once_and_survives_resume(self):
        runner = FastProductionRunner(local_root=self.local, drive_root=self.drive)
        phase_root = m1_phases._persist_selection(self.drive, self.selection)
        initial = m1_phases._ensure_starting_state(runner, phase_root, self.selection)
        self.assertTrue(initial["starting_state_empty"])
        (runner.corpus_dir / "new-local-state").mkdir()
        resumed = m1_phases._ensure_starting_state(runner, phase_root, self.selection)
        self.assertEqual(resumed, initial)

    def test_validation_first_run_initializes_missing_progress_report(self):
        from types import SimpleNamespace
        from src.m1.phases import audit as audit_phase

        with (
            patch.object(audit_phase, "_source_state_manifest", return_value={}),
            patch.object(audit_phase, "_kaggle_source_provenance_issue", return_value=None),
            patch.object(audit_phase, "_validate_s2_cohort", return_value=({"status": "complete"}, {})),
            patch.object(audit_phase, "_validate_source_paper", return_value=("not_found", {"versions": {}})),
            patch.object(audit_phase, "_verify_source_archive", return_value={"archive_sha256": "a" * 64}),
            patch.object(audit_phase, "_member_benchmark_summary", return_value={}),
            patch.object(FastProductionRunner, "restore_cohort", return_value=100),
            patch(
                "src.m1.validation.cohort.audit_cohort_integrity",
                return_value=SimpleNamespace(to_dict=lambda: {"status": "ok"}),
            ),
        ):
            result = m1_phases.run_m1_validation_member(
                MSSV,
                drive_root=self.drive,
                local_root=self.local,
                cohort_limit=1,
                config=M1Config.from_options(budget_seconds=60, auto_resume_429=False),
            )

        self.assertEqual(result["status"], "completed")
        self.assertTrue(Path(result["report_path"]).is_file())
        self.assertEqual(result["completed_cohorts"], [self.cohort])

    def test_validation_accepts_source_verified_archive_without_m1_handoff(self):
        from src.m1.phases.audit import _verify_source_archive

        runner = FastProductionRunner(local_root=self.local, drive_root=self.drive)
        archive = runner.archives_dir / f"cohort_{self.cohort:04d}_corpus.tar.gz"
        archive.write_bytes(b"source-only archive fixture")
        digest = runner._compute_sha256(archive)
        (archive.with_name(archive.name + ".sha256")).write_text(
            f"{digest}  {archive.name}\n", encoding="utf-8",
        )
        ids = [aid for _member, aid in cohort_pairs(self.cohort)]
        manifest_path = archive.with_name(archive.name.replace(".tar.gz", ".manifest.json"))
        manifest_path.write_text(json.dumps({
            "cohort_number": self.cohort,
            "archive_sha256": digest,
            "archive_state": "source_verified",
            "included_ids": ids,
            "included_count": len(ids),
            "bbl_policy_state": "unverified",
            "bbl_artifact_archive": None,
        }), encoding="utf-8")

        evidence = _verify_source_archive(runner, self.cohort)

        self.assertEqual(evidence["status"], "verified")
        self.assertEqual(evidence["verification_scope"], "source_archive")
        self.assertEqual(evidence["archive_state"], "source_verified")
        self.assertEqual(evidence["included_count"], len(ids))

    def test_arxiv_phase_never_calls_s2_and_never_claims_m1(self):
        snapshot = self.base / "snapshot.json"
        snapshot.write_bytes(b"verified snapshot fixture")
        snapshot_sha = hashlib.sha256(snapshot.read_bytes()).hexdigest()
        index_root = self.drive / "kaggle_indices"
        index_root.mkdir(parents=True)
        index_path = index_root / "candidate-index.json"
        index_path.write_text(json.dumps({"snapshot_sha256": snapshot_sha}), encoding="utf-8")
        prepared = {
            "status": "ready", "source": "cached", "snapshot_path": str(snapshot),
            "snapshot_sha256": snapshot_sha, "downloaded_at": STAMP,
            "provider_updated_at": None,
        }
        indexed = {
            "index_path": str(index_path), "reused": True,
            "index": {"snapshot_sha256": snapshot_sha, "candidates": {}, "diagnostics": {}},
            "candidate_count": 0, "snapshot_size_bytes": len(snapshot.read_bytes()),
        }
        with (
            patch.object(FastProductionRunner, "run_cohort", return_value={
                "fast_runner": {"stopped": False, "stop_reason": None},
            }),
            patch.object(FastProductionRunner, "count_source_completed_papers", return_value=100),
            patch.object(m1_phases, "_mark_archive_arxiv_only"),
            patch.object(semantic_scholar, "fetch_metadata", side_effect=AssertionError("S2 must stay separate")),
            patch("src.m1.arxiv.kaggle_candidates.prepare_snapshot", return_value=prepared),
            patch("src.m1.arxiv.kaggle_candidates.reuse_or_build_index", return_value=indexed),
        ):
            result = m1_phases.run_m1_arxiv_member(
                MSSV,
                drive_root=self.drive,
                local_root=self.local,
                cohort_limit=1,
                config=M1Config.from_options(budget_seconds=60, auto_resume_429=False),
                kaggle_token="offline-kaggle-fixture-token",
            )
        self.assertEqual(result["source_complete_papers"], 100)
        self.assertFalse(result["m1_complete"])
        saved = json.loads(Path(result["checkpoint_root"]).joinpath("cohort_0151.json").read_text())
        self.assertEqual(saved["status"], "source_complete")
        self.assertEqual(saved["kaggle_status"], "ready")
        self.assertEqual(saved["kaggle_session_id"], result["session_id"])

    def test_arxiv_requires_kaggle_key_before_creating_phase_state(self):
        with patch.object(m1_phases, "FastProductionRunner") as runner_class:
            with self.assertRaisesRegex(ValueError, "KAGGLE_API_TOKEN"):
                m1_phases.run_m1_arxiv_member(
                    MSSV, drive_root=self.drive, local_root=self.local,
                    cohort_limit=1, kaggle_token=" ",
                )
        runner_class.assert_not_called()
        self.assertFalse(DriveLayout(self.drive).checkpoints.exists())

    def test_arxiv_stops_without_discovery_when_required_kaggle_snapshot_is_unavailable(self):
        with (
            patch("src.m1.arxiv.kaggle_candidates.prepare_snapshot", return_value={
                "status": "fallback", "reason": "kaggle_download_failed",
            }),
            patch.object(FastProductionRunner, "run_cohort") as run_cohort,
        ):
            result = m1_phases.run_m1_arxiv_member(
                MSSV, drive_root=self.drive, local_root=self.local,
                cohort_limit=1, config=M1Config.from_options(budget_seconds=60, auto_resume_429=False),
                kaggle_token="offline-kaggle-fixture-token",
            )
        self.assertTrue(result["stopped"])
        self.assertEqual(result["stop_reason"], {
            "type": "required_source_unavailable",
            "stage": "kaggle_snapshot_or_index",
            "reason": "kaggle_download_failed",
        })
        self.assertEqual(result["kaggle"]["status"], "unavailable")
        self.assertEqual(result["cohorts"], {})
        run_cohort.assert_not_called()

    def test_arxiv_phase_does_not_preserve_m1_archive_certification_from_cached_s2(self):
        runner = FastProductionRunner(local_root=self.local, drive_root=self.drive)
        archive = runner.archives_dir / f"cohort_{self.cohort:04d}_corpus.tar.gz"
        archive.write_bytes(b"archive bytes")
        manifest_path = archive.with_name(archive.name.replace(".tar.gz", ".manifest.json"))
        manifest_path.write_text(json.dumps({
            "archive_sha256": runner._compute_sha256(archive),
            "archive_state": "m1_handoff_verified",
        }), encoding="utf-8")
        with patch.object(runner, "count_source_completed_papers", return_value=100):
            m1_phases._mark_archive_arxiv_only(runner, self.cohort)
        saved = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["archive_state"], "source_verified")
        self.assertEqual(saved["phase_certification"], "arxiv_only")
        self.assertEqual(archive.read_bytes(), b"archive bytes")

if __name__ == "__main__":
    unittest.main()
