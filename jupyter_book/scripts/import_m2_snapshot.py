"""Validate a closed benchmark snapshot; optionally update only M2 report inputs."""
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import math
from pathlib import Path
import re
import shutil

ROOT = Path(__file__).resolve().parents[1]
FILES = {"benchmark_summary.json", "benchmark_summary.csv", "paper_results.csv",
         "m2_errors.csv", "error_statistics.csv"}
OUTPUTS = ("m2_summary.json", "m2_benchmark.json")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def count(value, label):
    require(type(value) is int and value >= 0, f"Invalid nonnegative count: {label}")
    return value


def convert(folder):
    folder = Path(folder).resolve()
    require(not folder.name.startswith('.building-'), "Snapshot is still being written")
    blobs = {}
    for name in FILES | {"report_checksums.json", "READY.json"}:
        path = folder / name
        require(path.resolve().is_relative_to(folder) and not path.is_symlink(), f"Invalid snapshot path: {name}")
        blobs[name] = path.read_bytes()
    checksums = json.loads(blobs["report_checksums.json"])
    ready = json.loads(blobs["READY.json"])
    require(set(checksums) == FILES, "Snapshot manifest must name exactly the five producer data files")
    require(sha(blobs["report_checksums.json"]) == ready["checksums_sha256"], "READY checksum mismatch")
    for name in FILES:
        require(sha(blobs[name]) == checksums[name], f"Checksum mismatch: {name}")
    data = json.loads(blobs["benchmark_summary.json"])
    require(data["status"] in {"complete", "partial"}, "Unknown snapshot status")
    require(ready["status"] == data["status"] and ready["corpus_range"] == data["corpus_range"], "READY scope/status mismatch")
    cohorts = data["corpus_range"]
    require(cohorts and len(set(cohorts)) == len(cohorts) and all(re.fullmatch(r"cohort_\d{4}_corpus", c) for c in cohorts), "Invalid cohort scope")
    completed = data["cohorts_completed"]
    require(len(set(completed)) == len(completed) and set(completed) <= set(cohorts), "Invalid completed cohorts")
    require(data["cohorts_completed_count"] == len(completed) and data["cohorts_requested"] == len(cohorts), "Cohort count mismatch")
    require((data["status"] == "complete") == (set(completed) == set(cohorts)), "Completion status disagrees with scope")
    rows = list(csv.DictReader(io.StringIO(blobs["paper_results.csv"].decode("utf-8-sig"))))
    keys = [(r["arxiv_id"], r["version"]) for r in rows]
    require(len(set(keys)) == len(keys), "Duplicate paper/version; do not combine overlapping batches")
    require(all(r["cohort"] in cohorts for r in rows), "Paper CSV contains out-of-scope cohorts")
    states = Counter(r["status"] for r in rows)
    require(len(rows) == count(data["versions"], "versions"), "Paper CSV/summary version mismatch")
    require(dict(states) == {k: v for k, v in data["statuses"].items() if count(v, k)}, "Observed status counts mismatch")
    require(len({r["arxiv_id"] for r in rows}) == count(data["papers"], "papers"), "Paper count mismatch")
    certified = [r for r in rows if r["audit_outcome"] == "verified"]
    require(all((r["cohort"] in completed) == (r["audit_outcome"] == "verified") for r in rows), "CSV audit scope disagrees with completed cohorts")
    verified = Counter(r["status"] for r in certified)
    require(dict(verified) == {k: v for k, v in data["verified_statuses"].items() if count(v, k)}, "Verified status counts mismatch")
    denominator = count(data["rate_denominators"]["version_rates"], "version denominator")
    require(denominator == len(certified) == data["verified_versions"], "Verified denominator mismatch")
    rate = 100 * verified["success"] / denominator if denominator else None
    supplied_rate = data["version_success_rate_percent"]
    require((rate is None and supplied_rate is None) or (rate is not None and type(supplied_rate) in {int, float} and math.isclose(rate, supplied_rate, abs_tol=1e-8)), "Version rate uses the wrong denominator")
    aggregate = [r for r in csv.DictReader(io.StringIO(blobs["benchmark_summary.csv"].decode("utf-8-sig"))) if r["cohort"] == "ALL_REQUESTED"]
    require(len(aggregate) == 1 and int(aggregate[0]["versions"]) == len(rows), "Missing/mismatched aggregate CSV row")
    tables = {k: count(data["tables"][k], f"table {k}") for k in ("elements", "hierarchy", "bibtex")}
    require(all(int(aggregate[0][k]) == v for k, v in tables.items()), "Union table CSV/JSON mismatch")
    require(all(count(v, k) >= 0 for k, v in data["error_categories"].items()), "Invalid error counts")
    measured = data.get("measured_active_seconds")
    require(measured is None or (type(measured) in {int, float} and math.isfinite(measured) and measured >= 0), "Invalid measured active time")
    interrupted = count(data["interrupted_intervals_unmeasured"], "unmeasured intervals")
    throughput = data.get("throughput_versions_per_second")
    require(not interrupted or throughput is None, "Throughput cannot cover unmeasured intervals")
    provenance = dict(run_id=data["run_id"], timestamp=data["timestamp"],
                      snapshot_signature=ready["signature"], input_sha256={k: sha(v) for k, v in blobs.items()},
                      parser_shas=data["parser_shas"],
                      runtime={k: data["provenance"].get(k) for k in ("parser_sha", "parser_source_commit", "parser_fingerprint", "release_commit")})
    require(provenance["run_id"] and provenance["timestamp"] and provenance["runtime"]["parser_fingerprint"], "Missing run provenance")
    before = None
    successful = [r for r in certified if r["status"] == "success"]
    if successful and all(r.get("elements_count", "").isdigit() for r in successful):
        before = sum(int(r["elements_count"]) for r in successful)
        require(before >= tables["elements"], "Element counts do not share the union-table scope")
    summary = dict(is_placeholder=False, status=data["status"], provenance=provenance,
        coverage={k: data[k] for k in ("cohort_start", "cohort_end", "cohorts_requested", "cohorts_completed_count", "requested_candidate_positions", "verified_versions", "rate_scope", "table_scope")},
        parsing_overview=dict(total_publications_processed=data["papers"], total_versions_processed=data["versions"],
            successful_parsed_versions=verified["success"], empty_records_versions=verified["empty_no_tex"],
            failed_parsing_versions=verified["parse_error"], parsing_success_rate_percent=rate),
        outcome_counts=dict(observed=dict(states), verified=dict(verified)),
        rate_denominators=data["rate_denominators"], output_tables=tables,
        deduplication_metrics=dict(elements_before_dedup=before, elements_after_dedup=tables["elements"],
            bibtex_entries_before_dedup=None, bibtex_entries_after_dedup=tables["bibtex"]),
        hierarchy_distribution=dict(avg_tree_depth=None, max_tree_depth=None),
        parse_errors_analysis=data["error_categories"],
        missing_metrics=["BibTeX trước union bao gồm recovery", "Độ sâu hierarchy và phân bố kind", "RAM/disk có phạm vi đo toàn hệ thống", "Wall đầu-cuối gồm các khoảng chưa đo"])
    environments = [{k: e.get(k) for k in ("event_id", "python", "platform", "logical_cpus", "machine")} for e in data.get("measurement_environments", [])]
    benchmark = dict(is_placeholder=False, status=data["status"], provenance=provenance,
        environment=dict(observed_invocations=environments),
        time_metrics=dict(total_wall_time_seconds=None, avg_time_per_publication_seconds=None, avg_time_per_version_seconds=None),
        memory_metrics=dict(peak_ram_mb=None, avg_ram_mb=None), storage_metrics=dict(peak_disk_usage_gb=None, final_parquet_output_gb=None),
        observed_metrics=dict(measured_active_seconds=measured, interrupted_intervals_unmeasured=interrupted,
                              throughput_versions_per_second=throughput),
        timing_scope=data["timing_scope"], per_version_timing=data["per_version_timing"])
    return summary, benchmark


def apply_snapshot(summary, benchmark):
    target = ROOT / "report_book/data"
    backup = ROOT / ".report-build/m2-imports" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup.mkdir(parents=True)
    output = {name: encoded(value) for name, value in zip(OUTPUTS, (summary, benchmark))}
    receipt = dict(provenance=summary["provenance"], outputs_sha256={k: sha(v) for k, v in output.items()})
    output["m2_snapshot_receipt.json"] = encoded(receipt)
    for name, blob in output.items():
        path = target / name
        require(not path.is_symlink(), f"Refuse symlink target: {name}")
        if path.exists():
            shutil.copy2(path, backup / name)
        pending = backup / (name + ".new")
        pending.write_bytes(blob)
    # Publish the receipt last; validation rejects mixed old/new inputs.
    for name in output:
        (backup / (name + ".new")).replace(target / name)
    return backup


def check_current():
    target = ROOT / "report_book/data"
    values = [json.loads((target / name).read_text(encoding="utf-8")) if (target / name).exists() else {"is_placeholder": True} for name in OUTPUTS]
    pending = [v.get("is_placeholder", True) for v in values]
    if all(pending):
        return "pending"
    require(not any(pending), "M2 summary and benchmark must belong to the same snapshot")
    receipt = json.loads((target / "m2_snapshot_receipt.json").read_text(encoding="utf-8"))
    for name, value in zip(OUTPUTS, values):
        require(sha((target / name).read_bytes()) == receipt["outputs_sha256"][name], f"M2 receipt mismatch: {name}; rerun the importer")
        require(value["provenance"] == receipt["provenance"], "M2 inputs have mismatched provenance")
    return values[0]["status"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", nargs="?")
    parser.add_argument("--apply", action="store_true", help="Update only the two M2 inputs and their receipt after validation")
    parser.add_argument("--check-current", action="store_true")
    args = parser.parse_args()
    try:
        if args.check_current:
            print("M2 inputs:", check_current())
            return 0
        if not args.snapshot:
            parser.error("Provide a closed snapshot directory, or --check-current")
        summary, benchmark = convert(args.snapshot)
        print("VALID snapshot:", summary["provenance"]["run_id"], summary["status"], summary["coverage"])
        if args.apply:
            print("Updated M2 inputs; prior files preserved at", apply_snapshot(summary, benchmark))
        else:
            print("Validation only; use --apply after reviewing scope and provenance")
        return 0
    except (ValueError, KeyError, OSError, TypeError) as error:
        print("M2 snapshot FAILED:", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
