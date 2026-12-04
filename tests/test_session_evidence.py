"""Offline checks for scoped and durable execution evidence."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from src.m1.runtime.sessions import SessionBudget, observe_stage


def make_runner(tmp_path, session_id='test'):
    from src.m1.storage.layout import DriveLayout
    from src.m1.runtime.sessions import start_session_envelope
    layout = DriveLayout(tmp_path / 'drive' / '24120260')
    runner = SimpleNamespace(corpus_dir=tmp_path / 'corpus', scratch_dir=tmp_path / 'scratch', layout=layout)
    runner.corpus_dir.mkdir()
    runner.scratch_dir.mkdir()
    start_session_envelope(layout.sessions, session_id, 's2')
    return runner


def stage_files(runner):
    return sorted(runner.layout.sessions.glob('*/stages/*.json'))


def test_observation_persists_success_and_excludes_paper_payload(tmp_path):
    runner = make_runner(tmp_path)
    result = {'stopped': True, 'stop_reason': {'http_status': 429}, 'papers': ['private']}
    assert observe_stage(runner, 's2', 151, lambda: result, session_id='test') == result
    record = json.loads(stage_files(runner)[0].read_text())
    assert record['execution_status'] == 'returned'
    assert record['result']['stop_reason']['http_status'] == 429
    assert 'papers' not in record['result']
    assert record['wall_seconds'] >= 0
    assert record['resources']['ram']['sample_count'] >= 1
    assert record['completeness'].startswith('partial')


def test_observation_persists_exception_without_exception_message(tmp_path):
    runner = make_runner(tmp_path)
    def fail():
        raise ValueError('secret should not be persisted')
    with pytest.raises(ValueError):
        observe_stage(runner, 'source', 151, fail, session_id='test')
    data = stage_files(runner)[0].read_text()
    record = json.loads(data)
    assert record['execution_status'] == 'raised'
    assert record['error_type'] == 'ValueError'
    assert 'secret' not in data


def test_summarize_rejects_overlap_missing_and_duplicates():
    from src.m1.runtime.sessions import summarize_observations
    row = dict(observation_id='one', started_at='2026-01-01T00:00:00+00:00',
               finished_at='2026-01-01T00:00:10+00:00', wall_seconds=8.0,
               execution_status='returned')
    second = dict(row, observation_id='two', started_at='2026-01-01T00:00:10+00:00',
                  finished_at='2026-01-01T00:00:20+00:00')
    assert summarize_observations([row, second])['measured_wall_seconds'] == 16
    assert not summarize_observations([row, second])['end_to_end_complete']
    assert summarize_observations([row, row])['measured_wall_seconds'] is None
    assert summarize_observations([row, dict(second, started_at='2026-01-01T00:00:09+00:00')])['status'] == 'incomplete'
    assert summarize_observations([dict(row, finished_at=None)])['status'] == 'incomplete'


def test_workflow_summary_refuses_missing_stages_and_compares_matching_scope():
    from src.m1.runtime.sessions import summarize_workflow, compare_workflows
    resource={'ram': {'status':'collected','sample_count':2,'sum_sample_bytes':30,'sampled_peak_bytes':20},
              'disk': {'status':'collected','sampled_peak_bytes':50}}
    row={'observation_id':'a','stage':'source','cohort':151,
         'started_at':'2026-01-01T00:00:00+00:00','finished_at':'2026-01-01T00:00:02+00:00',
         'wall_seconds':2.0,'execution_status':'returned','resources':resource,'result':{}}
    incomplete=summarize_workflow([row],[('source',151),('s2',151)])
    assert incomplete['active_seconds'] is None and incomplete['missing_stages']==[['s2',151]]
    complete=summarize_workflow([row],[('source',151)])
    assert complete['active_seconds']==2 and complete['sampled_average_ram_bytes']==15
    assert complete['end_to_end_complete'] is False
    keys={'selection_fingerprint':'x','data_signature':'y','environment_fingerprint':'z',
          'starting_state_fingerprint':'w','measurement_protocol':'v1'}
    eligible_summary = {**complete, **keys, 'end_to_end_complete': True, 'end_to_end_wall_seconds': 8}
    assert compare_workflows(eligible_summary, eligible_summary)['delta_seconds'] == 0
    assert not compare_workflows(eligible_summary, {**eligible_summary, 'data_signature':'other'})['eligible']
    assert not compare_workflows({**complete, **keys}, {**complete, **keys})['eligible']


def test_session_budget_uses_soft_deadline_at_paper_boundaries():
    now = [100.0]
    budget = SessionBudget(10, clock=lambda: now[0])
    assert budget.remaining_seconds == 10
    assert not budget.should_stop()
    now[0] = 110.0
    assert budget.should_stop()
    assert budget.snapshot()["remaining_seconds"] == 0


def test_session_envelope_persists_total_wall_and_detects_abrupt_run(tmp_path):
    from src.m1.runtime.sessions import finish_session_envelope, start_session_envelope
    from src.m1.storage.layout import DriveLayout
    layout = DriveLayout(tmp_path / "24120260")
    path = start_session_envelope(layout.sessions, "closed00aa", "arxiv")
    assert path.name == "session.json" and path.parent.name.endswith("_arxiv_osed00aa")
    assert (path.parent / "stages").is_dir()
    assert layout.session_dir("closed00aa") == path.parent
    result = finish_session_envelope(path, started_monotonic=10.0, clock=lambda: 13.5)
    assert result["status"] == "finished" and result["wall_seconds"] == 3.5
    readme = layout.readme.read_text(encoding="utf-8")
    assert "03_sessions" in readme and path.parent.name in readme and "xong" in readme
    interrupted = start_session_envelope(layout.sessions, "interrupted", "s2")
    data = json.loads(interrupted.read_text())
    assert data["status"] == "running" and data["finished_at"] is None
    with pytest.raises(ValueError, match="started"):
        observe_stage(SimpleNamespace(corpus_dir=tmp_path, scratch_dir=tmp_path, layout=layout),
                      "s2", 151, lambda: None, session_id="neverstarted")


def test_workflow_summary_validates_validation_stage_status():
    from src.m1.runtime.sessions import summarize_workflow
    resource = {'ram': {'status': 'collected', 'sample_count': 1, 'sum_sample_bytes': 10, 'sampled_peak_bytes': 10},
                'disk': {'status': 'collected', 'sampled_peak_bytes': 20}}
    base = {'observation_id': 'v1', 'stage': 'validation', 'cohort': 0,
            'started_at': '2026-01-01T00:00:00+00:00', 'finished_at': '2026-01-01T00:00:02+00:00',
            'wall_seconds': 2.0, 'execution_status': 'returned', 'resources': resource}
    for bad_status in ('interrupted', 'budget_exhausted', 'running'):
        summary = summarize_workflow([{**base, 'result': {'status': bad_status}}], [('validation', 0)])
        assert summary['missing_stages'] == [['validation', 0]]
        assert summary['active_seconds'] is None
    completed = summarize_workflow([{**base, 'result': {'status': 'completed'}}], [('validation', 0)])
    assert completed['missing_stages'] == []
    assert completed['active_seconds'] == 2.0


def test_validation_data_signature_uses_evidence_fingerprint_when_reconciled():
    from src.m1.phases.benchmark_summary import _validation_data_signature

    sha_a = "a" * 64
    sha_b = "b" * 64
    sha_c = "c" * 64
    selection = {
        "cohorts": [151],
        "pairs": [("24120260", "2501.02642"), ("24120260", "2501.02643"), ("24120260", "2501.02644")],
    }
    report = {
        "status": "completed",
        "issues": [],
        "ready_for_m3": ["2501.02642"],
        "source_exceptions": {"2501.02643": {"v1": {"status": "size_limit"}}},
        "papers": {
            "2501.02642": {"source_status": "found_source_complete"},
            "2501.02643": {"source_status": "source_incomplete"},
            "2501.02644": {"source_status": "not_found"},
        },
        "evidence_fingerprint": {
            "sha256": sha_a,
            "cohorts": {"151": {"archive_manifest_sha256": sha_b, "s2_checkpoint_sha256": sha_c}},
        },
    }
    assert _validation_data_signature(selection, report) == sha_a


def test_validation_data_signature_returns_none_when_incomplete_or_missing_evidence():
    from src.m1.phases.benchmark_summary import _validation_data_signature

    sha_a = "a" * 64
    sha_b = "b" * 64
    sha_c = "c" * 64
    selection = {
        "cohorts": [151],
        "pairs": [("24120260", "2501.02642"), ("24120260", "2501.02643")],
    }
    base = {
        "status": "completed",
        "issues": [],
        "ready_for_m3": ["2501.02642"],
        "source_exceptions": {},
        "papers": {
            "2501.02642": {"source_status": "found_source_complete"},
            "2501.02643": {"source_status": "not_found"},
        },
        "evidence_fingerprint": {
            "sha256": sha_a,
            "cohorts": {"151": {"archive_manifest_sha256": sha_b, "s2_checkpoint_sha256": sha_c}},
        },
    }
    assert _validation_data_signature(selection, {**base, "status": "interrupted"}) is None
    assert _validation_data_signature(selection, {**base, "issues": [{"issue": "x"}]}) is None
    assert _validation_data_signature(selection, {**base, "ready_for_m3": []}) is None
    assert _validation_data_signature(selection, {
        **base,
        "evidence_fingerprint": {
            "sha256": sha_a,
            "cohorts": {"151": {"archive_manifest_sha256": sha_b, "s2_checkpoint_sha256": None}},
        },
    }) is None


def test_group_observation_rollup_requires_stage_coverage_and_separates_session_gaps():
    from src.m1.runtime.sessions import aggregate_group_observations
    resource = {"ram": {"status": "collected", "sample_count": 1,
                        "sum_sample_bytes": 10, "sampled_peak_bytes": 10},
                "disk": {"status": "collected", "sampled_peak_bytes": 20}}
    rows = []
    stages = (("source", "s1", 1, 1), ("s2", "s2", 24, 1), ("audit", "s2", 26, 0))
    for index, (stage, session_id, second, cohort) in enumerate(stages):
        result_payload = ({"is_reconciled": True, "integrity_failed_papers": 0}
                          if stage == "audit" else {"status": "source_complete" if stage == "source" else "complete"})
        rows.append({"observation_id": str(index), "session_id": session_id,
                     "stage": stage, "cohort": cohort,
                     "started_at": f"2026-01-01T00:00:{second:02d}+00:00",
                     "finished_at": f"2026-01-01T00:00:{second + 1:02d}+00:00",
                     "wall_seconds": 1.0, "execution_status": "returned", "resources": resource,
                     "configuration": {"mssv": "m"} if stage == "audit" else {},
                     "result": result_payload})
    envelopes = [
        {"session_id": "s1", "started_at": "2026-01-01T00:00:00+00:00",
         "finished_at": "2026-01-01T00:00:04+00:00", "wall_seconds": 4.0, "status": "finished"},
        {"session_id": "s2", "started_at": "2026-01-01T00:00:24+00:00",
         "finished_at": "2026-01-01T00:00:28+00:00", "wall_seconds": 4.0, "status": "finished"},
    ]
    result = aggregate_group_observations(rows, members=["m"], cohorts_by_member={"m": [1]},
                                          session_envelopes=envelopes)
    assert result["status"] == "measured_intervals"
    assert result["known_active_seconds"] == 3
    assert result["session_gaps_seconds"] == 20
    assert result["end_to_end_wall_seconds"] == 8
    assert result["end_to_end_complete"] is False
    assert result["expected_id_count"] is None


def test_group_observation_rollup_rejects_unfinished_session_envelope():
    from src.m1.runtime.sessions import aggregate_group_observations
    result = aggregate_group_observations([], members=[], cohorts_by_member={}, session_envelopes=[{}])
    assert result["status"] == "incomplete"
    assert result["end_to_end_wall_seconds"] is None
