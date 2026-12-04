"""Build the M2 statistics files the Jupyter Book reads, from finalized M2 reports.

Input: one or more finalized report directories written by ``m2_final_export.py
finalize`` (one per member) or ``group_finalize`` (``GROUP_FINAL``). Each holds
``benchmark_summary.json``, ``version_results.csv``, ``paper_results.csv`` and the
three Parquet tables.

Output (in ``--output``):

- ``m2_summary.json``: status counts, the two success rates with numerator and
  denominator, version coverage per publication, element and BibTeX counts before
  and after deduplication, element kinds and tree depth, error families, BBL usage.
- ``m2_benchmark.json``: wall time, time per publication, sampled RAM, output size,
  and where they were measured. ``valid_for_report`` is true only for a Colab CPU run
  that covers all 200 cohorts.
- ``m2_versions.csv`` and ``m2_error_families.csv``: rows for interactive charts.

Nothing is estimated: a value the reports do not contain is written as null.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import json
from pathlib import Path

GROUP_COHORTS = list(range(1, 201))
EMPTY_STATUSES = {"empty_no_tex", "source_unavailable"}


def ratio(numerator, denominator):
    """A rate with its parts; a zero denominator gives null, never 0."""
    return dict(numerator=numerator, denominator=denominator,
                value=(numerator / denominator) if denominator else None)


def read_csv(path):
    with Path(path).open(newline="", encoding="utf8") as stream:
        return list(csv.DictReader(stream))


def tree_depths(hierarchy_path):
    """Depth of every (arxiv_id, version) tree; the document root has depth 0.

    Rows of one publication are contiguous in the exported table, so one
    publication is held in memory at a time. A publication seen again after it
    was closed means the order assumption broke, and the function stops.
    """
    import pyarrow.parquet as pq
    depths, closed, current, edges = [], set(), None, {}

    def close():
        for parents in edges.values():
            memo = {}
            for node in parents:
                chain, cursor = [], node
                while cursor in parents and cursor not in memo:
                    chain.append(cursor)
                    if len(chain) > len(parents):
                        raise ValueError("Cycle in hierarchy")
                    cursor = parents[cursor]
                base = memo.get(cursor, 0)
                for offset, item in enumerate(reversed(chain), 1):
                    memo[item] = base + offset
            depths.append(max(memo.values(), default=0))

    table = pq.ParquetFile(hierarchy_path)
    for batch in table.iter_batches(columns=["arxiv_id", "version", "element_id", "parent_id"]):
        for aid, version, node, parent in zip(*(batch.column(i).to_pylist() for i in range(4))):
            if aid != current:
                if current is not None:
                    close()
                    closed.add(current)
                if aid in closed:
                    raise ValueError("hierarchy rows of one publication are not contiguous")
                current, edges = aid, {}
            edges.setdefault(version, {})[node] = parent
    if current is not None:
        close()
    return depths


def element_kinds(elements_path):
    import pyarrow.parquet as pq
    counts = Counter()
    for batch in pq.ParquetFile(elements_path).iter_batches(columns=["kind"]):
        counts.update(str(k) for k in batch.column(0).to_pylist())
    return counts


def load(report):
    report = Path(report)
    summary = json.loads((report / "benchmark_summary.json").read_text(encoding="utf8"))
    return report, summary, read_csv(report / "version_results.csv"), read_csv(report / "paper_results.csv")


def build(reports):
    loaded = [load(r) for r in reports]
    parsers = {(s.get("parser_sha"), s.get("parser_fingerprint")) for _, s, _, _ in loaded}
    if len(parsers) != 1:
        raise ValueError("Reports come from different parser runtimes; they cannot be combined")
    cohorts = sorted(c for _, s, _, _ in loaded for c in s["completed_cohorts"])
    if len(cohorts) != len(set(cohorts)):
        raise ValueError("A cohort appears in more than one report")
    versions = [row for _, _, rows, _ in loaded for row in rows]
    papers = [row for _, _, _, rows in loaded for row in rows]
    statuses = Counter(row["status"] for row in versions)
    total = len(versions)
    eligible = sum(1 for row in versions if row["status"] not in EMPTY_STATUSES)
    success = statuses.get("success", 0)
    accepted = sum(s["gate_accepted_body_versions"] for _, s, _, _ in loaded)
    families = Counter(row["error_family"] for row in versions
                       if row["status"] not in {"success", *EMPTY_STATUSES})

    def total_of(key):
        values = [s.get(key) for _, s, _, _ in loaded]
        return None if any(v is None for v in values) else sum(values)

    elements_before, elements_after = total_of("elements_before_dedup"), total_of("elements_after_dedup")
    bib_before, bib_after = total_of("bibliography_before_dedup"), total_of("bibliography_after_dedup")
    kinds, depths = Counter(), []
    for report, _, _, _ in loaded:
        kinds += element_kinds(report / "elements.parquet")
        depths += tree_depths(report / "hierarchy.parquet")
    bbl = Counter()
    for _, s, _, _ in loaded:
        for item in s.get("external_bbl_diagnostics", []):
            bbl["archives"] += 1
            bbl["consumed_archives"] += bool(item.get("consumed"))
    summary = dict(
        source=[dict(report=str(r), cohorts=s["completed_cohorts"], release_label=s.get("release_label"),
                     processing_status=s.get("processing_status"), workflow=s.get("workflow"))
                for r, s, _, _ in loaded],
        parser_sha=next(iter(parsers))[0], parser_fingerprint=next(iter(parsers))[1],
        cohorts=dict(count=len(cohorts), complete_group=cohorts == GROUP_COHORTS),
        publications=len(papers), versions=total, statuses=dict(sorted(statuses.items())),
        rates=dict(
            # Raw body success: the tree was built. Accepted: also passed the bibliography gate.
            body_success_over_all_versions=ratio(success, total),
            body_success_over_versions_with_tex=ratio(success, eligible),
            gate_accepted_over_all_versions=ratio(accepted, total),
            bibliography_rows_kept=ratio(statuses.get("success", 0) + statuses.get("bibliography_only", 0)
                                         + statuses.get("bbl_fallback", 0), eligible)),
        version_coverage=dict(
            publications_all_versions_success=ratio(
                sum(1 for p in papers if p["all_versions_raw_body_success"] == "True"), len(papers)),
            versions_per_publication=dict(sorted(Counter(int(p["versions"]) for p in papers).items()))),
        deduplication=dict(
            elements=dict(before=elements_before, after=elements_after,
                          removed=ratio(elements_before - elements_after, elements_before)
                          if elements_before is not None and elements_after is not None else None),
            bibtex=dict(before=bib_before, after=bib_after,
                        removed=ratio(bib_before - bib_after, bib_before)
                        if bib_before is not None and bib_after is not None else None)),
        hierarchy=dict(element_kinds=dict(sorted(kinds.items())), trees=len(depths),
                       max_depth=max(depths, default=None),
                       mean_depth=(sum(depths) / len(depths)) if depths else None),
        error_families=dict(families.most_common()),
        # ADR-006 quality indicators: reported, not quarantined.
        quality=dict(versions_with_unresolved_citations=total_of("versions_with_unresolved_citations"),
                     unresolved_citation_keys=total_of("unresolved_citation_keys"),
                     resolved_field_conflicts=total_of("resolved_field_conflicts")),
        external_bbl=dict(bbl),
    )
    metrics = [m for _, s, _, _ in loaded for m in s["cohort_metrics"]]
    environments = sorted({m.get("environment", {}).get("measurement_environment") or "unrecorded"
                           for m in metrics})
    wall = sum(m["wall_seconds"] for m in metrics)
    benchmark = dict(
        valid_for_report=environments == ["colab-cpu"] and cohorts == GROUP_COHORTS,
        measurement_environments=environments,
        scope=sorted({m.get("measurement_scope") for m in metrics}),
        cohort_wall_seconds_sum=wall,
        seconds_per_publication=ratio(wall, len(papers)),
        max_sampled_cohort_rss_bytes=max((m["peak_rss_bytes"] for m in metrics), default=None),
        ram_scope=sorted({m.get("ram_scope") for m in metrics}),
        table_output_bytes=total_of("table_output_bytes"),
        cohorts_measured=len(metrics),
        resumed_cohorts=sum(1 for m in metrics if m.get("native_cached_papers")),
    )
    rows = [dict(cohort=row["cohort"], arxiv_id=row["arxiv_id"], version=row["version"], status=row["status"],
                 gate_accepted=row["gate_accepted"], error_family=row["error_family"]) for row in versions]
    return summary, benchmark, rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("reports", nargs="+", help="finalized report directories")
    parser.add_argument("--output", required=True, help="directory for the Book data files (created)")
    args = parser.parse_args(argv)
    summary, benchmark, rows = build(args.reports)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    (out / "m2_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf8")
    (out / "m2_benchmark.json").write_text(json.dumps(benchmark, indent=2, ensure_ascii=False) + "\n", encoding="utf8")
    with (out / "m2_versions.csv").open("w", newline="", encoding="utf8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else ["arxiv_id"])
        writer.writeheader()
        writer.writerows(rows)
    with (out / "m2_error_families.csv").open("w", newline="", encoding="utf8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["error_family", "versions"])
        writer.writerows(summary["error_families"].items())
    print(json.dumps(dict(output=str(out), versions=summary["versions"],
                          valid_for_report=benchmark["valid_for_report"]), ensure_ascii=False))


if __name__ == "__main__":
    main()
