"""Build the auditable M3-V2-01 handoff for member 24120260."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys

import pyarrow as pa
import pyarrow.parquet as pq

if __package__:
    from .verify_m3_snapshot import schema_fields, sha256_file, verify_snapshot
else:
    from verify_m3_snapshot import schema_fields, sha256_file, verify_snapshot


DATASET_REPO = "anhtuan200806/Group_10_24120260"
DATASET_COMMIT = "531ef7d712efcd192c53b70255f168b2ba4d577c"
CODE_COMMIT = "7e90acbd9e0cc86b037c187c4784fc8f448ad199"
TABLES = ("papers", "references", "elements", "hierarchy", "bibtex")
SCOPE = tuple(f"2501.{number:05d}" for number in range(2642, 7642))
SCOPE_SET = frozenset(SCOPE)
REF_ID = re.compile(r"(?:\d{4}\.\d{4,5}|[a-z][a-z.-]*/\d{7})\Z")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
MISSING_PAPERS = {"2501.04189", "2501.04238", "2501.04303", "2501.05596",
                  "2501.06045", "2501.06756", "2501.07057", "2501.07553"}
S2_IDENTITY_MISMATCH = {"2501.05589", "2501.05601", "2501.05603", "2501.06206"}
MANUAL_IDS = ("2501.02649", "2501.02652", "2501.02726", "2501.03123", "2501.03531")
KEYS = {
    "papers": ("arxiv_id",),
    "references": ("arxiv_id", "ref_arxiv_id"),
    "elements": ("element_id",),
    "hierarchy": ("arxiv_id", "version", "element_id", "parent_id"),
    "bibtex": ("arxiv_id", "citation_key"),
}


def add_example(examples: list[dict[str, object]], value: dict[str, object]) -> None:
    """Keep a bounded set of examples in the public quality summary."""
    if len(examples) < 20:
        examples.append(value)


def valid_iso_date(value: str) -> bool:
    """Accept ISO calendar dates and ISO timestamps used by arXiv metadata."""
    try:
        if "T" in value:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:
            date.fromisoformat(value)
    except ValueError:
        return False
    return True


def write_csv(path: Path, rows: list[dict[str, object]], fields: list[str]) -> None:
    """Write a stable, flat CSV with a fixed column order."""
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def make_manifest(snapshot: Path, receipt: dict[str, object]) -> dict[str, object]:
    """Pin every input shard to the released bytes and Arrow schema."""
    shards = []
    totals = Counter()
    for table in TABLES:
        paths = sorted((snapshot / "data" / table).glob("part-*.parquet"))
        if len(paths) != 10:
            raise ValueError(f"Expected 10 shards for {table}, found {len(paths)}")
        table_schema = None
        for path in paths:
            relative = path.relative_to(snapshot).as_posix()
            expected = receipt.get(relative)
            if not isinstance(expected, dict):
                raise ValueError(f"Release receipt has no {relative}")
            digest = sha256_file(path)
            if digest != expected["sha256"] or path.stat().st_size != expected["bytes"]:
                raise ValueError(f"Release receipt mismatch for {relative}")
            parquet = pq.ParquetFile(path)
            schema = schema_fields(path)
            if table_schema is not None and schema != table_schema:
                raise ValueError(f"Schema differs inside {table}")
            table_schema = schema
            rows = parquet.metadata.num_rows
            totals[table] += rows
            shards.append({"table": table, "path": relative, "bytes": path.stat().st_size,
                           "sha256": digest, "rows": rows, "schema": schema})
    return {
        "schema_version": 1,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "member_id": "24120260",
        "scope": {"first_arxiv_id": SCOPE[0], "last_arxiv_id": SCOPE[-1],
                  "assigned_id_count": len(SCOPE)},
        "dataset": {"repo": DATASET_REPO, "revision": DATASET_COMMIT,
                    "url": f"https://huggingface.co/datasets/{DATASET_REPO}/tree/{DATASET_COMMIT}"},
        "code": {"m3_v1_commit": CODE_COMMIT,
                 "audit_script_sha256": sha256_file(Path(__file__)),
                 "verify_script_sha256": sha256_file(Path(__file__).with_name("verify_m3_snapshot.py"))},
        "tool_versions": {"python": sys.version.split()[0], "pyarrow": pa.__version__},
        "snapshot_relative_layout": "data/<table>/part-*.parquet",
        "totals": dict(totals),
        "shards": shards,
    }


def run_audit(snapshot: Path, output: Path, evidence: Path, receipt_path: Path,
              review_source: Path) -> dict[str, object]:
    """Inspect all five tables, join per-paper evidence, and write the handoff."""
    output.mkdir(parents=True, exist_ok=True)
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    manifest = make_manifest(snapshot, receipt)
    verification = verify_snapshot(snapshot, manifest)
    if not verification["passed"]:
        raise ValueError("Snapshot failed its own manifest verification")

    validation_path = evidence / "m1_validation_24120260.json"
    normalization_path = evidence / "normalization_report.json"
    validation = json.loads(validation_path.read_text(encoding="utf-8"))
    normalization = json.loads(normalization_path.read_text(encoding="utf-8"))
    if set(validation["papers"]) != SCOPE_SET or validation["mssv"] != "24120260":
        raise ValueError("M1 validation does not cover the assigned range")
    if set(normalization["excluded_ids"]) != MISSING_PAPERS:
        raise ValueError("M1 excluded IDs differ from expected")
    outcomes_path = evidence / "version_outcomes.json"
    outcomes = json.loads(outcomes_path.read_text(encoding="utf-8"))
    review = json.loads(review_source.read_text(encoding="utf-8"))

    present = {table: set() for table in TABLES}
    counts = {table: Counter() for table in TABLES}
    quality = {table: defaultdict(Counter) for table in TABLES}
    failures = Counter()
    examples: dict[str, list[dict[str, object]]] = defaultdict(list)
    seen = {table: set() for table in TABLES if table != "hierarchy"}
    element_owner: dict[str, str] = {}
    hierarchy_edges: set[tuple[object, ...]] = set()
    hierarchy_versions: dict[str, set[int]] = defaultdict(set)
    bib_keys: dict[str, set[str]] = defaultdict(set)
    reference_ids: dict[str, set[str]] = defaultdict(set)

    for table in TABLES:
        for shard in (item for item in manifest["shards"] if item["table"] == table):
            path = snapshot / shard["path"]
            for batch in pq.ParquetFile(path).iter_batches(batch_size=20_000):
                columns = batch.to_pydict()
                for offset in range(batch.num_rows):
                    row = {name: values[offset] for name, values in columns.items()}
                    owner = row["arxiv_id"]
                    locator = {"table": table, "shard": shard["path"],
                               "row_in_batch": offset}
                    if owner not in SCOPE_SET:
                        failures["owner_out_of_scope"] += 1
                        add_example(examples["owner_out_of_scope"], {**locator, "arxiv_id": owner})
                    else:
                        present[table].add(owner)
                        counts[table][owner] += 1
                    key = tuple(row[name] for name in KEYS[table])
                    if any(value is None or (isinstance(value, str) and not value.strip())
                           for value in key):
                        failures[f"{table}_key_empty"] += 1
                        add_example(examples[f"{table}_key_empty"], {**locator, "key": str(key)})
                    key_store = hierarchy_edges if table == "hierarchy" else seen[table]
                    if key in key_store:
                        failures[f"{table}_duplicate_key"] += 1
                        add_example(examples[f"{table}_duplicate_key"], {**locator, "key": str(key)})
                    else:
                        key_store.add(key)
                    for name, value in row.items():
                        metric = quality[table][name]
                        metric["rows"] += 1
                        if value is None:
                            metric["null"] += 1
                        elif isinstance(value, str):
                            if not value.strip():
                                metric["blank"] += 1
                            if CONTROL.search(value):
                                metric["control_character"] += 1
                        elif isinstance(value, list):
                            if not value:
                                metric["empty_list"] += 1
                            metric["blank_list_item"] += sum(
                                not isinstance(item, str) or not item.strip()
                                for item in value
                            )
                    if table == "papers":
                        for date in [row["submission_date"], *(row["revised_dates"] or [])]:
                            if date is not None and not valid_iso_date(date):
                                failures["papers_invalid_date"] += 1
                    elif table == "references":
                        target = row["ref_arxiv_id"]
                        if not isinstance(target, str) or not REF_ID.fullmatch(target):
                            failures["references_invalid_ref_arxiv_id"] += 1
                            add_example(examples["references_invalid_ref_arxiv_id"],
                                        {**locator, "ref_arxiv_id": target})
                        elif owner in SCOPE_SET:
                            reference_ids[owner].add(target)
                        date = row["ref_submission_date"]
                        if date is not None and not valid_iso_date(date):
                            failures["references_invalid_date"] += 1
                    elif table == "bibtex":
                        citation = row["citation_key"]
                        if not isinstance(citation, str) or citation != citation.strip() or CONTROL.search(citation):
                            failures["bibtex_invalid_citation_key"] += 1
                            add_example(examples["bibtex_invalid_citation_key"],
                                        {**locator, "citation_key": citation})
                        elif owner in SCOPE_SET:
                            bib_keys[owner].add(citation)
                    elif table == "elements":
                        element = row["element_id"]
                        if isinstance(element, str):
                            element_owner[element] = owner
                            prefix = owner.replace(".", "-") + "#" if isinstance(owner, str) else ""
                            if not element.startswith(prefix):
                                failures["elements_id_prefix"] += 1
                    elif table == "hierarchy":
                        version = row["version"]
                        if not isinstance(version, int) or version < 1:
                            failures["hierarchy_invalid_version"] += 1
                        elif owner in SCOPE_SET:
                            hierarchy_versions[owner].add(version)
                        for name in ("element_id", "parent_id"):
                            node = row[name]
                            if node not in element_owner:
                                failures[f"hierarchy_{name}_missing_element"] += 1
                                add_example(examples[f"hierarchy_{name}_missing_element"],
                                            {**locator, "arxiv_id": owner, name: node})
                            elif element_owner[node] != owner:
                                failures[f"hierarchy_{name}_wrong_owner"] += 1
                                add_example(examples[f"hierarchy_{name}_wrong_owner"],
                                            {**locator, "arxiv_id": owner, name: node})

    paper_ids = present["papers"]
    for table in ("references", "elements", "hierarchy", "bibtex"):
        orphan = present[table] - paper_ids
        failures[f"{table}_owners_missing_papers"] = len(orphan)
        for arxiv_id in sorted(orphan)[:20]:
            add_example(examples[f"{table}_owners_missing_papers"], {"arxiv_id": arxiv_id})

    outcome_counts: dict[str, Counter] = defaultdict(Counter)
    outcome_versions: dict[str, set[int]] = defaultdict(set)
    for item in outcomes:
        owner, version, status = item["arxiv_id"], item["version"], item["status"]
        if owner not in SCOPE_SET or (owner, version) in outcome_versions[owner]:
            raise ValueError("M2 version outcomes contain an out-of-scope or duplicate version")
        outcome_versions[owner].add((owner, version))
        outcome_counts[owner][status] += 1
    if set(outcome_counts) != SCOPE_SET:
        raise ValueError("M2 version outcomes do not cover every assigned paper")

    articles = []
    for arxiv_id in SCOPE:
        has_bib = counts["bibtex"][arxiv_id] > 0
        has_ref = counts["references"][arxiv_id] > 0
        group = ("both" if has_bib and has_ref else "bibtex_only" if has_bib else
                 "references_only" if has_ref else "neither")
        m1 = validation["papers"][arxiv_id]
        cohort = 151 + (int(arxiv_id.split(".")[1]) - 2642) // 100
        s2_cohort = validation["cohorts"][str(cohort)]["s2_status"]
        m1_status = ("cohort_s2_incomplete" if s2_cohort != "complete" else
                     "references_complete_per_paper" if m1["references_status"] == "complete" else
                     "references_not_found" if m1["references_status"] == "not_found" else
                     "references_evidence_missing")
        reasons = []
        if arxiv_id not in paper_ids:
            reasons.append("paper_missing_source_incomplete")
        if not has_bib:
            reasons.append("no_bibtex_rows_in_release")
        if not has_ref:
            reasons.append("no_arxiv_keyed_reference_rows_in_release")
        if s2_cohort != "complete":
            reasons.append("s2_cohort_evidence_incomplete")
        if arxiv_id in S2_IDENTITY_MISMATCH:
            reasons.append("s2_arxiv_identity_mismatch")
        if m1["references_status"] != "complete":
            reasons.append("m1_references_" + m1["references_status"])
        articles.append({
            "arxiv_id": arxiv_id, "has_paper": arxiv_id in paper_ids,
            "bibtex_count": counts["bibtex"][arxiv_id],
            "reference_count": counts["references"][arxiv_id],
            "element_count": counts["elements"][arxiv_id],
            "hierarchy_edge_count": counts["hierarchy"][arxiv_id],
            "hierarchy_version_count": len(hierarchy_versions[arxiv_id]),
            "coverage_group": group,
            "structurally_eligible": arxiv_id in paper_ids and group == "both",
            "m1_evidence_status": m1_status,
            "m1_metadata_status": m1["metadata_status"],
            "m1_references_status": m1["references_status"],
            "m1_s2_cohort_status": s2_cohort,
            "m1_validation_ready_for_m3": arxiv_id in validation["ready_for_m3"],
            "m2_success_versions": outcome_counts[arxiv_id]["success"],
            "m2_parse_error_versions": outcome_counts[arxiv_id]["parse_error"],
            "m2_empty_no_tex_versions": outcome_counts[arxiv_id]["empty_no_tex"],
            "m2_source_unavailable_versions": outcome_counts[arxiv_id]["source_unavailable"],
            "reason_codes": ";".join(reasons),
        })
    fields = list(articles[0])
    write_csv(output / "input_articles.csv", articles, fields)
    eligible = [row for row in articles if row["structurally_eligible"]]
    missing = [row for row in articles if not row["structurally_eligible"]]
    write_csv(output / "eligible_articles.csv", eligible, fields)
    write_csv(output / "missing_inputs.csv", missing, fields)

    manual = {}
    for arxiv_id in MANUAL_IDS:
        expected_keys = {item["citation_key"] for item in review[arxiv_id]["entries"]}
        manual[arxiv_id] = {
            "review_entries": len(review[arxiv_id]["entries"]),
            "unique_review_keys": len(expected_keys),
            "keys_present_in_snapshot": len(expected_keys & bib_keys[arxiv_id]),
            "snapshot_bibtex_rows": counts["bibtex"][arxiv_id],
            "snapshot_reference_rows": counts["references"][arxiv_id],
            "missing_review_keys": sorted(expected_keys - bib_keys[arxiv_id]),
            "m1_evidence_status": next(row["m1_evidence_status"] for row in articles
                                       if row["arxiv_id"] == arxiv_id),
        }
    groups = Counter(row["coverage_group"] for row in articles)
    if sum(groups.values()) != 5000 or len(eligible) + len(missing) != 5000:
        raise ValueError("Article groups do not partition the assignment")
    quality_report = {
        "schema_version": 1,
        "manifest_sha256": None,
        "snapshot_verification": verification,
        "table_rows": manifest["totals"],
        "table_owner_counts": {table: len(present[table]) for table in TABLES},
        "article_groups": dict(groups),
        "structurally_eligible_count": len(eligible),
        "m1_ready_for_m3_count": len(validation["ready_for_m3"]),
        "m1_references_status_counts": dict(Counter(
            validation["papers"][arxiv_id]["references_status"] for arxiv_id in SCOPE)),
        "m1_s2_cohort_status_counts": dict(Counter(
            row["m1_s2_cohort_status"] for row in articles)),
        "m2_version_status_counts": dict(Counter(item["status"] for item in outcomes)),
        "field_quality": {table: {field: dict(metrics) for field, metrics in fields.items()}
                          for table, fields in quality.items()},
        "integrity_failures": dict(failures),
        "integrity_examples": dict(examples),
        "known_exceptions": {
            "missing_papers": sorted(MISSING_PAPERS),
            "s2_identity_mismatch": sorted(S2_IDENTITY_MISMATCH),
            "s2_incomplete_cohorts": [180, 186],
            "arrow_nullable_declaration_mismatch": [
                "papers.arxiv_id", "references.arxiv_id", "references.ref_arxiv_id"],
            "m1_metadata_partial_count": sum(row["m1_metadata_status"] == "partial"
                                             for row in articles),
        },
        "manual_review_fixture_check": manual,
        "evidence": {
            "m1_normalization": {"url": "https://drive.google.com/file/d/1W-BqDtsyBGEhi4YqLhy6amI1_gHpp1wf/view",
                                 "sha256": sha256_file(normalization_path)},
            "m1_validation": {"url": "https://drive.google.com/file/d/1TOUqpduHIJiJ2oHvELnbFpBwtAkZOOUJ/view",
                              "sha256": sha256_file(validation_path),
                              "selection_fingerprint": validation["selection_fingerprint"]},
            "m1_readme": "https://drive.google.com/file/d/1gqM1y98M2X0s83kWu6m2MChhv0haocIs/view",
            "m2_coverage": "https://drive.google.com/file/d/1jYBhEMDpxTwy40UM_EOQCdc_lJCvl3HS/view",
            "m2_version_outcomes_sha256": sha256_file(outcomes_path),
        },
        "interpretation": [
            "Structural eligibility means both BibTeX and arXiv-keyed references are present in the released tables; it does not certify M1 completeness or matching correctness.",
            "An absent references row is not proof that the source publication has no references.",
            "M1 validation reports ready_for_m3=0; no article is labeled fully validated for final M3 publication.",
            "Arrow nullability declarations and observed null values are reported separately.",
        ],
    }
    manifest_path = output / "input_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
    quality_report["manifest_sha256"] = sha256_file(manifest_path)
    (output / "input_quality.json").write_text(
        json.dumps(quality_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    shutil.copy2(Path(__file__).with_name("verify_m3_snapshot.py"), output / "verify_snapshot.py")
    return quality_report


def main() -> None:
    """Build a handoff from an immutable HF revision and local evidence files."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--release-receipt", required=True, type=Path)
    parser.add_argument("--review-source", required=True, type=Path)
    args = parser.parse_args()
    result = run_audit(args.snapshot, args.output, args.evidence,
                       args.release_receipt, args.review_source)
    print(json.dumps({"rows": result["table_rows"],
                      "article_groups": result["article_groups"],
                      "integrity_failures": result["integrity_failures"]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
