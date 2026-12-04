"""Kiểm thử tổng hợp ngoại tuyến, gồm phiên ngắt và bằng chứng lũy kế."""
import csv
import json
from pathlib import Path

import pytest

from scripts import m1_group_benchmark as bench

MEMBER = "24120260"
AID = "2501.02642"


def write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def at(seconds: int) -> str:
    return bench.utc(1796083200 + seconds)


def sample(average=100, count=10, span=10, peak=150) -> dict:
    return {"sample_count": count, "sum_sample_bytes": average * count,
            "sampled_peak_bytes": peak, "status": "collected", "scope": "test scope",
            "first_sample_seconds": 0, "last_sample_seconds": span}


def observation(sid="arxiv", oid="source", stage="source", start=0, wall=10) -> dict:
    result = {}
    if stage == "source":
        result = {"fast_runner": {"batch_id": "batch-1"}, "timing_metrics": {"paper_intervals": [
            {"attempt_id": "attempt-1", "arxiv_id": AID, "state": "processed",
             "wall_seconds": 8, "discovery_action": "queried", "discovery_seconds": 2,
             "revision_action": "cached", "revision_seconds": 0, "discovery_status": "found"}]}}
    if stage == "s2":
        result = {"paper_timings": [{"arxiv_id": AID, "s2_wall_seconds": 3}]}
    if stage == "snapshot_prepare":
        result = {"status": "ready"}
    return {"session_id": sid, "observation_id": oid, "stage": stage, "cohort": 1,
            "commit": bench.RUNTIMES.member_runtime(MEMBER), "started_at": at(start), "finished_at": at(start + wall),
            "wall_seconds": wall, "execution_status": "returned", "result": result,
            "configuration": {"mssv": MEMBER, "resume": True},
            "environment": {"is_colab": True, "gpu_count": 0, "cpu_count": 2},
            "resources": {"ram": sample(), "system_ram": sample(1000, peak=1500),
                          "disk": {**sample(10000, peak=15000), "roots": ["/corpus"]}}}


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "load_config", lambda: {MEMBER: None})
    monkeypatch.setattr(bench, "iter_assigned_ids", lambda: iter([(MEMBER, AID)]))
    reports = tmp_path / MEMBER / "evidence" / MEMBER
    for index, phase in enumerate(bench.PHASES):
        start = index * 100
        env = {"session_id": phase, "mssv": MEMBER, "stage": phase,
               "started_at": at(start), "finished_at": at(start + 30), "wall_seconds": 30,
               "status": "finished", "selection_fingerprint": "selection"}
        write(reports / "03_sessions" / f"{phase}" / "session.json", env)
        stages = ["snapshot_prepare", "kaggle_index", "source"] if phase == "arxiv" else [phase]
        for i, stage in enumerate(stages):
            write(reports / "03_sessions" / "observed" / "stages" / f"{phase}_{stage}.json",
                  observation(phase, stage, stage, start + 10 * i))
    manifest = tmp_path / MEMBER / "official" / MEMBER / "07_tables" / "selection" / "official" / "manifest.json"
    write(manifest, {"status": "official", "mssv": MEMBER, "code_commit": bench.RUNTIMES.member_runtime(MEMBER),
                     "shards": {"papers": [{"path": "data/papers/part.parquet", "bytes": 20}]},
                     "source_archives": [{"path": "archives/cohort_1.tar.gz", "bytes": 1000}]})
    (manifest.parent / "papers.parquet").write_bytes(b"a" * 20)
    write(reports / "05_checkpoints" / "selection" / "starting_state.json",
          {"fingerprint": "selection", "starting_state_empty": False})
    write(reports / "04_arxiv_batches" / "logs" / "batch-1" / "attempts" / "attempt-1.json",
          {"session_id": "arxiv", "batch_id": "batch-1", "attempt_id": "attempt-1",
           "papers": [{"arxiv_id": AID, "state": "processed"}]})
    (tmp_path / "evidence_copy.log").write_text("24120260 done\n")
    return tmp_path, reports


def test_complete_sums_sessions_but_not_stages_and_excludes_gaps(corpus):
    base, _ = corpus
    result, rows = bench.aggregate(base)
    assert result["status"] == "COMPLETE"
    assert len(rows) == 5
    # Benchmark thu thập chỉ cộng arXiv và S2; ba pha sau thu thập báo riêng.
    assert result["group"]["wall_seconds"] == 60
    assert result["group"]["out_of_scope"]["wall_seconds"] == 90
    assert result["phases"]["normalization"]["in_benchmark_scope"] is False
    assert result["members"][MEMBER]["session_gaps_seconds"] == 70
    assert result["group"]["sampled_peak_rss_bytes"] == 150
    assert result["group"]["sampled_peak_disk_bytes"] == 15000
    assert result["group"]["end_to_end_seconds_per_assigned_id"] == {
        "value": 60, "numerator": 60, "denominator": 1, "unit": "seconds/assigned ID"}
    assert result["group"]["paper_timings"]["average_seconds"] == 11
    assert result["group"]["discovery_timings"]["wall_seconds"] == 22
    size = result["group"]["output_size"]
    assert size["final_output_storage_bytes"] == size["official_export_bytes"] + 1000


def test_sample_mean_and_time_weight_are_distinct(corpus):
    base, reports = corpus
    path = reports / "03_sessions" / "observed" / "stages" / "arxiv_source.json"
    row = json.loads(path.read_text())
    row["resources"]["ram"] = sample(400, count=2, span=5, peak=450)
    write(path, row)
    result, rows = bench.aggregate(base)
    arxiv = next(r for r in rows if r["phase"] == "arxiv")
    assert arxiv["sample_average_rss_bytes"] == pytest.approx((100 * 20 + 400 * 2) / 22)
    weighted = result["group"]["time_weighted_average_rss"]
    assert weighted["numerator_byte_seconds"] == 5000
    assert weighted["denominator_sample_span_seconds"] == 35
    assert weighted["value"] == pytest.approx(5000 / 35)


def test_duplicates_do_not_inflate_time_resources_or_papers(corpus):
    base, reports = corpus
    path = reports / "03_sessions" / "observed" / "stages" / "arxiv_source.json"
    write(path.with_name("copy.json"), json.loads(path.read_text()))
    envelope = reports / "03_sessions" / "arxiv" / "session.json"
    write(envelope.with_name("copy.json"), json.loads(envelope.read_text()))
    result, rows = bench.aggregate(base)
    assert result["group"]["wall_seconds"] == 60
    assert next(r for r in rows if r["phase"] == "arxiv")["rss_sample_count"] == 30
    assert len(result["group"]["paper_timings"]["papers"]) == 1


def test_conflicting_duplicate_is_visible(corpus):
    base, reports = corpus
    path = reports / "03_sessions" / "observed" / "stages" / "arxiv_source.json"
    row = json.loads(path.read_text())
    row["wall_seconds"] += 1
    write(path.with_name("copy.json"), row)
    result, rows = bench.aggregate(base)
    assert result["status"] == "INCOMPLETE"
    assert "conflicting_duplicate_observation" in next(r for r in rows if r["phase"] == "arxiv")["flags"]


def test_union_overlap_preserves_monotonic_and_never_merges_distinct_sessions(corpus):
    assert bench.union_seconds([(0, 10, 10), (5, 15, 10), (0, 10, 10)]) == 15
    assert bench.union_seconds([(0, 10, 9)]) == 9
    base, reports = corpus
    env = json.loads((reports / "03_sessions" / "arxiv" / "session.json").read_text())
    env.update(started_at=at(20), finished_at=at(40), wall_seconds=20)
    write(reports / "03_sessions" / "arxiv_part2" / "session.json", env)
    result, rows = bench.aggregate(base)
    assert next(r for r in rows if r["phase"] == "arxiv")["wall_seconds"] == 40
    assert result["group"]["wall_seconds"] == 70


def test_unfinished_session_is_recovered_but_missing_ram_blocks(corpus):
    base, reports = corpus
    path = reports / "03_sessions" / "s2" / "session.json"
    env = json.loads(path.read_text())
    env.update(finished_at=None, wall_seconds=None, status="running")
    write(path, env)
    path = reports / "03_sessions" / "observed" / "stages" / "s2_s2.json"
    row = json.loads(path.read_text())
    row["resources"]["ram"] = None
    write(path, row)
    result, rows = bench.aggregate(base)
    s2 = next(r for r in rows if r["phase"] == "s2")
    # Envelope chưa đóng: dựng lại tới observation cuối đã ghi (100 → 110).
    assert s2["wall_source"] == "recovered_last_durable_event"
    assert s2["wall_seconds"] == 10
    assert "recovered_from_logs" in s2["flags"]
    # Phiên có làm việc nhưng không có mẫu RAM nào: số đo RAM không dùng được.
    assert s2["sample_average_rss_bytes"] is None
    assert s2["blocking_flags"] == ["missing_rss_evidence"]
    assert result["group"]["wall_seconds"] == 40
    assert result["status"] == "INCOMPLETE"
    assert result["group"]["end_to_end_seconds_per_assigned_id"]["value"] is None


def test_unfinished_session_without_any_durable_event_stays_null(corpus):
    base, reports = corpus
    path = reports / "03_sessions" / "s2" / "session.json"
    env = json.loads(path.read_text())
    env.update(finished_at=None, wall_seconds=None, status="running", started_at=None)
    write(path, env)
    (reports / "03_sessions" / "observed" / "stages" / "s2_s2.json").unlink()
    result, rows = bench.aggregate(base)
    s2 = next(r for r in rows if r["session_id"] == "s2")
    assert s2["wall_seconds"] is None and "unrecoverable_envelope" in s2["blocking_flags"]
    assert result["group"]["wall_seconds"] is None and result["status"] == "INCOMPLETE"


@pytest.mark.parametrize("env,expected", [
    ({"platform": "Linux", "cpu_count": 2}, "UNVERIFIED"),
    ({"provider": "local", "gpu_count": 0}, "NON_COLAB"),
    ({"is_colab": True}, "COLAB_ACCELERATOR_UNKNOWN"),
    ({"is_colab": True, "gpu_count": 1}, "GPU_OR_TPU"),
    ({"is_colab": True, "accelerator": "CPU"}, "COLAB_CPU"),
])
def test_colab_requires_explicit_evidence(env, expected):
    assert bench.machine_evidence([], [{"environment": env}])[1] == expected


def test_runtime_mismatch_and_missing_member_are_not_hidden(corpus, monkeypatch):
    base, reports = corpus
    monkeypatch.setattr(bench, "load_config", lambda: {MEMBER: None, "24120010": None})
    monkeypatch.setattr(bench, "iter_assigned_ids", lambda: iter([(MEMBER, AID), ("24120010", "2508.07872")]))
    path = reports / "03_sessions" / "observed" / "stages" / "arxiv_source.json"
    row = json.loads(path.read_text())
    row["commit"] = "f905c40a1ccdeca16d3243a3e43f1ee5345b723e"
    write(path, row)
    result, rows = bench.aggregate(base)
    assert result["status"] == "INCOMPLETE"
    assert result["group"]["missing_members"] == ["24120010"]
    assert "runtime_mismatch" in next(r for r in rows if r["phase"] == "arxiv")["flags"]
    assert result["group"]["output_size"]["official_export_bytes"] is None
    assert result["group"]["output_size"]["known_official_export_bytes"] > 0


def test_history_across_sessions_is_counted_once(corpus):
    base, reports = corpus
    row = json.loads((reports / "03_sessions" / "observed" / "stages" / "arxiv_source.json").read_text())
    row.update(session_id="resume-arxiv", observation_id="resume", started_at=at(50), finished_at=at(60))
    write(reports / "03_sessions" / "observed" / "stages" / "resume.json", row)
    write(reports / "03_sessions" / "resume" / "session.json",
          {"session_id": "resume-arxiv", "stage": "arxiv", "mssv": MEMBER, "status": "finished",
           "started_at": at(50), "finished_at": at(60), "wall_seconds": 10})
    result, rows = bench.aggregate(base)
    assert next(r for r in rows if r["session_id"] == "resume-arxiv")["processed_papers"] is None
    assert result["group"]["paper_timings"]["papers"][0]["total_seconds"] == 11


def test_overlap_makes_resource_mean_unknown():
    a, b = observation(start=0), observation(oid="other", start=5)
    resource = bench.resource([a, b], "ram")
    assert resource["sampled_peak_bytes"] == 150
    assert resource["sample_average_bytes"] is None
    assert resource["byte_seconds"] is None


def test_retry_wait_is_inside_session_wall(corpus):
    base, reports = corpus
    row = observation("s2", "cooldown", "s2_retry_wait", 110, 5)
    row["configuration"].update(trigger_stage="s2_references", trigger_http_status=429, affected_ids=[AID])
    row["result"] = {"status": "waited", "retry_wait_seconds": 5, "provider_cooldown_seconds": 4,
                     "trigger_stage": "s2_references", "trigger_http_status": 429, "affected_ids": [AID]}
    write(reports / "03_sessions" / "observed" / "stages" / "cooldown.json", row)
    result, rows = bench.aggregate(base)
    assert result["group"]["wall_seconds"] == 60
    assert result["group"]["paper_timings"]["papers"][0]["total_seconds"] == 16
    assert next(r for r in rows if r["phase"] == "s2")["retry_wait_seconds"] == 5


def test_invalid_json_does_not_discard_other_members(corpus):
    base, reports = corpus
    (reports / "03_sessions" / "observed" / "stages" / "broken.json").write_text("{")
    result, rows = bench.aggregate(base)
    assert result["status"] == "INCOMPLETE"
    assert len(rows) == 5
    assert result["errors"][0]["error"] == "JSONDecodeError"


def test_index_exposes_missing_session(corpus):
    base, reports = corpus
    write(reports / "05_checkpoints" / "selection" / "session_index.json",
          {"sessions": [{"session_id": "lost", "stage": "arxiv"}]})
    result, rows = bench.aggregate(base)
    assert "indexed_session_evidence_missing" in next(r for r in rows if r["session_id"] == "lost")["flags"]
    assert result["group"]["wall_seconds"] is None


@pytest.mark.parametrize("done_line", ["24120260 done", "24120260 done 952 files",
                                       "24120260 done 941 files rc=0 2026-12-04T08:17:30Z"])
def test_cli_gate_and_export(corpus, tmp_path, done_line):
    base, _ = corpus
    with pytest.raises(SystemExit):
        bench.main(["--base-dir", str(base), "--output-dir", str(base / "out")])
    # Fixture tmp_path chính là input; dùng thư mục kết quả cùng cấp.
    output = base.parent / (base.name + "-output")
    log = base / "evidence_copy.log"
    log.write_text("")
    assert bench.main(["--base-dir", str(base), "--output-dir", str(output)]) == 2
    assert not output.exists()
    log.write_text(done_line + "\n")
    assert bench.main(["--base-dir", str(base), "--output-dir", str(output)]) == 0
    payload = json.loads((output / "m1_benchmark.json").read_text())
    assert payload["status"] == "COMPLETE"
    with (output / "m1_benchmark_sessions.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 5
    assert json.loads(rows[0]["machine"])[0]["is_colab"] is True
    assert bench.ratio(0, 0, "seconds/ID")["value"] is None


def test_logs_attach_http_wait_by_batch_and_interval(corpus):
    base, reports = corpus
    log = {"batch_id": "batch-1", "attempt_id": "attempt-2", "started_at": at(21),
           "ended_at": at(29), "wall_seconds": 8,
           "http_metrics": {"status": "collected", "total": {"wait_seconds": 2.5}}}
    write(reports / "04_arxiv_batches" / "logs" / "batch-1" / "attempts" / "attempt-2.json", log)
    result, rows = bench.aggregate(base)
    arxiv = next(r for r in rows if r["phase"] == "arxiv")
    assert arxiv["http_wait_seconds"] == 2.5
    assert result["group"]["wall_seconds"] == 60
    assert result["members"][MEMBER]["unassigned_log_files"] == []


def test_cold_needs_starting_state_and_first_indexed_session(corpus):
    base, reports = corpus
    write(reports / "05_checkpoints" / "selection" / "starting_state.json",
          {"fingerprint": "selection", "starting_state_empty": True})
    write(reports / "05_checkpoints" / "selection" / "session_index.json",
          {"fingerprint": "selection", "sessions": [{"session_id": "arxiv", "stage": "arxiv"}]})
    _, rows = bench.aggregate(base)
    assert next(r for r in rows if r["phase"] == "arxiv")["execution_mode"] == "cold"
    assert next(r for r in rows if r["phase"] == "s2")["execution_mode"] == "unknown"


def test_missing_archive_size_does_not_reuse_per_version_payload(corpus):
    base, _ = corpus
    manifest = next((base / MEMBER / "official").rglob("manifest.json"))
    value = json.loads(manifest.read_text())
    value.pop("source_archives")
    write(manifest, value)
    result, _ = bench.aggregate(base)
    size = result["members"][MEMBER]["output_size"]
    assert size["official_export_bytes"] > 0
    assert size["source_archives_bytes"] is None
    assert size["final_output_storage_bytes"] is None
    assert result["status"] == "INCOMPLETE"


def test_malformed_record_structure_is_reported(corpus):
    base, reports = corpus
    write(reports / "03_sessions" / "observed" / "stages" / "bad_shape.json",
          {"session_id": "arxiv", "configuration": ["not", "an", "object"]})
    result, _ = bench.aggregate(base)
    assert result["errors"][0]["error"] == "invalid_record_shape"
    assert result["status"] == "INCOMPLETE"


def test_other_accepted_runtime_session_is_not_a_mismatch(corpus):
    """24120035 chạy phiên ở cả 1fb4f6f và f08804f; cả hai thuộc tập chấp nhận."""
    base, reports = corpus
    other = next(sha for sha in bench.RUNTIMES.accepted_session_runtimes
                 if sha != bench.RUNTIMES.member_runtime(MEMBER))
    path = reports / "03_sessions" / "observed" / "stages" / "s2_s2.json"
    row = json.loads(path.read_text())
    row["commit"] = other[:7]
    write(path, row)
    result, rows = bench.aggregate(base)
    assert result["status"] == "COMPLETE"
    assert not any("runtime_mismatch" in r["flags"] for r in rows)
    member = result["members"][MEMBER]
    assert member["official_runtime"] == bench.RUNTIMES.member_runtime(MEMBER)
    assert other[:7] in member["session_runtime_commits"]


def test_official_manifest_from_wrong_member_runtime_is_incomplete(corpus):
    base, _ = corpus
    manifest = next((base / MEMBER / "official").rglob("manifest.json"))
    value = json.loads(manifest.read_text())
    value["code_commit"] = next(sha for sha in bench.RUNTIMES.accepted_session_runtimes
                                if sha != bench.RUNTIMES.member_runtime(MEMBER))
    write(manifest, value)
    result, _ = bench.aggregate(base)
    assert result["status"] == "INCOMPLETE"
    assert result["members"][MEMBER]["output_size"]["reason"] == "official_runtime_mismatch"


@pytest.mark.parametrize("line", ["24120260 done 941 files rc=1 2026-12-04T08:17:30Z", "24120260 failed",
                                  "24120260 done 941 files rc=0 extra junk"])
def test_cli_gate_rejects_failed_or_malformed_copy(corpus, tmp_path, line):
    base, _ = corpus
    output = base.parent / (base.name + "-rejected")
    (base / "evidence_copy.log").write_text(line + "\n")
    assert bench.main(["--base-dir", str(base), "--output-dir", str(output)]) == 2
    assert not output.exists()


def test_interrupted_arxiv_session_recovers_from_running_attempt_log(corpus):
    """VM dừng giữa cohort: envelope và observation source chưa đóng, attempt log đã checkpoint."""
    base, reports = corpus
    path = reports / "03_sessions" / "arxiv" / "session.json"
    env = json.loads(path.read_text())
    env.update(finished_at=None, wall_seconds=None, status="running")
    write(path, env)
    stages = reports / "03_sessions" / "observed" / "stages"
    running = observation("arxiv", "running-source", "source", 25, 0)
    running.update(cohort=2, execution_status="running", finished_at=None, wall_seconds=None,
                   result=None, resources=None)
    write(stages / "arxiv_running.json", running)
    second = "2501.02643"
    write(reports / "04_arxiv_batches" / "logs" / "cohort_0002_x" / "attempts" / "crash.json",
          {"batch_id": "cohort_0002_x", "attempt_id": "crash", "status": "running",
           "started_at": at(26), "ended_at": None, "wall_seconds": 30,
           "papers": [{"arxiv_id": second, "state": "processed", "ended_at": at(40)}],
           "arxiv_http_requests": [{"request_started_at_utc": at(60).replace("+00:00", "Z"),
                                    "response_received_at_utc": at(61).replace("+00:00", "Z")}]})
    result, rows = bench.aggregate(base)
    arxiv = next(r for r in rows if r["session_id"] == "arxiv")
    # Mốc cuối là phản hồi HTTP lúc 61 s, muộn hơn wall checkpoint (26 + 30 = 56 s).
    assert arxiv["wall_source"] == "recovered_last_durable_event"
    assert arxiv["wall_seconds"] == 61
    assert arxiv["processed_papers"] == 2
    assert arxiv["blocking_flags"] == []
    cleanup = result["members"][MEMBER]["timing_cleanup"]
    assert cleanup["running_source_observations_without_result"] == 1
    assert result["members"][MEMBER]["discovery_timings"]["components"][
        "arxiv_discovery_and_version_history"]["status"] == "complete"


def test_interrupted_and_blocked_intervals_do_not_void_per_id_timings(corpus):
    base, reports = corpus
    path = reports / "03_sessions" / "observed" / "stages" / "arxiv_source.json"
    row = json.loads(path.read_text())
    intervals = row["result"]["timing_metrics"]["paper_intervals"]
    intervals[0]["revision_action"], intervals[0]["revision_seconds"] = "blocked", None
    intervals.insert(0, {"attempt_id": "crashed", "arxiv_id": AID, "state": "in_progress",
                         "wall_seconds": None, "discovery_action": "not_attempted",
                         "discovery_status": None, "discovery_seconds": None,
                         "revision_action": "not_attempted", "revision_seconds": None})
    write(path, row)
    result, _ = bench.aggregate(base)
    member = result["members"][MEMBER]
    assert member["timing_cleanup"]["in_progress_intervals_without_wall"] == 1
    assert member["timing_cleanup"]["blocked_revision_without_request"] == 1
    assert member["paper_timings"]["status"] == "complete"
    assert member["paper_timings"]["papers"][0]["total_seconds"] == 11
    assert member["discovery_timings"]["components"]["arxiv_discovery_and_version_history"]["wall_seconds"] == 2


def test_out_of_scope_phases_do_not_block_or_add_time(corpus):
    base, reports = corpus
    for phase in ("normalization", "export"):
        (reports / "03_sessions" / phase / "session.json").unlink()
        (reports / "03_sessions" / "observed" / "stages" / f"{phase}_{phase}.json").unlink()
    result, _ = bench.aggregate(base)
    assert result["status"] == "COMPLETE"
    assert result["members"][MEMBER]["missing_phases"] == []
    assert result["phases"]["export"]["status"] == "NOT_MEASURED"
    assert result["group"]["wall_seconds"] == 60


def test_session_closed_without_work_counts_time_and_zero_papers(corpus):
    base, reports = corpus
    write(reports / "03_sessions" / "blink" / "session.json",
          {"session_id": "blink", "mssv": MEMBER, "stage": "arxiv", "status": "finished",
           "started_at": at(500), "finished_at": at(501), "wall_seconds": 1,
           "runtime_commit": bench.RUNTIMES.member_runtime(MEMBER),
           "environment": {"is_colab": True, "accelerator": "cpu"}})
    result, rows = bench.aggregate(base)
    blink = next(r for r in rows if r["session_id"] == "blink")
    assert blink["processed_papers"] == 0 and blink["status"] == "COMPLETE"
    assert "no_work_session" in blink["flags"]
    assert result["group"]["wall_seconds"] == 61


def test_archive_size_from_drive_listing_when_manifest_lacks_it(corpus, tmp_path):
    base, reports = corpus
    manifest = next((base / MEMBER / "official").rglob("manifest.json"))
    value = json.loads(manifest.read_text())
    value.pop("source_archives")
    write(manifest, value)
    write(reports / "05_checkpoints" / "selection" / "selection.json", {"mssv": MEMBER, "cohorts": [1]})
    listing = tmp_path.parent / (tmp_path.name + "-listing")
    files = [{"Name": f"cohort_0001_{kind}{ext}", "Size": 10, "IsDir": False}
             for kind in ("corpus", "bbl_artifacts") for ext in (".tar.gz", ".manifest.json", ".tar.gz.sha256")]
    files.append({"Name": "cohort_0001_corpus.tar.gz.bak_1", "Size": 999, "IsDir": False})
    write(listing / f"{MEMBER}.json", files)
    size = bench.aggregate(base, listing)[0]["members"][MEMBER]["output_size"]
    assert size["source_archives_bytes"] == 60 and size["source_archives_source"] == "drive_archive_listing"
    assert size["final_output_storage_bytes"] == size["official_export_bytes"] + 60
    write(listing / f"{MEMBER}.json", files[1:])
    size = bench.aggregate(base, listing)[0]["members"][MEMBER]["output_size"]
    assert size["source_archives_bytes"] is None
