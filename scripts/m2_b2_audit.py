"""B2 strict validator, copied without semantic changes from the frozen native audit.

No baseline A workflow, migration, helper pin or checkpoint is loaded at runtime.
The AST-equivalence regression protects the existing strict validation standard.
"""
from collections import Counter
import re
from pathlib import Path
import hashlib
import json

TABLES = ("elements", "hierarchy", "bibtex")

def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))

def arrow_schemas():
    import pyarrow as pa
    s, d = pa.string(), pa.dictionary(pa.int32(), pa.string())
    return {
        "elements": pa.schema([pa.field("element_id", s, False), pa.field("arxiv_id", s, False),
                               pa.field("kind", d, False), pa.field("content", s)]),
        "hierarchy": pa.schema([pa.field("arxiv_id", s, False), pa.field("version", pa.int64(), False),
                                pa.field("element_id", s, False), pa.field("parent_id", s, False)]),
        "bibtex": pa.schema([pa.field("arxiv_id", s, False), pa.field("citation_key", s, False),
                             pa.field("entry_type", d, False), pa.field("title", s),
                             pa.field("authors", pa.list_(s)), pa.field("year", pa.int64()),
                             pa.field("doi", s), pa.field("journal", s), pa.field("url", s)]),
    }

def inspect_input(directory, version, record, runner):
    try:
        return runner.inspect_source(directory, version, record)
    except runner.ParseError as exc:
        # inspect_source verifies every file/hash before its case-sensitive glob.
        # Keep the pinned parser unchanged; explicitly retain this Linux failure
        # in coverage, never manufacture output or rename the immutable M1 source.
        files = record.get("files", [])
        if (str(exc) == "M1 success has no TeX" and record.get("status") == "success"
                and any(Path(n).suffix.lower() == ".tex" for n in files)
                and not any(n.endswith(".tex") for n in files)):
            return "input_error_uppercase_tex"
        raise

def audit_attempt(attempt, rows, runner, *, expected_parser_commit):
    """Verify full checkpoint/table equality and own-version citation evidence."""
    import pyarrow.parquet as pq
    from src.m2.latex import citation_keys
    root = Path(attempt["run_root"])
    publication = Path(attempt["publication_root"])
    if publication.resolve() != root.resolve() or attempt["retryable"]:
        raise ValueError("Retryable/partial attempt is not a completed export; resume required")
    definition = read(root / "definition.json")
    # ADR-005: a tolerant run reads empty citation items as LaTeX does (no entry
    # requested); the audit must read the stored content with the same rule.
    tolerant = definition.get("unverified_constructs_policy") == "adr-003-v1"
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
                cited = set(citation_keys(content, allow_empty=tolerant))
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


# Kiểm tra một bài trong bộ nhớ (schema, độ phủ phiên bản, cây, trích dẫn đúng phiên bản).
PUBLICATION_STATUSES = {"success", "parse_error", "empty_no_tex", "source_unavailable", "input_error", "bibliography_only", "bbl_fallback"}


def error_family(message):
    text = message or ""
    for pattern, label in [(r"Unsupported prose command:?[ \\]*([A-Za-z@]+)", "command"),
                           (r"Unsupported environment:?[ {]*([^}\s]+)", "environment")]:
        match = re.search(pattern, text)
        if match:
            return label + ":" + match[1]
    for token in ("Cited bibliography entries unavailable", "Missing compilation resource",
                  "Expected exactly one documentclass root", "Unclosed balanced argument",
                  "Expected '{'", "Conditional command", "timeout"):
        if token.lower() in text.lower():
            return token
    return text.split(":", 1)[0][:160] or "none"


def audit_publication(payload, rows, *, tolerant=False):
    """Same native structural/own-version invariants, without Parquet I/O.

    Arrow schema conversion and JSON equality are checked in memory. This does
    not certify an exported dataset: there is intentionally no Parquet artifact.
    ``tolerant`` must match the parsing profile (ADR-005 empty citation items).
    """
    import pyarrow as pa
    from src.m2 import runner
    from src.m2.latex import citation_keys
    normalized = json.loads(runner.encoded(payload))
    runner.validate_tables(normalized)
    expected = {(a, v): owner for a, owner, v, _, _ in rows}
    records = normalized["versions"]
    if (len(records) != len(expected) or {(r["arxiv_id"], r["version"]) for r in records} != set(expected)
            or len({a for a, _ in expected}) != 1):
        raise ValueError("Version coverage mismatch")
    aid = next(iter(expected))[0]
    for name, schema in arrow_schemas().items():
        if any(r["arxiv_id"] != aid for r in normalized[name]):
            raise ValueError("Cross-publication table rows")
        # Enforce official field types, nullability and values without writing files.
        table = pa.Table.from_pylist(normalized[name], schema=schema)
        if any(not f.nullable and table.column(f.name).null_count for f in schema):
            raise ValueError("Null required schema field")
        if table.to_pylist() != normalized[name]:
            raise ValueError("Schema conversion changed values")
        del table
    nodes = {r["element_id"]: r for r in normalized["elements"]}
    bib = {r["citation_key"] for r in normalized["bibtex"]}
    for rec in records:
        if rec["status"] not in PUBLICATION_STATUSES or rec["mssv"] != expected[aid, rec["version"]]:
            raise ValueError("Invalid version identity/status")
        edges = [e for e in normalized["hierarchy"] if e["version"] == rec["version"]]
        if rec["status"] != "success":
            if edges:
                raise ValueError("Unsuccessful version has hierarchy output")
            if rec["status"] == "empty_no_tex" and rec.get("bibliography_evidence"):
                # No-TeX version read from its own .bbl: bibliography rows only.
                own = {entry["key"] for entry in rec["bibliography_evidence"]}
                aliases = rec.get("citation_aliases", {})
                note = rec.get("bbl_conversion_note", {})
                if (rec.get("element_count") != 0 or rec.get("edge_count") != 0
                        or note.get("status") != "converted_no_tex"
                        or set(aliases) != own or not set(aliases.values()) <= bib):
                    raise ValueError("No-TeX bibliography lacks own-version canonical evidence")
            if rec["status"] in {"bibliography_only", "bbl_fallback"}:
                body_error = rec.get("body_parse_error", {})
                if (rec.get("element_count") != 0 or rec.get("edge_count") != 0
                        or not rec.get("error") or body_error.get("status") != "parse_error"
                        or body_error.get("error") != rec["error"]):
                    raise ValueError("Bibliography fallback lacks rejected-body evidence")
                own = {entry["key"] for entry in rec.get("bibliography_evidence", [])}
                aliases = rec.get("citation_aliases", {})
                if not own or set(aliases) != own or not set(aliases.values()) <= bib:
                    raise ValueError("Bibliography fallback lacks own-version canonical evidence")
            continue
        if not edges:
            raise ValueError("Success has no hierarchy output")
        parents = {e["element_id"]: e["parent_id"] for e in edges}
        keys = set()
        for edge in edges:
            node = edge["element_id"]
            content = nodes[node]["content"] or ""
            cited = set(citation_keys(content, allow_empty=tolerant))
            if "*" in cited and (r"\nocite{*}" not in content or r"\cite{*}" in content):
                raise ValueError("Invalid wildcard citation")
            keys.update(cited - {"*"})
            while node in parents:
                node = parents[node]
            if nodes[node]["content"] != f"Version {rec['version']} root":
                raise ValueError("Hierarchy reaches a different version root")
        aliases = rec.get("citation_aliases", {})
        own = {b["key"] for b in rec.get("bibliography_evidence", [])}
        # ADR-006: a cited key with no entry in any bibliography of this version is
        # kept literal (LaTeX prints "?") and must be declared on the version.
        unresolved = set(rec.get("unresolved_citation_keys", []))
        if unresolved & own:
            raise ValueError("Declared unresolved citation has bibliography evidence")
        keys -= unresolved
        if not keys <= bib or any(not any(k in own and value == key for k, value in aliases.items()) for key in keys):
            raise ValueError("Citation lacks bibliography evidence in its own version")
    if any(e["version"] not in {r["version"] for r in records} for e in normalized["hierarchy"]):
        raise ValueError("Unexpected hierarchy version")
    proof = dict(verified=True, json_sha256=runner.digest(runner.encoded(normalized)),
                 tables={n: len(normalized[n]) for n in runner.TABLE_COLUMNS},
                 schemas={n: str(s) for n, s in arrow_schemas().items()},
                 checks=["official_schema", "json_roundtrip", "version_coverage", "hierarchy",
                         "canonical_keys", "own_version_evidence"])
    return normalized, proof
