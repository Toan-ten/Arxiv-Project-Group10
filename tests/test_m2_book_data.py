"""Book statistics are computed from finalized reports, never estimated."""
import csv
import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from scripts import m2_book_data as book

VERSION_FIELDS = ["cohort", "arxiv_id", "version", "status", "raw_body_success", "gate_accepted",
                  "quarantined", "error", "error_family"]
PAPER_FIELDS = ["cohort", "arxiv_id", "versions", "raw_body_success_versions",
                "all_versions_raw_body_success", "quarantined"]


def write_csv(path, fields, rows):
    with path.open("w", newline="", encoding="utf8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def report(tmp_path, name, *, cohort=1, sha="a" * 40, environment="colab-cpu", hierarchy=None,
           bib_before=5, versions=None):
    root = tmp_path / name
    root.mkdir()
    versions = versions or [("2508.00001", 1, "success", "True", "none"),
                            ("2508.00001", 2, "parse_error", "False", "command:foo"),
                            ("2508.00002", 1, "empty_no_tex", "False", "none")]
    write_csv(root / "version_results.csv", VERSION_FIELDS, [
        dict(cohort=cohort, arxiv_id=a, version=v, status=s, raw_body_success=s == "success",
             gate_accepted=g, quarantined=False, error="", error_family=f) for a, v, s, g, f in versions])
    write_csv(root / "paper_results.csv", PAPER_FIELDS, [
        dict(cohort=cohort, arxiv_id="2508.00001", versions=2, raw_body_success_versions=1,
             all_versions_raw_body_success=False, quarantined=False),
        dict(cohort=cohort, arxiv_id="2508.00002", versions=1, raw_body_success_versions=0,
             all_versions_raw_body_success=False, quarantined=False)])
    s = pa.string()
    pq.write_table(pa.table({"element_id": ["r", "h", "s1", "s2"], "arxiv_id": ["2508.00001"] * 4,
                             "kind": ["document", "heading", "sentence", "sentence"],
                             "content": ["Version 1 root", "Intro", "A.", "B."]}), root / "elements.parquet")
    edges = hierarchy or [("2508.00001", 1, "h", "r"), ("2508.00001", 1, "s1", "h"), ("2508.00001", 1, "s2", "h")]
    pq.write_table(pa.table({"arxiv_id": pa.array([e[0] for e in edges], s),
                             "version": pa.array([e[1] for e in edges], pa.int64()),
                             "element_id": pa.array([e[2] for e in edges], s),
                             "parent_id": pa.array([e[3] for e in edges], s)}), root / "hierarchy.parquet")
    summary = dict(parser_sha=sha, parser_fingerprint="f" * 64, workflow="m2-final-native-sequential-v3",
                   completed_cohorts=[cohort], release_label="PARTIAL_WORKING_OUTPUT", processing_status="COMPLETE",
                   gate_accepted_body_versions=1, elements_before_dedup=6, elements_after_dedup=4,
                   bibliography_before_dedup=bib_before, bibliography_after_dedup=3, table_output_bytes=100,
                   external_bbl_diagnostics=[dict(consumed=True), dict(consumed=False)],
                   cohort_metrics=[dict(cohort=cohort, wall_seconds=10.0, peak_rss_bytes=1000, native_cached_papers=0,
                                        measurement_scope="cohort", ram_scope="sampled",
                                        environment=dict(measurement_environment=environment))])
    (root / "benchmark_summary.json").write_text(json.dumps(summary), encoding="utf8")
    return root


def test_rates_carry_numerator_and_denominator_and_dedup_counts(tmp_path):
    summary, benchmark, rows = book.build([report(tmp_path, "m")])
    assert summary["versions"] == 3 and summary["publications"] == 2
    assert summary["rates"]["body_success_over_all_versions"] == dict(numerator=1, denominator=3, value=1 / 3)
    # empty_no_tex has no TeX to parse, so it leaves the second denominator.
    assert summary["rates"]["body_success_over_versions_with_tex"] == dict(numerator=1, denominator=2, value=0.5)
    assert summary["deduplication"]["bibtex"] == dict(before=5, after=3, removed=dict(numerator=2, denominator=5, value=0.4))
    assert summary["deduplication"]["elements"]["removed"]["numerator"] == 2
    assert summary["hierarchy"]["max_depth"] == 2 and summary["hierarchy"]["trees"] == 1
    assert summary["error_families"] == {"command:foo": 1}
    assert summary["external_bbl"] == dict(archives=2, consumed_archives=1)
    assert benchmark["seconds_per_publication"]["value"] == 5.0
    assert len(rows) == 3


def test_benchmark_is_valid_only_for_colab_cpu_over_200_cohorts(tmp_path):
    assert book.build([report(tmp_path, "m")])[1]["valid_for_report"] is False
    local = book.build([report(tmp_path, "local", environment="local")])[1]
    assert local["measurement_environments"] == ["local"] and not local["valid_for_report"]


def test_missing_counter_gives_null_not_zero(tmp_path):
    summary, _, _ = book.build([report(tmp_path, "m", bib_before=None)])
    assert summary["deduplication"]["bibtex"]["before"] is None
    assert summary["deduplication"]["bibtex"]["removed"] is None
    assert book.ratio(0, 0)["value"] is None


def test_reports_from_different_parsers_or_overlapping_cohorts_are_refused(tmp_path):
    first = report(tmp_path, "a")
    with pytest.raises(ValueError, match="different parser"):
        book.build([first, report(tmp_path, "b", cohort=2, sha="b" * 40)])
    with pytest.raises(ValueError, match="more than one report"):
        book.build([first, report(tmp_path, "c")])


def test_non_contiguous_hierarchy_rows_stop_depth_computation(tmp_path):
    edges = [("2508.00001", 1, "h", "r"), ("2508.00002", 1, "x", "y"), ("2508.00001", 1, "s1", "h")]
    with pytest.raises(ValueError, match="not contiguous"):
        book.build([report(tmp_path, "m", hierarchy=edges)])


def test_cli_writes_the_four_book_files(tmp_path):
    out = tmp_path / "book"
    book.main([str(report(tmp_path, "m")), "--output", str(out)])
    assert {p.name for p in out.iterdir()} == {"m2_summary.json", "m2_benchmark.json", "m2_versions.csv",
                                                "m2_error_families.csv"}
