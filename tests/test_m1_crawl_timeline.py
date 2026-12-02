"""Mẫu thu nhỏ theo attempt log/checkpoint thật, không chứa thông tin xác thực."""
import json

from scripts import m1_crawl_timeline as timeline


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_real_nested_discovery_and_checkpoint_are_distinct(tmp_path, monkeypatch):
    member, aid = "24120260", "2501.02642"
    monkeypatch.setattr(timeline, "iter_assigned_ids", lambda: iter([(member, aid)]))
    root = tmp_path / member / "evidence" / member
    log = root / "logs" / "batch" / "attempts" / "attempt.json"
    # cached giữ ngày retrieved_at cũ; mốc xuất/checkpoint không đổi ngày discovery.
    write(log, {"batch_id": "batch", "attempt_id": "attempt", "papers": [{
        "arxiv_id": aid, "result": {
            "discovery": {"action": "queried", "query_started_at": "2026-11-13T06:11:26+00:00",
                          "queried_at": "2026-11-13T06:11:27+00:00"},
            "revision_history": {"action": "cached", "retrieved_at": "2026-11-12T01:56:59Z"}}}]})
    checkpoint = root / "reports" / "phase_checkpoints" / "fp" / "s2" / "cohort_0151" / "checkpoint.json"
    write(checkpoint, {"stage": "s2", "cohort": 151, "updated_at": "2026-11-30T10:00:00Z",
                       "status": "complete", "session_id": "s2"})
    manifest = tmp_path / member / "official" / "manifest.json"
    write(manifest, {"created_at": "2026-12-01T10:00:00Z", "code_commit": "54e13ad"})
    session = {"mssv": member, "phase": "arxiv", "session_id": "arxiv",
               "runtime_commit": "f905c40", "testbed": "UNVERIFIED", "wall_seconds": 10,
               "started_at_utc": "2026-11-13T06:00:00Z", "finished_at_utc": "2026-11-13T07:00:00Z",
               "evidence_files": [str(log.relative_to(tmp_path))]}
    benchmark = {"sessions": [session], "members": {member: {"output_size": {
        "official_manifest": str(manifest.relative_to(tmp_path))}}}}
    rows, details = timeline.build_timeline(tmp_path, benchmark)
    discovery = next(r for r in rows if r["phase"] == "discovery")
    assert discovery["first_start_utc"] == "2026-11-12T01:56:59+00:00"
    assert discovery["last_end_utc"] == "2026-11-13T06:11:27+00:00"
    assert discovery["sessions"] == 1
    assert discovery["runtime_commits"] == "f905c40"
    export = next(r for r in rows if r["phase"] == "export")
    assert export["first_start_utc"] is export["last_end_utc"] is None
    assert export["sessions"] == 0
    member_details = details["members"][member]
    assert member_details["checkpoints"][0]["updated_at"] == "2026-11-30T10:00:00Z"
    assert member_details["official_created_at"] == "2026-12-01T10:00:00Z"
    assert member_details["phases"]["arxiv"]["verified_colab_cpu_sessions"] == 0
    assert details["errors"] == []
    # Log không ghép được vẫn chứng minh ngày truy vấn, không chứng minh số phiên.
    session["evidence_files"] = []
    rows, details = timeline.build_timeline(tmp_path, benchmark)
    discovery = next(r for r in rows if r["phase"] == "discovery")
    assert discovery["sessions"] is None
    assert discovery["runtime_commits"] == ""
    assert details["members"][member]["discovery"]["unassigned_attempt_files"]


def test_missing_member_and_unclosed_observations_do_not_invent_sessions(tmp_path, monkeypatch):
    monkeypatch.setattr(timeline, "iter_assigned_ids", lambda: iter([("missing", "2501.02642")]))
    rows, details = timeline.build_timeline(tmp_path, {
        "sessions": [], "members": {"missing": {"output_size": {}}}})
    assert all(r["first_start_utc"] is r["last_end_utc"] is None for r in rows)
    assert all(r["sessions"] == 0 for r in rows)
    assert details["members"]["missing"]["discovery"]["timestamped_id_count"] == 0
    assert timeline.bounds(["2026-12-01T10:00:00", None, "bad"]) == (None, None)
    obs = tmp_path / "missing/evidence/missing/reports/stage_observations/unfinished.json"
    write(obs, {"started_at": "2026-11-30T10:00:00Z", "finished_at": "2026-11-30T11:00:00Z"})
    rows, details = timeline.build_timeline(tmp_path, {"sessions": [{
        "mssv": "missing", "phase": "s2", "session_id": "unfinished", "wall_seconds": None,
        "started_at_utc": "2026-11-30T09:00:00Z", "finished_at_utc": None,
        "testbed": "UNVERIFIED", "runtime_commit": None,
        "evidence_files": [str(obs.relative_to(tmp_path))],
    }], "members": {"missing": {"output_size": {}}}})
    s2 = next(r for r in rows if r["phase"] == "s2")
    assert s2["last_end_utc"] == "2026-11-30T11:00:00+00:00"
    assert s2["sessions"] == 1
    assert details["members"]["missing"]["phases"]["s2"]["unclosed_session_ids"] == ["unfinished"]
