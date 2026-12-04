"""Prepare a small, path-free report bundle from the completed Group 10 export.

No parser, network request, or raw corpus access. Large Parquet stays external.
"""
import argparse
from collections import Counter
import csv
import gzip
import hashlib
import io
import json
import math
import os
from pathlib import Path
import shutil
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
STATUSES = ("strict_success", "partial_success", "failed", "diagnostic_only")
MERGED_FILES = ("GROUP_MERGE_COMPLETE.json", "manifest.json", "source_members.json",
                "version_results.csv", "version_results.json", "benchmark_summary.json", "benchmark_by_member.json")
BENCH_FILES = ("benchmark_group10_m2.json", "per_member_benchmark.csv", "per_cohort_benchmark.csv", "benchmark_limitations.md")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_csv(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def csv_bytes(rows, columns):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def same(a, b, label):
    require(math.isclose(float(a), float(b), rel_tol=1e-10, abs_tol=1e-6), f"Reconciliation failed: {label}: {a} != {b}")


def prepare(merged, benchmark):
    merged, benchmark = Path(merged), Path(benchmark)
    marker, manifest = read_json(merged / MERGED_FILES[0]), read_json(merged / "manifest.json")
    require(marker.get("verified") is True, "Group merge is not marked verified")
    require(digest(merged / "manifest.json") == marker["manifest_sha256"], "Group manifest SHA-256 mismatch")
    source_hashes = {"merged/" + n: digest(merged / n) for n in MERGED_FILES}
    source_hashes.update({"benchmark/" + n: digest(benchmark / n) for n in BENCH_FILES})
    declared = {r["path"]: r for r in manifest["files_sha256"]}
    for name in MERGED_FILES[2:]:
        require(digest(merged / name) == declared[name]["sha256"], f"Manifest checksum mismatch: {name}")
    members = read_json(merged / "source_members.json")["members"]
    group_summary = read_json(merged / "benchmark_summary.json")
    measured = read_json(benchmark / "benchmark_group10_m2.json")
    versions = read_csv(merged / "version_results.csv")
    version_json = read_json(merged / "version_results.json")
    require(len(version_json) == len(versions) == marker["version_rows"] == manifest["version_rows"], "Version count mismatch")
    identity = lambda r: (r["arxiv_id"], int(r["version"]), r["status"])
    require(Counter(map(identity, versions)) == Counter(map(identity, version_json)), "Version CSV/JSON mismatch")
    require(len({(r["arxiv_id"], int(r["version"])) for r in versions}) == len(versions), "Duplicate publication/version")
    require(set(r["status"] for r in versions) <= set(STATUSES), "Unknown final outcome")
    require(len(members) == marker["members"] == manifest["members"], "Member count mismatch")
    owner = {}
    for member in members:
        start, end = member["cohort_range"]
        for cohort in range(start, end + 1):
            require(cohort not in owner, "Member cohort ranges overlap")
            owner[cohort] = member["name"]
    require(set(owner) == set(range(1, 201)), "Member ranges must cover cohorts 1–200 exactly")
    require(group_summary["cohorts"] == measured["cohorts"] == list(range(1, 201)), "Summary cohort scope mismatch")
    require(marker["cohorts"] == len(owner), "Marker cohort count mismatch")
    group = measured["group"]
    states = Counter(r["status"] for r in versions)
    require(dict(states) == group["statuses"] == group_summary["counts_summed"]["statuses"], "Outcome reconciliation failed")
    require(len({r["arxiv_id"] for r in versions}) == group["publications"] == group_summary["counts_summed"]["publications"], "Publication count mismatch")
    require(group["versions"] == len(versions), "Benchmark version count mismatch")
    for name in ("elements", "hierarchy", "bibtex"):
        require(marker["tables"][name] == manifest["tables"][name] == group["table_rows"][name] == group_summary["table_rows"][name], f"Table count mismatch: {name}")
        require(sum(m["tables"][name]["rows"] for m in members) == marker["tables"][name], f"Member table totals differ: {name}")
    cohorts = read_csv(benchmark / "per_cohort_benchmark.csv")
    per_member = read_csv(benchmark / "per_member_benchmark.csv")
    require(len(cohorts) == 200 and {int(r["cohort"]) for r in cohorts} == set(owner), "Benchmark cohort missing/duplicate")
    require(all(r["member"] == owner[int(r["cohort"])] for r in cohorts), "Cohort ownership mismatch")
    require({r["name"] for r in per_member} == {m["name"] for m in members}, "Benchmark member mismatch")
    for member in per_member:
        name = member["name"]
        rows = [r for r in cohorts if r["member"] == name]
        mv = [r for r in versions if r["_group_member"] == name]
        source = measured["members"][name]
        for key in member:
            if key != "name":
                same(member[key], source[key], name + ":" + key)
        for field, target in [("wall_seconds", "total_cohort_wall_seconds"), ("active_parsing_seconds", "active_parsing_wall_seconds_summed"), ("publications", "publications"), ("versions", "versions")]:
            same(sum(float(r[field]) for r in rows), member[target], name + ":" + field)
        same(max(int(r["peak_tree_rss_bytes"]) for r in rows), source["peak_observed_process_tree_rss_bytes"], name + ":peak RSS")
        require(len(rows) == int(member["cohorts"]) and len(mv) == int(member["versions"]), "Member scope/count mismatch")
        require(len({r["arxiv_id"] for r in mv}) == int(member["publications"]), "Member publication inventory mismatch")
        require(dict(Counter(r["status"] for r in mv)) == source["statuses"], "Member outcome counts mismatch")
        for state in STATUSES:
            require(sum(int(r[state]) for r in rows) == source["statuses"][state], "Cohort/member outcome mismatch")
        for field, table_name in [("elements_rows", "elements"), ("hierarchy_rows", "hierarchy"), ("bibtex_rows", "bibtex")]:
            require(sum(int(r[field]) for r in rows) == source["table_rows"][table_name], "Cohort/member table count mismatch")
        same(float(member["total_cohort_wall_seconds"]) / int(member["publications"]), member["mean_wall_seconds_per_publication"], name + ":mean time")
    for field, target in [("wall_seconds", "total_cohort_wall_seconds"), ("active_parsing_seconds", "active_parsing_wall_seconds_summed"), ("publications", "publications"), ("versions", "versions")]:
        same(sum(float(r[field]) for r in cohorts), group[target], "group:" + field)
    for field, name in [("elements_rows", "elements"), ("hierarchy_rows", "hierarchy"), ("bibtex_rows", "bibtex")]:
        same(sum(int(r[field]) for r in cohorts), marker["tables"][name], field)
    same(max(int(r["peak_tree_rss_bytes"]) for r in cohorts), group["peak_observed_process_tree_rss_bytes"], "group peak RSS")
    same(group["total_cohort_wall_seconds"] / group["publications"], group["mean_wall_seconds_per_publication"], "group mean time")
    same(states["strict_success"] / len(versions), group["strict_success_rate"], "strict rate")
    same((states["strict_success"] + states["partial_success"]) / len(versions), group["body_export_coverage_proxy_rate"], "body proxy")
    same(sum(int(r["final_output_storage_bytes"]) for r in per_member), group["final_member_outputs_storage_bytes_summed"], "member storage")
    same(sum(m["tables"][t]["size_bytes"] for m in members for t in marker["tables"]), group["final_member_outputs_storage_bytes_summed"], "source member storage")
    kind_rows, profiles = [], {}
    for name in marker["tables"]:
        path = merged / (name + ".parquet")
        if not path.exists():
            continue
        import pyarrow.parquet as pq
        import pyarrow.compute as pc
        require(path.stat().st_size == declared[path.name]["bytes"], f"Parquet size mismatch: {name}")
        require(digest(path) == declared[path.name]["sha256"], f"Parquet SHA mismatch: {name}")
        parquet = pq.ParquetFile(path)
        require(parquet.metadata.num_rows == marker["tables"][name], f"Parquet row count mismatch: {name}")
        profiles[name] = dict(rows=parquet.metadata.num_rows, row_groups=parquet.metadata.num_row_groups, full_sha256_verified=True)
        if name == "elements":
            counts = Counter()
            for batch in parquet.iter_batches(columns=["kind"], batch_size=65536):
                for item in pc.value_counts(batch.column(0)).to_pylist():
                    require(item["values"] is not None, "Null element kind")
                    counts[item["values"]] += item["counts"]
            require(sum(counts.values()) == marker["tables"]["elements"], "Kind count total mismatch")
            kind_rows = [dict(kind=k, count=v) for k, v in sorted(counts.items())]
    projected = [dict(arxiv_id=r["arxiv_id"], version=r["version"], member=r["_group_member"],
                      **{k: r.get(k, "") for k in ("status", "original_status", "partial", "quality", "opaque_fraction", "prose_words", "unverified_citations")}) for r in versions]
    merge = dict(verified=marker["verified"], dataset_ready=group_summary.get("dataset_ready"),
        created_utc=manifest["created_utc"], tables=marker["tables"], version_rows=marker["version_rows"],
        verification_scope=manifest["verification_scope"], warning=marker.get("warning"),
        cohort_ranges=[dict(name=m["name"], start=m["cohort_range"][0], end=m["cohort_range"][1]) for m in members],
        consolidated_parquet_bytes=sum(declared[t + ".parquet"]["bytes"] for t in marker["tables"]),
        parquet_profiles=profiles)
    blobs = {
        "merge.json": (json.dumps(merge, indent=2) + "\n").encode(),
        "benchmark.json": (json.dumps({k: measured[k] for k in ("group", "members", "methodology")}, indent=2) + "\n").encode(),
        "members.csv": csv_bytes(per_member, list(per_member[0])),
        "cohorts.csv": csv_bytes(cohorts, [k for k in cohorts[0] if k not in {"student_id", "campaign", "source_resource_file"}]),
        "versions.csv.gz": gzip.compress(csv_bytes(projected, list(projected[0])), mtime=0),
        "element_kinds.csv": csv_bytes(kind_rows, ["kind", "count"]),
    }
    receipt = dict(source_sha256=source_hashes,
        sources=dict(merged="https://drive.google.com/drive/folders/1vVUHn52LH-GTjs_nr-P5vyKgGnDXkEsZ", benchmark="https://drive.google.com/drive/folders/1Aon9BATTTOSKaKxECLxxwyzPiZXMp9Tq"),
        transformations="Path-free projection of version/cohort records; numerical fields retained; kinds counted by projected Arrow batches. No parser execution.",
        outputs_sha256={k: hashlib.sha256(v).hexdigest() for k, v in blobs.items()})
    blobs["receipt.json"] = (json.dumps(receipt, indent=2) + "\n").encode()
    return blobs


def validate_bundle(path):
    path = Path(path)
    receipt = read_json(path / "receipt.json")
    for name, expected in receipt["outputs_sha256"].items():
        require(Path(name).name == name, "Invalid receipt path")
        require(digest(path / name) == expected, f"Report input changed: {name}; re-prepare the bundle")
    return receipt


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--merged-dir", default=os.environ.get("M2_MERGED_DIR"))
    p.add_argument("--benchmark-dir", default=os.environ.get("M2_BENCHMARK_DIR"))
    p.add_argument("--output", default=str(ROOT / "report_book/data/m2_final"))
    args = p.parse_args()
    if not args.merged_dir or not args.benchmark_dir:
        p.error("Supply --merged-dir and --benchmark-dir, or M2_MERGED_DIR and M2_BENCHMARK_DIR")
    blobs = prepare(args.merged_dir, args.benchmark_dir)
    output = Path(args.output)
    if output.exists():
        backup = ROOT / ".report-build/final-input-backups" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        shutil.copytree(output, backup)
    output.mkdir(parents=True, exist_ok=True)
    for name, data in blobs.items():
        (output / name).write_bytes(data)
    validate_bundle(output)
    print("Verified final M2 report bundle:", output, "; files:", len(blobs))


if __name__ == "__main__":
    main()
