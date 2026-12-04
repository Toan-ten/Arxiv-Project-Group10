"""Audit the five M3 input tables across the four assigned group ranges."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import urllib.request

import pyarrow as pa
import pyarrow.parquet as pq

if __package__:
    from .audit_m3_snapshot import CONTROL, KEYS, REF_ID, TABLES, valid_iso_date
    from .verify_m3_snapshot import schema_fields, sha256_file, verify_snapshot
else:
    from audit_m3_snapshot import CONTROL, KEYS, REF_ID, TABLES, valid_iso_date
    from verify_m3_snapshot import schema_fields, sha256_file, verify_snapshot


def assigned_ids(first: str, last: str) -> list[str]:
    """Expand a member's inclusive arXiv range, enforcing one month."""
    prefix, start = first.split(".")
    last_prefix, stop = last.split(".")
    if prefix != last_prefix or int(stop) - int(start) != 4999:
        raise ValueError("Expected one assigned 5,000-ID range")
    return [f"{prefix}.{number:05d}" for number in range(int(start), int(stop) + 1)]


def remote_lfs(repo: str, revision: str) -> dict[str, dict[str, object]]:
    """Read immutable Hugging Face tree metadata for LFS digest comparison."""
    url = (f"https://huggingface.co/api/datasets/{repo}/tree/{revision}"
           "?recursive=true&expand=true&limit=100")
    with urllib.request.urlopen(url, timeout=30) as response:
        tree = json.load(response)
    return {item["path"]: item for item in tree if item.get("type") == "file"}


def stage_member(member: dict[str, object], snapshot: Path,
                 remote: dict[str, dict[str, object]]) -> tuple[list[dict[str, object]], list[str]]:
    """Hardlink input files into a common, read-only-capable layout."""
    source = Path(member["local_dir"])
    member_root = snapshot / "members" / member["member_id"]
    files = []
    missing_tables = []
    for table in TABLES:
        paths = sorted(source.glob(member["file_pattern"].format(table=table)))
        if not paths:
            missing_tables.append(table)
            continue
        table_schema = None
        for path in paths:
            relative = path.relative_to(source)
            target = member_root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                os.link(path, target)
            digest = sha256_file(target)
            size = target.stat().st_size
            if member["source_kind"] == "huggingface":
                source_item = remote.get(relative.as_posix())
                lfs = source_item.get("lfs") if source_item else None
                if not lfs or lfs["oid"] != digest or lfs["size"] != size:
                    raise ValueError(f"HF LFS mismatch for {member['member_id']}/{relative}")
            schema = schema_fields(target)
            if table_schema is not None and table_schema != schema:
                raise ValueError(f"Shard schemas differ for {member['member_id']}/{table}")
            table_schema = schema
            files.append({"member_id": member["member_id"], "table": table,
                          "path": target.relative_to(snapshot).as_posix(),
                          "source_path": relative.as_posix(), "bytes": size,
                          "sha256": digest, "rows": pq.ParquetFile(target).metadata.num_rows,
                          "schema": schema})
    return files, missing_tables


def scan_member(member: dict[str, object], snapshot: Path,
                files: list[dict[str, object]]) -> tuple[list[dict[str, object]], dict[str, object]]:
    """Scan all available rows for key, scope, reference, and hierarchy errors."""
    ids = assigned_ids(member["first_arxiv_id"], member["last_arxiv_id"])
    allowed = frozenset(ids)
    counts = {table: Counter() for table in TABLES}
    seen = {table: set() for table in TABLES}
    owners = {table: set() for table in TABLES}
    element_owner: dict[str, str] = {}
    field_quality: dict[str, dict[str, Counter]] = {
        table: defaultdict(Counter) for table in TABLES
    }
    errors = Counter()
    examples: dict[str, list[dict[str, object]]] = defaultdict(list)

    def report(name: str, table: str, shard: str, key: object) -> None:
        errors[name] += 1
        if len(examples[name]) < 10:
            examples[name].append({"table": table, "shard": shard, "key": str(key)})

    for table in TABLES:
        for file in (item for item in files if item["table"] == table):
            path = snapshot / file["path"]
            for batch in pq.ParquetFile(path).iter_batches(batch_size=20_000):
                columns = batch.to_pydict()
                for row_values in zip(*columns.values()):
                    row = dict(zip(columns, row_values))
                    owner = row["arxiv_id"]
                    if owner not in allowed:
                        report("owner_out_of_scope", table, file["path"], owner)
                    else:
                        owners[table].add(owner)
                        counts[table][owner] += 1
                    key = tuple(row[name] for name in KEYS[table])
                    if any(value is None or (isinstance(value, str) and not value.strip())
                           for value in key):
                        report(f"{table}_empty_key", table, file["path"], key)
                    if key in seen[table]:
                        report(f"{table}_duplicate_key", table, file["path"], key)
                    else:
                        seen[table].add(key)
                    for name, value in row.items():
                        metrics = field_quality[table][name]
                        metrics["rows"] += 1
                        if value is None:
                            metrics["null"] += 1
                        elif isinstance(value, str):
                            if not value.strip():
                                metrics["blank"] += 1
                            if CONTROL.search(value):
                                metrics["control_character"] += 1
                        elif isinstance(value, list):
                            if not value:
                                metrics["empty_list"] += 1
                            metrics["blank_list_item"] += sum(
                                not isinstance(item, str) or not item.strip() for item in value
                            )
                    if table == "papers":
                        for value in [row["submission_date"], *(row["revised_dates"] or [])]:
                            if value is not None and not valid_iso_date(value):
                                report("papers_invalid_date", table, file["path"], owner)
                    elif table == "references":
                        target = row["ref_arxiv_id"]
                        if not isinstance(target, str) or not REF_ID.fullmatch(target):
                            report("references_invalid_ref_arxiv_id", table,
                                   file["path"], (owner, target))
                        value = row["ref_submission_date"]
                        if value is not None and not valid_iso_date(value):
                            report("references_invalid_date", table, file["path"], owner)
                    elif table == "bibtex":
                        citation = row["citation_key"]
                        if (not isinstance(citation, str) or citation != citation.strip()
                                or CONTROL.search(citation)):
                            report("bibtex_invalid_citation_key", table,
                                   file["path"], (owner, citation))
                    elif table == "elements":
                        element = row["element_id"]
                        if isinstance(element, str):
                            element_owner[element] = owner
                            if not element.startswith(owner.replace(".", "-") + "#"):
                                report("elements_id_prefix", table, file["path"], element)
                    elif table == "hierarchy":
                        version = row["version"]
                        if not isinstance(version, int) or version < 1:
                            report("hierarchy_invalid_version", table, file["path"], key)
                        for name in ("element_id", "parent_id"):
                            node_owner = element_owner.get(row[name])
                            if node_owner is None:
                                report(f"hierarchy_{name}_missing", table,
                                       file["path"], (owner, row[name]))
                            elif node_owner != owner:
                                report(f"hierarchy_{name}_wrong_owner", table,
                                       file["path"], (owner, row[name]))

    if owners["papers"]:
        for table in TABLES[1:]:
            orphan = owners[table] - owners["papers"]
            if orphan:
                errors[f"{table}_owner_missing_paper"] = len(orphan)
                examples[f"{table}_owner_missing_paper"] = [
                    {"arxiv_id": value} for value in sorted(orphan)[:10]
                ]
    available = {item["table"] for item in files}
    m1 = None
    if member.get("m1_validation"):
        m1 = json.loads(Path(member["m1_validation"]).read_text(encoding="utf-8"))
        if set(m1["papers"]) != allowed:
            raise ValueError(f"M1 evidence range differs for {member['member_id']}")
    articles = []
    for arxiv_id in ids:
        has_paper = counts["papers"][arxiv_id] > 0
        bib = counts["bibtex"][arxiv_id] if "bibtex" in available else None
        refs = counts["references"][arxiv_id] if "references" in available else None
        group = ("unknown_missing_m2" if bib is None else
                 "both" if bib and refs else "bibtex_only" if bib else
                 "references_only" if refs else "neither")
        articles.append({
            "member_id": member["member_id"], "arxiv_id": arxiv_id,
            "has_paper": has_paper if "papers" in available else None,
            "reference_count": refs, "bibtex_count": bib,
            "element_count": counts["elements"][arxiv_id] if "elements" in available else None,
            "hierarchy_edge_count": counts["hierarchy"][arxiv_id] if "hierarchy" in available else None,
            "coverage_group": group,
            "structurally_eligible": has_paper and bool(bib) and bool(refs)
            if len(available) == 5 else None,
            "m1_references_status": m1["papers"][arxiv_id]["references_status"] if m1 else "unknown",
            "m1_metadata_status": m1["papers"][arxiv_id]["metadata_status"] if m1 else "unknown",
            "m1_ready_for_m3": arxiv_id in m1["ready_for_m3"] if m1 else None,
            "source_status": "complete_five_tables" if len(available) == 5 else
            "waiting_for_m2_tables",
        })
    summary = {
        "member_id": member["member_id"], "source_kind": member["source_kind"],
        "available_tables": sorted(available),
        "missing_tables": sorted(set(TABLES) - available),
        "table_rows": {table: sum(item["rows"] for item in files if item["table"] == table)
                       for table in sorted(available)},
        "table_owner_counts": {table: len(owners[table]) for table in sorted(available)},
        "article_groups": dict(Counter(row["coverage_group"] for row in articles)),
        "structurally_eligible_count": sum(row["structurally_eligible"] is True
                                           for row in articles) if len(available) == 5 else None,
        "m1_ready_for_m3_count": len(m1["ready_for_m3"]) if m1 else None,
        "field_quality": {table: {field: dict(metrics) for field, metrics in values.items()}
                          for table, values in field_quality.items() if table in available},
        "integrity_errors": dict(errors), "integrity_examples": dict(examples),
    }
    return articles, summary


def main() -> None:
    """Build group manifests and per-article audit from a source configuration."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", required=True, type=Path)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    config = json.loads(args.sources.read_text(encoding="utf-8"))
    args.snapshot.mkdir(parents=True, exist_ok=True)
    args.output.mkdir(parents=True, exist_ok=True)
    manifest = {"schema_version": 1, "created_at_utc": datetime.now(timezone.utc).isoformat(),
                "expected_member_count": 4, "expected_article_count": 20_000,
                "code": {"audit_script_sha256": sha256_file(Path(__file__)),
                         "verifier_sha256": sha256_file(Path(__file__).with_name(
                             "verify_m3_snapshot.py")),
                         "python": sys.version.split()[0],
                         "pyarrow": pa.__version__},
                "members": [], "shards": []}
    articles = []
    reports = []
    schemas: dict[str, dict[str, list[dict[str, object]]]] = defaultdict(dict)
    for member in config["members"]:
        remote = remote_lfs(member["repo"], member["revision"]) \
            if member["source_kind"] == "huggingface" else {}
        files, missing = stage_member(member, args.snapshot, remote)
        rows, report = scan_member(member, args.snapshot, files)
        articles.extend(rows)
        reports.append(report)
        safe_member = {key: value for key, value in member.items()
                       if key not in ("local_dir", "m1_validation")}
        safe_member["missing_tables"] = missing
        safe_member["files"] = len(files)
        manifest["members"].append(safe_member)
        manifest["shards"].extend(files)
        for file in files:
            schemas[file["table"]][member["member_id"]] = file["schema"]
    if len(articles) != 20_000 or len({row["arxiv_id"] for row in articles}) != 20_000:
        raise ValueError("Group assignment must contain 20,000 distinct IDs")
    schema_differences = {table: [member_id for member_id, schema in member_schemas.items()
                                  if schema != next(iter(member_schemas.values()))]
                          for table, member_schemas in schemas.items()}
    required_fields = {"papers": ("arxiv_id",),
                       "references": ("arxiv_id", "ref_arxiv_id"),
                       "elements": ("element_id", "arxiv_id", "kind"),
                       "hierarchy": ("arxiv_id", "version", "element_id", "parent_id"),
                       "bibtex": ("arxiv_id", "citation_key", "entry_type")}
    nullable_declarations = [
        f"{member_id}.{table}.{field['name']}"
        for table, member_schemas in schemas.items()
        for member_id, schema in member_schemas.items()
        for field in schema
        if field["name"] in required_fields[table] and field["nullable"]
    ]
    dictionary_type_differences = [
        f"{member_id}.{table}.{field['name']}"
        for table, member_schemas in schemas.items()
        for member_id, schema in member_schemas.items()
        for field in schema
        if (table, field["name"]) in (("elements", "kind"), ("bibtex", "entry_type"))
        and not str(field["type"]).startswith("dictionary<")
    ]
    manifest_path = args.output / "group_input_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
    verification = verify_snapshot(args.snapshot, manifest)
    report = {"schema_version": 1, "group_snapshot_complete": all(
        not member["missing_tables"] for member in manifest["members"]),
        "snapshot_verification": verification,
        "member_reports": reports, "schema_differences": schema_differences,
        "required_fields_declared_nullable": nullable_declarations,
        "dictionary_type_differences": dictionary_type_differences,
        "known_structurally_eligible": sum(item["structurally_eligible_count"] or 0
                                           for item in reports),
        "members_waiting_for_tables": [member["member_id"] for member in manifest["members"]
                                       if member["missing_tables"]],
        "interpretation": "Missing M2 tables make group matching eligibility unknown for that member; absence is not zero BibTeX rows."}
    (args.output / "group_input_quality.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (args.output / "group_input_articles.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(articles[0]))
        writer.writeheader()
        writer.writerows(articles)
    print(json.dumps({"verified": verification["passed"],
                      "member_reports": [{key: item[key] for key in
                                          ("member_id", "missing_tables", "table_rows",
                                           "article_groups", "integrity_errors")}
                                         for item in reports],
                      "schema_differences": schema_differences},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
