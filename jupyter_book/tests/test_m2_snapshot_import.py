"""Synthetic bundles stay in pytest temp directories, never in report data."""
import csv
import importlib.util
import io
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("m2_snapshot", ROOT / "scripts/import_m2_snapshot.py")
snapshot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snapshot)


def csv_data(rows, columns):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


@pytest.fixture
def bundle(tmp_path):
    def create(**changes):
        folder = tmp_path / "snapshot-test-fixture"
        folder.mkdir(exist_ok=True)
        c1, c2 = "cohort_0001_corpus", "cohort_0002_corpus"
        rows = [dict(cohort=c1, arxiv_id="2501.00001", version=1, status="success", audit_outcome="verified", elements_count=2),
                dict(cohort=c1, arxiv_id="2501.00001", version=2, status="empty_no_tex", audit_outcome="verified", elements_count=0),
                dict(cohort=c2, arxiv_id="2501.00002", version=1, status="success", audit_outcome="failed", elements_count=99)]
        data = dict(status="partial", corpus_range=[c1, c2], cohorts_completed=[c1], cohorts_completed_count=1,
                    cohorts_requested=2, cohort_start=1, cohort_end=2, requested_candidate_positions=200,
                    versions=3, papers=2, statuses={"success": 2, "empty_no_tex": 1},
                    verified_statuses={"success": 1, "empty_no_tex": 1}, verified_versions=2,
                    rate_denominators={"version_rates": 2}, version_success_rate_percent=50,
                    tables={"elements": 2, "hierarchy": 1, "bibtex": 1}, error_categories={},
                    measured_active_seconds=12, interrupted_intervals_unmeasured=1,
                    throughput_versions_per_second=None, timing_scope="measured cohort intervals only",
                    per_version_timing="worker wall only", run_id="TEST_FIXTURE_ONLY",
                    timestamp="2026-12-04T00:00:00+00:00", parser_shas=["a" * 40],
                    provenance={"parser_sha": "a" * 40, "parser_fingerprint": "b" * 64},
                    rate_scope="audit-verified", table_scope="verified union rows")
        data.update(changes)
        files = {"benchmark_summary.json": snapshot.encoded(data),
                 "paper_results.csv": csv_data(rows, list(rows[0])),
                 "benchmark_summary.csv": csv_data([dict(cohort="ALL_REQUESTED", versions=3, elements=2, hierarchy=1, bibtex=1)], ["cohort", "versions", "elements", "hierarchy", "bibtex"]),
                 "m2_errors.csv": b"error_category,error_type\n",
                 "error_statistics.csv": b"error_category,count\n"}
        for name, content in files.items():
            (folder / name).write_bytes(content)
        checksums = snapshot.encoded({name: snapshot.sha(content) for name, content in files.items()})
        (folder / "report_checksums.json").write_bytes(checksums)
        (folder / "READY.json").write_bytes(snapshot.encoded(dict(signature="fixture", status=data["status"], corpus_range=data["corpus_range"], checksums_sha256=snapshot.sha(checksums))))
        return folder
    return create


def test_import_uses_verified_denominator_and_preserves_missing_benchmark(bundle):
    summary, bench = snapshot.convert(bundle())
    assert summary["parsing_overview"]["total_versions_processed"] == 3
    assert summary["parsing_overview"]["successful_parsed_versions"] == 1
    assert summary["parsing_overview"]["parsing_success_rate_percent"] == 50
    assert summary["outcome_counts"]["observed"]["success"] == 2
    assert summary["deduplication_metrics"]["elements_before_dedup"] == 2
    assert summary["deduplication_metrics"]["bibtex_entries_before_dedup"] is None
    assert bench["time_metrics"]["total_wall_time_seconds"] is None
    assert bench["observed_metrics"]["measured_active_seconds"] == 12
    assert bench["observed_metrics"]["throughput_versions_per_second"] is None
    assert "input_drive_dir" not in str(summary["provenance"])


def test_changed_snapshot_is_rejected_before_apply(bundle):
    folder = bundle()
    (folder / "paper_results.csv").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="Checksum mismatch"):
        snapshot.convert(folder)


@pytest.mark.parametrize("changes,match", [
    ({"version_success_rate_percent": 100}, "wrong denominator"),
    ({"status": "complete"}, "Completion status"),
    ({"throughput_versions_per_second": 2}, "unmeasured intervals"),
])
def test_semantically_inconsistent_bundle_is_rejected(bundle, changes, match):
    with pytest.raises(ValueError, match=match):
        snapshot.convert(bundle(**changes))


def test_apply_backs_up_inputs_and_receipt_detects_mixed_edits(bundle, tmp_path, monkeypatch):
    summary, benchmark = snapshot.convert(bundle())
    monkeypatch.setattr(snapshot, "ROOT", tmp_path)
    data = tmp_path / "report_book/data"
    data.mkdir(parents=True)
    for name in snapshot.OUTPUTS:
        (data / name).write_bytes(snapshot.encoded({"is_placeholder": True}))
    m1 = data / "m1_summary.json"
    m1.write_bytes(b'untouched M1 sentinel')
    backup = snapshot.apply_snapshot(summary, benchmark)
    assert (backup / "m2_summary.json").exists()
    assert snapshot.check_current() == "partial"
    assert m1.read_bytes() == b'untouched M1 sentinel'
    (data / "m2_summary.json").write_bytes(b'{}')
    with pytest.raises(ValueError, match="same snapshot|receipt mismatch"):
        snapshot.check_current()


def test_validated_fixture_renders_charts_without_writing_report_data(bundle, monkeypatch):
    import plotly.graph_objects as go
    helper_spec = importlib.util.spec_from_file_location("m2_renderer", ROOT / "report_book/m2/report_support.py")
    helper = importlib.util.module_from_spec(helper_spec)
    helper_spec.loader.exec_module(helper)
    summary, _ = snapshot.convert(bundle())
    figures = []
    monkeypatch.setattr(helper, "read_artifact", lambda *a, **k: summary)
    monkeypatch.setattr(helper, "table", lambda *a: None)
    monkeypatch.setattr(helper, "notice", lambda *a: None)
    monkeypatch.setattr(go.Figure, "show", lambda self, **k: figures.append(self.to_plotly_json()))
    helper.m2_results()
    assert len(figures) == 2  # Measured elements comparison, then verified outcomes.
    outcomes = figures[-1]["data"][0]
    assert dict(zip(outcomes["x"], outcomes["y"])) == {"success": 1, "empty_no_tex": 1}
