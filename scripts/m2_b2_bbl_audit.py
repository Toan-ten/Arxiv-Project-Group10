"""Integration-only native audit: frozen strict checks plus rejected-body bibliography.

The original A and B2 audit modules remain unchanged. No fallback is body success.
"""
from collections import Counter
from pathlib import Path
from scripts.m2_b2_audit import TABLES, sha, read, arrow_schemas, inspect_input

def audit_attempt(attempt, rows, runner, *, expected_parser_commit):
    """Verify full checkpoint/table equality and own-version citation evidence."""
    import pyarrow.parquet as pq
    from src.m2.latex import citation_keys
    root = Path(attempt["run_root"])
    publication = Path(attempt["publication_root"])
    if publication.resolve() != root.resolve() or attempt["retryable"]:
        raise ValueError("Retryable/partial attempt is not a completed export; resume required")
    definition = read(root / "definition.json")
    provenance = attempt["provenance"]
    if (provenance["git_commit"] != expected_parser_commit
            or provenance["input_fingerprint"] != definition["input_fingerprint"]
            or provenance["parser_fingerprint"] != definition["parser_fingerprint"]):
        raise ValueError("Run provenance mismatch")
    expected = {(a, v): owner for a, owner, v, _, _ in rows}
    detail = attempt["versions_detail"]
    if len(detail) != len(expected) or {(r["arxiv_id"], r["version"]) for r in detail} != set(expected):
        raise ValueError("Version coverage mismatch")
    accepted = {"success", "parse_error", "empty_no_tex", "source_unavailable", "input_error", "bibliography_only", "bbl_fallback"}
    if any(r["status"] not in accepted or r["mssv"] != expected[r["arxiv_id"], r["version"]] for r in detail):
        raise ValueError("Invalid version identity/status")
    source_rows = {(a, v): (d, rec) for a, _, v, d, rec in rows}
    for record in detail:
        if record["status"] == "input_error":
            directory, source = source_rows[record["arxiv_id"], record["version"]]
            if (inspect_input(directory, record["version"], source, runner) != "input_error_uppercase_tex"
                    or record["error"] != "M1 success has no TeX"):
                raise ValueError("Unverified input_error; batch cannot be published")
    if dict(Counter(r["status"] for r in detail)) != attempt["statuses"]:
        raise ValueError("Status counters differ from version records")
    checksums = read(publication / "output_checksums.json")
    filenames = {f"data/{n}/part-00000.parquet" for n in TABLES}
    if set(checksums) != filenames or any(sha(publication / f) != checksums[f] for f in filenames):
        raise ValueError("Parquet checksum mismatch")
    tables = {}
    for name, schema in arrow_schemas().items():
        path = publication / "data" / name / "part-00000.parquet"
        if pq.read_schema(path) != schema:
            raise ValueError(f"Wrong Parquet schema: {name}")
        tables[name] = pq.read_table(path).to_pylist()
    runner.validate_tables(tables)
    combined = {n: [] for n in TABLES}
    versions = []
    directories = {d for _, _, _, d, _ in rows}
    for directory in sorted(directories):
        envelope = read(root / "papers" / directory.name / "result.json")
        payload = envelope["payload"]
        if runner.digest(runner.encoded(payload)) != envelope["sha256"]:
            raise ValueError("Paper checkpoint checksum mismatch")
        runner.validate_tables(payload)
        own_aids = {a for a, _, _, d, _ in rows if d == directory}
        if len(own_aids) != 1 or any(r["arxiv_id"] not in own_aids for n in TABLES for r in payload[n]):
            raise ValueError("Cross-publication checkpoint rows")
        versions.extend(payload["versions"])
        nodes = {r["element_id"]: r for r in payload["elements"]}
        bib = {r["citation_key"] for r in payload["bibtex"]}
        for record in payload["versions"]:
            aid, version = record["arxiv_id"], record["version"]
            if (aid, version) not in expected or record["mssv"] != expected[aid, version]:
                raise ValueError("Cross-paper/version checkpoint")
            edges = [e for e in payload["hierarchy"] if e["version"] == version]
            if record["status"] != "success":
                if edges:
                    raise ValueError("Unsuccessful version has hierarchy output")
                if record["status"] == "empty_no_tex" and record.get("bibliography_evidence"):
                    # No-TeX version read from its own .bbl: bibliography rows only.
                    own = {entry["key"] for entry in record["bibliography_evidence"]}
                    aliases = record.get("citation_aliases", {})
                    note = record.get("bbl_conversion_note", {})
                    if (record.get("element_count") != 0 or record.get("edge_count") != 0
                            or note.get("status") != "converted_no_tex"
                            or set(aliases) != own or not set(aliases.values()) <= bib):
                        raise ValueError("No-TeX bibliography lacks own-version canonical evidence")
                if record["status"] in {"bibliography_only", "bbl_fallback"}:
                    body_error = record.get("body_parse_error", {})
                    if (record.get("element_count") != 0 or record.get("edge_count") != 0
                            or not record.get("error") or body_error.get("status") != "parse_error"
                            or body_error.get("error") != record["error"]):
                        raise ValueError("Bibliography fallback lacks rejected-body evidence")
                    own = {entry["key"] for entry in record.get("bibliography_evidence", [])}
                    aliases = record.get("citation_aliases", {})
                    if not own or set(aliases) != own or not set(aliases.values()) <= bib:
                        raise ValueError("Bibliography fallback lacks own-version canonical evidence")
                    # Keep the converter export contract in addition to legacy diagnostics.
                    if (not own or set(aliases) != own or not set(aliases.values()) <= bib
                            or record.get("element_count") != 0 or record.get("edge_count") != 0
                            or record.get("bibliography_count") != len(record["bibliography_evidence"])
                            or not record.get("bibliography_sources") or not record.get("error")
                            or record.get("body_parse_error") != dict(status="parse_error",
                                error=record["error"], error_origin=record.get("error_origin"))
                            or any(n["kind"] == "document" and n["content"] == f"Version {version} root"
                                   for n in nodes.values())):
                        raise ValueError("Bibliography-only version lacks evidence or contains body output")
                continue
            parents = {e["element_id"]: e["parent_id"] for e in edges}
            keys = set()
            for edge in edges:
                node = edge["element_id"]
                content = nodes[node]["content"] or ""
                cited = set(citation_keys(content))
                if "*" in cited and (r"\nocite{*}" not in content or r"\cite{*}" in content):
                    raise ValueError("Invalid wildcard citation")
                keys.update(cited - {"*"})
                while node in parents:
                    node = parents[node]  # validate_tables already rejects cycles.
                if nodes[node]["content"] != f"Version {version} root":
                    raise ValueError("Hierarchy reaches a different version root")
            aliases = record.get("citation_aliases", {})
            own = {b["key"] for b in record.get("bibliography_evidence", [])}
            # ADR-006: a cited key with no entry in any bibliography of this version is
            # kept literal (LaTeX prints "?") and must be declared on the version.
            unresolved = set(record.get("unresolved_citation_keys", []))
            if unresolved & own:
                raise ValueError("Declared unresolved citation has bibliography evidence")
            keys -= unresolved
            if not keys <= bib or any(not any(k in own and v == key for k, v in aliases.items()) for key in keys):
                raise ValueError("Citation lacks bibliography evidence in its own version")
        for name in TABLES:
            combined[name].extend(payload[name])
    if sorted(versions, key=lambda r: (r["arxiv_id"], r["version"])) != sorted(detail, key=lambda r: (r["arxiv_id"], r["version"])):
        raise ValueError("Attempt differs from checkpoints")
    if combined != tables or {n: len(tables[n]) for n in TABLES} != attempt["tables"]:
        raise ValueError("Parquet differs from checkpoint rows/counts")
    return dict(verified=True, statuses=attempt["statuses"], tables=attempt["tables"],
                papers=attempt["papers"], versions=len(detail),
                all_versions_parsed=attempt["all_versions_processed"],
                partial_coverage=not attempt["all_versions_processed"], checksums=checksums,
                input_fingerprint=definition["input_fingerprint"],
                parser_fingerprint=definition["parser_fingerprint"],
                publication_root=str(publication))
