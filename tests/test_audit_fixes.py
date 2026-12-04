"""Regression cases for interruption, restore, and publication export."""

import json
import io
import os
import tarfile
from pathlib import Path
from unittest.mock import patch

import pytest

import test_pipeline as http
from test_arxiv_history import entry
from pipeline_fixture import PipelineFixture as _PipelineFixture
from src.m1.runtime.cohort import cohort_pairs

from src.m1.tables.export import export_to_parquet
from src.m1.arxiv.source import extract_source
from src.m1.archive.errors import RestoreRollbackError
from src.m1.runtime.cohort_runner import FastProductionRunner
from src.m1.runtime.sessions import summarize_discovery_timings, summarize_paper_timings


@pytest.fixture
def cohort_runtime():
    fixture = _PipelineFixture(methodName="runTest")
    fixture.setUp()
    runner = FastProductionRunner(
        fixture.root.parent, fixture.root.parent / "drive",
        scratch_root=fixture.root.parent / "scratch", timeout=15,
        retry_429=False,
    )
    try:
        yield fixture, runner
    finally:
        fixture.doCleanups()


def _attempts(runner, batch_id):
    return sorted((runner.logs_dir / batch_id / "attempts").glob("*.json"))


def test_interrupted_batch_propagates_reason(cohort_runtime):
    fixture, runner = cohort_runtime
    pair = cohort_pairs(101)[0]
    fixture.outcomes = [http.xml_response(pair[1]), KeyboardInterrupt()]
    result = runner.run_cohort(101, max_ids=1, revision_history=False)
    assert result["fast_runner"]["stopped"]
    assert result["fast_runner"]["stop_reason"]["type"] == "interrupted"
    attempt = json.loads(_attempts(runner, result["fast_runner"]["batch_id"])[0].read_text())
    assert attempt["status"] == "interrupted"
    assert attempt["papers"][0]["state"] == "interrupted"
    assert Path(result["fast_runner"]["archive_path"]).is_file()
    old_path = _attempts(runner, result["fast_runner"]["batch_id"])[0]
    old_bytes = old_path.read_bytes()
    fixture.now += 1
    fixture.outcomes = [http.Response(http.TEX)]
    resumed = runner.run_cohort(101, max_ids=1, revision_history=False)
    assert resumed["fast_runner"]["effective_resume"]
    assert resumed["batch_status"] == "finished"
    assert old_path.read_bytes() == old_bytes
    assert len(fixture.requests) == 3


def test_keyboard_interrupt_from_runner_propagates_reason(cohort_runtime):
    fixture, runner = cohort_runtime

    def interrupt_before_paper():
        raise KeyboardInterrupt

    result = runner.run_cohort(
        101, max_ids=1, revision_history=False, should_stop=interrupt_before_paper,
    )
    assert result["fast_runner"]["stop_reason"]["type"] == "interrupted"
    attempt = json.loads(_attempts(runner, result["fast_runner"]["batch_id"])[0].read_text())
    assert attempt["status"] == "interrupted"
    assert attempt["papers"][0]["state"] == "pending"
    assert fixture.requests == []
    assert Path(result["fast_runner"]["archive_path"]).is_file()


def test_cohort_resume_preserves_definition_and_source(cohort_runtime):
    fixture, runner = cohort_runtime
    pair = cohort_pairs(101)[0]
    fixture.outcomes = [http.xml_response(pair[1]), http.Response(http.TEX)]
    first = runner.run_cohort(101, max_ids=1, revision_history=False)
    batch_id = first["fast_runner"]["batch_id"]
    definition = runner.logs_dir / batch_id / "batch.json"
    before = definition.read_bytes()
    old_path = _attempts(runner, batch_id)[0]
    old_bytes = old_path.read_bytes()
    source = fixture.paper_path() / "v1" / "main.tex"
    assert source.read_bytes() == http.TEX
    fixture.now += 1
    resumed = runner.run_cohort(101, max_ids=1, revision_history=False)
    assert resumed["fast_runner"]["effective_resume"]
    assert resumed["aggregation"]["history"]["operations"]["source_skipped"] == 1
    assert definition.read_bytes() == before
    assert old_path.read_bytes() == old_bytes
    assert source.read_bytes() == http.TEX
    assert len(fixture.requests) == 2


def test_cohort_429_stops_and_archives_evidence(cohort_runtime):
    fixture, runner = cohort_runtime
    fixture.outcomes = [http.http_error(429)]
    result = runner.run_cohort(101, max_ids=2, revision_history=False)
    assert result["fast_runner"]["stopped"]
    assert result["fast_runner"]["stop_reason"]["http_status"] == 429
    assert result["batch_status"] == "stopped"
    attempt = json.loads(_attempts(runner, result["fast_runner"]["batch_id"])[0].read_text())
    assert [row["state"] for row in attempt["papers"]] == ["processed", "pending"]
    assert len(fixture.requests) == 1
    assert Path(result["fast_runner"]["archive_path"]).is_file()


def test_cohort_budget_stops_before_http_and_resumes(cohort_runtime):
    fixture, runner = cohort_runtime
    first = runner.run_cohort(
        101, max_ids=1, revision_history=False, should_stop=lambda: True,
    )
    assert first["fast_runner"]["stop_reason"]["type"] == "unclassified"
    attempt = json.loads(_attempts(runner, first["fast_runner"]["batch_id"])[0].read_text())
    assert attempt["stop_reason"]["type"] == "session_budget"
    assert fixture.requests == []
    pair = cohort_pairs(101)[0]
    fixture.outcomes = [http.xml_response(pair[1]), http.Response(http.TEX)]
    fixture.now += 1
    resumed = runner.run_cohort(101, max_ids=1, revision_history=False)
    assert resumed["fast_runner"]["effective_resume"]
    assert resumed["batch_status"] == "finished"
    assert resumed["data_coverage"]["valid_tex_versions"] == 1


def test_cohort_history_change_uses_new_definition_without_rewriting_old(cohort_runtime):
    fixture, runner = cohort_runtime
    pair = cohort_pairs(101)[0]
    fixture.outcomes = [http.xml_response(pair[1]), http.Response(http.TEX)]
    first = runner.run_cohort(101, max_ids=1, revision_history=False)
    path = runner.logs_dir / first["fast_runner"]["batch_id"] / "batch.json"
    before = path.read_bytes()
    fixture.now += 1
    second = runner.run_cohort(101, max_ids=1, revision_history=True)
    assert second["fast_runner"]["batch_id"] != first["fast_runner"]["batch_id"]
    assert not second["fast_runner"]["effective_resume"]
    assert second["batch_status"] == "finished"
    assert path.read_bytes() == before
    assert len(fixture.requests) == 2
    attempt = json.loads(_attempts(runner, second["fast_runner"]["batch_id"])[0].read_text())
    assert attempt["papers"][0]["result"]["revision_history"]["status"] == "complete"


@pytest.mark.parametrize("history", [False, True])
def test_cohort_processes_all_versions_with_history_on_or_off(cohort_runtime, history):
    fixture, runner = cohort_runtime
    pair = cohort_pairs(101)[0]
    fixture.outcomes = [http.xml_response(pair[1], 2)] + [http.Response(http.TEX) for _ in range(2)]
    if history:
        fixture.outcomes.extend(
            http.Response(entry(f"v{i}", pair[1]), "application/atom+xml")
            for i in (1, 2)
        )
    result = runner.run_cohort(101, max_ids=1, revision_history=history)
    assert result["data_coverage"]["valid_tex_versions"] == 2
    assert len(fixture.requests) == (5 if history else 3)
    attempt = json.loads(_attempts(runner, result["fast_runner"]["batch_id"])[0].read_text())
    paper = attempt["papers"][0]["result"]
    if history:
        assert paper["revision_history"]["status"] == "complete"
    else:
        assert "revision_history" not in paper


def test_failed_publish_and_rollback_preserves_backup(tmp_path):
    runner = FastProductionRunner(tmp_path / "local", tmp_path / "drive")
    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    (source / "manifest.json").write_text(json.dumps({"status": "complete"}))
    (target / "manifest.json").write_text(json.dumps({"status": "partial"}))
    (target / "original.tex").write_bytes(b"original")
    real_replace = os.replace
    calls = []

    def fail_after_backup(src, dst):
        calls.append((src, dst))
        if len(calls) > 1:
            raise OSError("injected failure")
        return real_replace(src, dst)

    with patch("src.m1.archive.restore.os.replace", side_effect=fail_after_backup):
        with pytest.raises(RestoreRollbackError, match="original paper preserved at") as error:
            runner._safe_replace_paper(source, target)
    backup = Path(str(error.value).split(" at ", 1)[1])
    assert (backup / "original.tex").read_bytes() == b"original"
    assert not target.exists()


@pytest.mark.parametrize("fail_publish", [True, False])
def test_restore_cleans_backup_after_success_or_successful_rollback(tmp_path, fail_publish):
    runner = FastProductionRunner(tmp_path / "local", tmp_path / "drive")
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    target.mkdir()
    (source / "manifest.json").write_text('{"status":"complete"}')
    (source / "data.tex").write_bytes(b"new")
    (target / "manifest.json").write_text('{"status":"partial"}')
    (target / "data.tex").write_bytes(b"old")
    real_replace = os.replace
    count = 0

    def replace(src, dst):
        nonlocal count
        count += 1
        if fail_publish and count == 2:
            raise OSError("publish failed")
        return real_replace(src, dst)

    with patch("src.m1.archive.restore.os.replace", side_effect=replace):
        assert runner._safe_replace_paper(source, target) is not fail_publish
    assert (target / "data.tex").read_bytes() == (b"old" if fail_publish else b"new")
    assert not list(tmp_path.glob(".backup-*"))


def test_extraction_records_uncompressed_sizes_before_filtering(tmp_path):
    archive = tmp_path / "source.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for name, data in [("main.tex", b"abc"), ("image.png", b"12345")]:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))
    result = extract_source(archive, tmp_path / "output")
    assert result["extracted_bytes"] == 8
    assert result["removed_files"] == 1
    assert result["files"] == ["main.tex"]


def test_paper_timings_deduplicate_resumed_source_attempts():
    source = {"stage": "source", "cohort": 1, "result": {"timing_metrics": {
        "paper_intervals": [{"attempt_id": "a1", "arxiv_id": "x", "state": "processed", "wall_seconds": 3.0}]}}}
    s2 = {"stage": "s2", "observation_id": "o1", "result": {
        "paper_timings": [{"arxiv_id": "x", "s2_wall_seconds": 2.0}]}}
    summary = summarize_paper_timings([source, source, s2], ["x"])
    assert summary["average_seconds"] == 5.0
    incomplete = summarize_paper_timings([source, s2], ["x", "missing"])
    assert incomplete["average_seconds"] is None
    assert incomplete["missing_ids"] == ["missing"]


def test_s2_429_cooldown_is_counted_once_in_assigned_paper_timings():
    source = {"stage": "source", "cohort": 1, "result": {"timing_metrics": {
        "paper_intervals": [
            {"attempt_id": "a1", "arxiv_id": "x", "state": "processed", "wall_seconds": 1.0},
            {"attempt_id": "a1", "arxiv_id": "y", "state": "processed", "wall_seconds": 3.0},
        ]}}}
    s2 = {"stage": "s2", "observation_id": "s2o", "result": {
        "paper_timings": [
            {"arxiv_id": "x", "s2_wall_seconds": 2.0},
            {"arxiv_id": "y", "s2_wall_seconds": 4.0},
        ]}}
    cooldown = {
        "stage": "s2_retry_wait", "session_id": "session", "observation_id": "wait1",
        "execution_status": "returned", "wall_seconds": 5.0,
        "configuration": {
            "affected_ids": ["x", "y"],
            "trigger_stage": "s2_metadata", "trigger_http_status": 429,
        },
        "result": {
            "status": "waited", "retry_wait_seconds": 5.0,
            "affected_ids": ["x", "y"],
            "trigger_stage": "s2_metadata", "trigger_http_status": 429,
        },
    }

    summary = summarize_paper_timings([source, s2, cooldown], ["x", "y"])

    assert summary["status"] == "complete"
    assert summary["s2_retry_wait_seconds"] == 5.0
    assert summary["s2_retry_wait_observation_count"] == 1
    assert summary["average_seconds"] == 7.5
    assert summary["papers"] == [
        {"arxiv_id": "x", "source_seconds": 1.0, "retry_wait_seconds": 0.0,
         "s2_seconds": 2.0, "s2_retry_wait_seconds": 2.5, "total_seconds": 5.5},
        {"arxiv_id": "y", "source_seconds": 3.0, "retry_wait_seconds": 0.0,
         "s2_seconds": 4.0, "s2_retry_wait_seconds": 2.5, "total_seconds": 9.5},
    ]


def test_discovery_timing_deduplicates_source_attempts_and_counts_setup():
    row = {"attempt_id": "a1", "arxiv_id": "x", "state": "processed",
           "discovery_action": "queried", "discovery_seconds": 3.0,
           "revision_action": "queried", "revision_seconds": 2.0}
    source = {"stage": "source", "cohort": 1, "result": {"timing_metrics": {"paper_intervals": [row]}}}
    snapshot = {"stage": "snapshot_prepare", "execution_status": "returned", "wall_seconds": 4.0}
    result = summarize_discovery_timings([snapshot, source, source], ["x"])
    assert result["wall_seconds"] == 9.0
    assert summarize_discovery_timings([snapshot, source], ["x", "y"])["wall_seconds"] is None


def test_parquet_schema_stable_for_empty_and_null_records(tmp_path):
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    path = tmp_path / "papers.parquet"
    export_to_parquet([], path)
    empty = pq.read_schema(path)
    export_to_parquet([{"arxiv_id": "2501.00001", "venue": None, "revised_dates": []}], path)
    populated = pq.read_schema(path)
    assert populated == empty
    assert populated.field("venue").type == pa.string()
    assert populated.field("revised_dates").type == pa.list_(pa.string())
