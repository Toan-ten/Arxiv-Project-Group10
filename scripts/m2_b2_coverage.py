"""B2 coverage-only workflow: audit one publication in RAM, persist metrics only.

Receipts certify an audit at parse time, not reusable native/export checkpoints.
No parser, pilot, historical guard or full-export helper is changed.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import platform
import re
import subprocess
import time
import uuid

from scripts import m2_b2_release as b2, m2_b2_audit as audit, m2_b2_workflow as archive
from src.m2 import runner
from src.m2.latex import citation_keys

WORKFLOW = "b2-coverage-only-v1"
SELF = "scripts/m2_b2_coverage.py"
PROFILE = "config/m2_b2_coverage_source.json"
STATUSES = {"success", "parse_error", "empty_no_tex", "source_unavailable", "input_error", "bibliography_only", "bbl_fallback"}
VERSION_FIELDS = ("cohort", "arxiv_id", "version", "status", "gate_accepted", "quarantined",
                  "error", "error_family", "root_tex", "bibliography_status", "element_count",
                  "edge_count", "bibliography_count", "audit_verified")
PAPER_FIELDS = ("cohort", "arxiv_id", "versions", "raw_success_versions", "accepted_versions",
                "quarantined_versions", "all_versions_raw_success", "all_versions_gate_accepted",
                "all_versions_processed", "parse_audit_seconds")


def _source_identity():
    """Hash exactly one ordered byte snapshot, never a mixture of two profiles."""
    files = {p.relative_to(b2.REPO).as_posix(): p.read_bytes()
             for p in sorted((b2.REPO / "src/m2").glob("*.py"))}
    if not files:
        raise ValueError("Missing B2 source inventory")
    return ({name: runner.digest(data) for name, data in files.items()},
            runner.digest(b"".join(files.values())))


def profile():
    """Published-format profile, only when its original pilot bytes still match.

    A changed checkout needs candidate_profile(); it must not inherit old source
    hashes while claiming its current fingerprint. Published files stay immutable.
    """
    pilot = audit.read(b2.REPO / "config/m2_b2_pilot_source.json")
    source_files, fingerprint = _source_identity()
    if (source_files != pilot["source_files"] or fingerprint != pilot["parser_fingerprint"]
            or b2.inventory(b2.REPO, pilot["helper_files"]) != pilot["helper_files"]
            or audit.sha(b2.REPO / "requirements-m2.txt") != pilot["requirements_sha256"]
            or audit.sha(b2.REPO / archive.RANGES) != pilot["ranges_sha256"]):
        raise ValueError("Published pilot bytes differ; use explicit candidate qualification profile")
    return dict(format_version=1, workflow=WORKFLOW, production_release=False,
        parser_fingerprint=fingerprint, source_files=source_files,
        helper_files=b2.inventory(b2.REPO, [*pilot["helper_files"], SELF]),
        pilot_manifest_sha256=audit.sha(b2.REPO / "config/m2_b2_pilot_source.json"),
        archive_helper_sha256=audit.sha(b2.REPO / "scripts/m2_b2_workflow.py"),
        requirements_sha256=pilot["requirements_sha256"], ranges_sha256=pilot["ranges_sha256"],
        bibliography_policy=b2.POLICY, checkpoint_kind="audited_metrics_only",
        allow_native_checkpoint_reuse=False, runtime="cpu-only", minimum_python=[3, 11])


def candidate_profile():
    """Explicit local qualification identity; never a committed-release claim."""
    source_files, fingerprint = _source_identity()
    helpers = b2.inventory(b2.REPO, sorted({*b2.HELPERS, SELF, archive.SELF}))
    return dict(format_version=1, workflow=WORKFLOW, profile_kind="candidate_qualification",
        base_commit=b2.git_head(b2.REPO), production_release=False,
        parser_fingerprint=fingerprint, source_files=source_files, helper_files=helpers,
        archive_helper_sha256=helpers[archive.SELF],
        requirements_sha256=audit.sha(b2.REPO / "requirements-m2.txt"),
        ranges_sha256=audit.sha(b2.REPO / archive.RANGES), bibliography_policy=b2.POLICY,
        checkpoint_kind="audited_metrics_only", allow_native_checkpoint_reuse=False,
        allow_cross_fingerprint_resume=False, runtime="cpu-only", minimum_python=[3, 11])


def freeze_candidate(manifest_path):
    """Publish immutable qualification evidence outside the repository only."""
    path = archive.no_links(manifest_path).resolve()
    if path.is_relative_to(b2.REPO.resolve()):
        raise ValueError("Candidate qualification manifest must be outside the repository")
    value = candidate_profile()
    b2.publish(path, runner.encoded(value))
    return value


def verify(path, runtime_commit, *, local_qualification=False):
    import os
    import sys
    if type(local_qualification) is not bool:
        raise ValueError("local_qualification must be an explicit boolean")
    if not re.fullmatch(r"[0-9a-f]{40}", runtime_commit or ""):
        raise ValueError("Coverage needs its own qualified immutable commit SHA")
    value = audit.read(path)
    if local_qualification:
        if value.get("profile_kind") != "candidate_qualification":
            raise ValueError("Candidate qualification requires its own candidate profile")
        expected = candidate_profile()
    else:
        if value.get("profile_kind") == "candidate_qualification":
            raise ValueError("Candidate profile requires local_qualification=True; not a published runtime")
        expected = profile()
    if (value != expected or b2.git_head(b2.REPO) != runtime_commit
            or Path(runner.__file__).resolve() != b2.REPO / "src/m2/runner.py"):
        raise ValueError("Coverage helper/profile/identity bytes differ; explicit qualification required")
    if (b2.inventory(b2.REPO, value["source_files"]) != value["source_files"]
            or audit.sha(b2.REPO / "requirements-m2.txt") != value["requirements_sha256"]
            or audit.sha(b2.REPO / archive.RANGES) != value["ranges_sha256"]):
        raise ValueError("Qualified parser/dependencies/ranges differ")
    if sys.version_info < (3, 11) or os.environ.get("COLAB_GPU") == "1" or os.environ.get("COLAB_TPU_ADDR"):
        raise ValueError("Coverage requires Python >=3.11 and CPU-only runtime")
    if not local_qualification:
        files = [*value["source_files"], *value["helper_files"],
            "scripts/m2_b2_workflow.py", "config/m2_b2_pilot_source.json", PROFILE,
            "requirements-m2.txt", archive.RANGES]
        listing = subprocess.check_output(["git", "-C", str(b2.REPO), "ls-tree", "-r", runtime_commit, "--", *files], text=True)
        blobs = {line.split("\t", 1)[1]: line.split()[2] for line in listing.splitlines()}
        for rel in files:
            data = (b2.REPO / rel).read_bytes()
            blob = hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()
            if blobs.get(rel) != blob:
                raise ValueError(f"Coverage bytes not present at pinned commit: {rel}; release qualification required")
    return value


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


def audit_publication(payload, rows):
    """Same native structural/own-version invariants, without Parquet I/O.

    Arrow schema conversion and JSON equality are checked in memory. This does
    not certify an exported dataset: there is intentionally no Parquet artifact.
    """
    import pyarrow as pa
    normalized = json.loads(runner.encoded(payload))
    runner.validate_tables(normalized)
    expected = {(a, v): owner for a, owner, v, _, _ in rows}
    records = normalized["versions"]
    if (len(records) != len(expected) or {(r["arxiv_id"], r["version"]) for r in records} != set(expected)
            or len({a for a, _ in expected}) != 1):
        raise ValueError("Version coverage mismatch")
    aid = next(iter(expected))[0]
    for name, schema in audit.arrow_schemas().items():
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
        if rec["status"] not in STATUSES or rec["mssv"] != expected[aid, rec["version"]]:
            raise ValueError("Invalid version identity/status")
        edges = [e for e in normalized["hierarchy"] if e["version"] == rec["version"]]
        if rec["status"] != "success":
            if edges:
                raise ValueError("Unsuccessful version has hierarchy output")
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
            cited = set(citation_keys(content))
            if "*" in cited and (r"\nocite{*}" not in content or r"\cite{*}" in content):
                raise ValueError("Invalid wildcard citation")
            keys.update(cited - {"*"})
            while node in parents:
                node = parents[node]
            if nodes[node]["content"] != f"Version {rec['version']} root":
                raise ValueError("Hierarchy reaches a different version root")
        aliases = rec.get("citation_aliases", {})
        own = {b["key"] for b in rec.get("bibliography_evidence", [])}
        if not keys <= bib or any(not any(k in own and value == key for k, value in aliases.items()) for key in keys):
            raise ValueError("Citation lacks bibliography evidence in its own version")
    if any(e["version"] not in {r["version"] for r in records} for e in normalized["hierarchy"]):
        raise ValueError("Unexpected hierarchy version")
    proof = dict(verified=True, json_sha256=runner.digest(runner.encoded(normalized)),
                 tables={n: len(normalized[n]) for n in runner.TABLE_COLUMNS},
                 schemas={n: str(s) for n, s in audit.arrow_schemas().items()},
                 checks=["official_schema", "json_roundtrip", "version_coverage", "hierarchy",
                         "canonical_keys", "own_version_evidence"])
    return normalized, proof


def parse_publication(rows, number, timeout):
    aid = rows[0][0]
    ready, records = [], []
    for _, owner, version, directory, source in rows:
        status = audit.inspect_input(directory, version, source, runner)
        rec = dict(arxiv_id=aid, mssv=owner, version=version, status=status,
                   m1_source_status=source.get("status"), error=None)
        if status == "ready":
            ready.append((version, directory / f"v{version}"))
        elif status == "input_error_uppercase_tex":
            rec.update(status="input_error", error="M1 success has no TeX")
        records.append(rec)
    started = time.perf_counter()
    # Match native runner evidence selection, including verified supplementary BBL.
    payload = runner.parse_versions(aid, ready, bbl_fallback=True,
                                    version_executor=runner.VersionExecutor(timeout))
    parsed = {r["version"]: r for r in payload.pop("versions")}
    for rec in records:
        if rec["version"] in parsed:
            rec.update(parsed[rec["version"]])
    payload["versions"] = records
    if any(r.get("retryable") for r in records):
        raise ValueError(f"Retryable parser timeout for {aid}; no completed receipt; Resume required")
    payload, proof = audit_publication(payload, rows)
    quality = b2.bibliography_policy([payload], source_versions={(a, v): d / f"v{v}" for a, _, v, d, _ in rows})
    quarantined = quality["status"] != "CLEAR"
    versions = []
    for rec in payload["versions"]:
        versions.append(dict(cohort=number, arxiv_id=aid, version=rec["version"], status=rec["status"],
            gate_accepted=rec["status"] == "success" and not quarantined,
            quarantined=rec["status"] == "success" and quarantined, error=rec.get("error"),
            error_family=("QUARANTINED" if rec["status"] == "success" and quarantined else
                          error_family(rec.get("error")) if rec.get("error") else
                          rec["status"] if rec["status"] not in {"success", "empty_no_tex"} else "none"), root_tex=rec.get("root"),
            bibliography_status=rec.get("bibliography_status"), element_count=rec.get("element_count", 0),
            edge_count=rec.get("edge_count", 0), bibliography_count=rec.get("bibliography_count", 0), audit_verified=True))
    paper = dict(cohort=number, arxiv_id=aid, versions=len(versions),
        raw_success_versions=sum(v["status"] == "success" for v in versions),
        accepted_versions=sum(v["gate_accepted"] for v in versions), quarantined_versions=sum(v["quarantined"] for v in versions),
        all_versions_raw_success=all(v["status"] == "success" for v in versions),
        all_versions_gate_accepted=all(v["gate_accepted"] for v in versions),
        all_versions_processed=all(v["status"] in {"success", "empty_no_tex"} and not v["quarantined"] for v in versions),
        parse_audit_seconds=time.perf_counter() - started)
    # Preserve conflict provenance; omit raw trees, raw bibliography and visible prose.
    issues = quality["issues"]
    del payload
    return dict(versions=versions, paper=paper, quality=dict(status=quality["status"], issues=issues), audit=proof)


def context(config):
    manifest = Path(config["manifest"])
    identity = verify(manifest, config["runtime_commit"], local_qualification=config.get("local_qualification", False))
    start, end = config["start_cohort"], config["end_cohort"]
    if type(start) is not int or type(end) is not int or not 1 <= start <= end <= 200:
        raise ValueError("Cohort range must be 1..200")
    if not re.fullmatch(r"[0-9]{8}", config["student_id"]):
        raise ValueError("STUDENT_ID must have 8 digits")
    timeout = config.get("timeout_seconds", 300)
    if isinstance(timeout, bool) or not isinstance(timeout, (float, int)) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("Invalid timeout_seconds")
    # Each root is explicit authorization, including a resolved Drive shortcut.
    roots = [archive.no_links(Path(p).resolve(strict=True)) for p in config["input_roots"]]
    if len(roots) != len(set(roots)):
        raise ValueError("Duplicate input root")
    items = {}
    for number in range(start, end + 1):
        name = f"cohort_{number:04d}_corpus"
        candidates = [root for root in roots if any((root / (name + ext)).exists() for ext in (".tar.gz", ".manifest.json", ".tar.gz.sha256"))]
        if len(candidates) != 1:
            raise ValueError(f"Missing or duplicate triplet: {name}; searched {roots}")
        root = candidates[0]
        files = [archive.safe(root, name + ext) for ext in (".tar.gz", ".manifest.json", ".tar.gz.sha256")]
        missing = [str(p) for p in files if not p.is_file()]
        if missing:
            raise ValueError(f"Incomplete M1 triplet: {missing}")
        item = dict(number=number, archive=files[0].name, sha256=audit.sha(files[0]),
            sidecars={p.name: audit.sha(p) for p in files[1:]}, checksum_authority="M1_triplet")
        archive.archive_item(root, item)
        items[number] = (root, item)
    output, scratch = archive.no_links(config["output_root"]), archive.no_links(config["scratch_root"])
    protected = [b2.REPO.resolve(), *roots]
    if output == scratch or output.is_relative_to(scratch) or scratch.is_relative_to(output):
        raise ValueError("Scratch and durable output must be separate")
    if any(p.is_relative_to(r) or r.is_relative_to(p) for p in (output, scratch) for r in protected):
        raise ValueError("Output/scratch overlap source/code")
    definition = dict(workflow=WORKFLOW, runtime_commit=config["runtime_commit"],
        identity_kind="UNCOMMITTED_LOCAL_QUALIFICATION" if config.get("local_qualification") else "COMMITTED_COVERAGE_RELEASE", manifest_sha256=audit.sha(manifest),
        parser_fingerprint=identity["parser_fingerprint"], student_id=config["student_id"],
        start_cohort=start, end_cohort=end, archives=[item for _, item in items.values()],
        timeout_seconds=timeout, scope="smoke" if config.get("smoke") else "full", quality_policy=b2.POLICY)
    key = "coverage-" + runner.digest(runner.encoded(definition))[:20]
    for path in (output / config["student_id"] / key, scratch / key):
        archive.no_links(path)
        if path.exists() and any(p.is_symlink() or getattr(p, "is_junction", lambda: False)() for p in path.rglob("*")):
            raise ValueError("Link inside coverage artifacts")
    return dict(root=output / config["student_id"] / key, scratch=scratch / key, definition=definition,
                items=items, timeout=timeout, smoke=bool(config.get("smoke")))


def receipt_read(path, definition, source_hash, rows):
    envelope = audit.read(path)
    value = envelope["payload"]
    if runner.digest(runner.encoded(value)) != envelope["sha256"]:
        raise ValueError(f"Coverage receipt checksum mismatch: {path}")
    if (value["definition_sha256"] != runner.digest(runner.encoded(definition)) or value["source_sha256"] != source_hash
            or [(v["arxiv_id"], v["version"]) for v in value["versions"]] != [(a, v) for a, _, v, _, _ in rows]
            or not value["audit"]["verified"]):
        raise ValueError(f"Coverage receipt provenance/selection mismatch: {path}")
    if any(v["status"] not in STATUSES or v["audit_verified"] is not True
           or v["gate_accepted"] != (v["status"] == "success" and value["quality"]["status"] == "CLEAR")
           or v["quarantined"] != (v["status"] == "success" and value["quality"]["status"] != "CLEAR") for v in value["versions"]):
        raise ValueError("Invalid coverage receipt metrics")
    paper = value["paper"]
    versions = value["versions"]
    if (paper["versions"] != len(versions) or paper["arxiv_id"] != versions[0]["arxiv_id"]
            or paper["raw_success_versions"] != sum(v["status"] == "success" for v in versions)
            or paper["accepted_versions"] != sum(v["gate_accepted"] for v in versions)
            or paper["quarantined_versions"] != sum(v["quarantined"] for v in versions)):
        raise ValueError("Coverage paper/version counters mismatch")
    return value


def csv_data(rows, fields):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="raise", lineterminator="\n")
    writer.writeheader(); writer.writerows(rows)
    return stream.getvalue().encode("utf8")


def statistics(versions, papers):
    counts = Counter(v["status"] for v in versions)
    total = len(versions)
    eligible = counts["success"] + counts["parse_error"]
    ratio = lambda n, d: n / d if d else None
    accepted = sum(v["gate_accepted"] for v in versions)
    return dict(versions=total, papers=len(papers), statuses=dict(counts), eligible_source_versions=eligible,
        raw_success_versions=counts["success"], gate_accepted_versions=accepted,
        quarantined_versions=sum(v["quarantined"] for v in versions),
        raw_success_fraction_all=ratio(counts["success"], total), gate_accepted_fraction_all=ratio(accepted, total),
        raw_success_fraction_eligible=ratio(counts["success"], eligible), gate_accepted_fraction_eligible=ratio(accepted, eligible),
        parse_error_fraction_all=ratio(counts["parse_error"], total), empty_no_tex_fraction_all=ratio(counts["empty_no_tex"], total),
        papers_all_versions_raw_success=sum(p["all_versions_raw_success"] for p in papers),
        papers_all_versions_gate_accepted=sum(p["all_versions_gate_accepted"] for p in papers),
        papers_all_versions_processed=sum(p["all_versions_processed"] for p in papers),
        paper_raw_success_fraction=ratio(sum(p["all_versions_raw_success"] for p in papers), len(papers)),
        paper_gate_accepted_fraction=ratio(sum(p["all_versions_gate_accepted"] for p in papers), len(papers)),
        parse_audit_seconds=sum(p["parse_audit_seconds"] for p in papers))


def reports(ctx, receipts, completed, stop_reason=None):
    versions = [v for r in receipts for v in r["versions"]]
    papers = [r["paper"] for r in receipts]
    if len({(v["cohort"], v["arxiv_id"], v["version"]) for v in versions}) != len(versions):
        raise ValueError("Duplicate report version")
    errors = [v for v in versions if v["status"] not in {"success", "empty_no_tex"} or v["quarantined"]]
    families = defaultdict(list)
    for v in errors:
        families["QUARANTINED" if v["quarantined"] else v["error_family"]].append(v)
    summary = dict(format_version=1, workflow=WORKFLOW, runtime_commit=ctx["definition"]["runtime_commit"],
        identity_kind=ctx["definition"]["identity_kind"],
        parser_fingerprint=ctx["definition"]["parser_fingerprint"], cohort_range=[ctx["definition"]["start_cohort"], ctx["definition"]["end_cohort"]],
        processing_status="COMPLETE" if len(completed) == len(ctx["items"]) else "PARTIAL", completed_cohorts=completed,
        scope=ctx["definition"]["scope"], stop_reason=stop_reason, **statistics(versions, papers),
        denominator_note="only verified publication receipts contribute; PARTIAL does not imply complete selected coverage; all includes no-TeX/unavailable/input errors; eligible=success+parse_error; fractions are 0..1; paper success requires every version",
        per_cohort={str(n): statistics([v for v in versions if v["cohort"] == n], [p for p in papers if p["cohort"] == n]) for n in ctx["items"]},
        top_error_families=sorted([dict(family=f, versions=len(vs), publications=len({v["arxiv_id"] for v in vs})) for f, vs in families.items()], key=lambda x: (-x["versions"], x["family"])),
        quality_issues=[dict(arxiv_id=r["paper"]["arxiv_id"], issues=r["quality"]["issues"]) for r in receipts if r["quality"]["issues"]],
        audit=dict(verified_receipts=len(receipts), schema="official_types_in_memory", parquet_generated=False,
                   resume="checksum/provenance/source-bound audit receipts; trees are not retained or re-audited"),
        archive_coverage=[dict(number=n, expected_publications=100, included_publications=len(audit.read(root/f"cohort_{n:04d}_corpus.manifest.json")["included_ids"])) for n, (root, _) in ctx["items"].items()],
        runtime_scope="sum publication parse+audit+quality seconds; excludes archive staging, fingerprints, report I/O and cached reruns; not final performance benchmark",
        python=platform.python_version(), platform=platform.platform())
    blobs = {"version_results.csv": csv_data(versions, VERSION_FIELDS), "paper_results.csv": csv_data(papers, PAPER_FIELDS),
             "m2_errors.csv": csv_data(errors, VERSION_FIELDS)}
    summary["report_checksums"] = {name: runner.digest(data) for name, data in blobs.items()}
    blobs["benchmark_summary.json"] = runner.encoded(summary)
    target = ctx["root"] / "reports" / runner.digest(blobs["benchmark_summary.json"])[:20]
    for name, data in blobs.items():
        b2.publish(target / name, data)
    return dict(campaign=str(ctx["root"]), report=str(target), completed_cohorts=completed, summary=summary)


def operate(config, action):
    if action not in {"plan", "smoke", "run", "resume", "report"}:
        raise ValueError("Unknown action")
    config = dict(config, smoke=True) if action == "smoke" else config
    ctx = context(config)
    def verify_profile_identity():
        verify(config["manifest"], config["runtime_commit"],
               local_qualification=config.get("local_qualification", False))
        if audit.sha(Path(config["manifest"])) != ctx["definition"]["manifest_sha256"]:
            raise ValueError("Coverage profile bytes changed during processing")
    if action == "plan":
        return dict(campaign=str(ctx["root"]), cohorts=list(ctx["items"]), writes=False,
                    archives=ctx["definition"]["archives"], runtime_commit=config["runtime_commit"],
                    parser_fingerprint=ctx["definition"]["parser_fingerprint"])
    ctx["root"].mkdir(parents=True, exist_ok=True)
    receipts, completed = [], []
    with b2.writer(ctx["root"]):
        b2.publish(ctx["root"] / "definition.json", runner.encoded(ctx["definition"]))
        try:
            for number, (root, item) in ctx["items"].items():
                marker = ctx["root"] / "completed" / f"{number:04d}.json"
                if action == "report":
                    # Report reads no parser/trees/scratch. Only cohorts with a
                    # committed completion marker enter this read-only summary.
                    if not marker.exists():
                        continue
                    envelope = audit.read(marker); marked = envelope["payload"]
                    if runner.digest(runner.encoded(marked)) != envelope["sha256"]:
                        raise ValueError("Coverage marker checksum mismatch")
                    if (marked["definition_sha256"] != runner.digest(runner.encoded(ctx["definition"]))
                            or marked["archive_sha256"] != item["sha256"]):
                        raise ValueError("Coverage marker provenance mismatch")
                    start_index = len(receipts)
                    for rel, h in marked["receipts"].items():
                        path = archive.safe(ctx["root"], rel)
                        if audit.sha(path) != h:
                            raise ValueError("Coverage completed receipt checksum mismatch")
                        envelope = audit.read(path); value = envelope["payload"]
                        selection = [(v["arxiv_id"], "", v["version"], None, None) for v in value["versions"]]
                        receipts.append(receipt_read(path, ctx["definition"], value["source_sha256"], selection))
                    actual_selection = [[v["arxiv_id"], v["version"]] for receipt in receipts[start_index:] for v in receipt["versions"]]
                    if actual_selection != marked["selection"]:
                        raise ValueError("Coverage marker selection mismatch")
                    completed.append(number)
                    continue
                staging = dict(archives=root, items={number: item}, root=ctx["root"], scratch=ctx["scratch"])
                corpus, inventory = archive.materialize(staging, dict(number=number))
                rows = runner.selection(corpus)
                grouped = defaultdict(list)
                for row in rows:
                    grouped[row[0]].append(row)
                if ctx["smoke"]:
                    grouped = dict(list(grouped.items())[:1])
                hashes = {}
                for aid, selected in grouped.items():
                    path = ctx["root"] / "receipts" / f"{number:04d}" / (aid.replace(".", "-") + ".json")
                    source_hash = runner.source_fingerprint(selected[0][3])[0]
                    if path.exists():
                        value = receipt_read(path, ctx["definition"], source_hash, selected)
                    else:
                        value = parse_publication(selected, number, ctx["timeout"])
                        verify_profile_identity()
                        if runner.source_fingerprint(selected[0][3])[0] != source_hash:
                            raise ValueError("Source changed during coverage parse")
                        value.update(source_sha256=source_hash, definition_sha256=runner.digest(runner.encoded(ctx["definition"])))
                        b2.publish(path, runner.encoded(dict(payload=value, sha256=runner.digest(runner.encoded(value)))))
                    receipts.append(value)
                    hashes[path.relative_to(ctx["root"]).as_posix()] = audit.sha(path)
                if archive.validate_corpus(corpus, number, item, root) != inventory:
                    raise ValueError("Input changed during cohort processing")
                verify_profile_identity()
                marker_data = dict(definition_sha256=runner.digest(runner.encoded(ctx["definition"])), receipts=hashes,
                    selection=[[a, v] for selected in grouped.values() for a, _, v, _, _ in selected],
                    archive_sha256=item["sha256"], input_fingerprint=inventory["input_fingerprint"])
                b2.publish(marker, runner.encoded(dict(payload=marker_data, sha256=runner.digest(runner.encoded(marker_data)))))
                completed.append(number)
                print(f"Coverage {number:04d} verified; metrics only", flush=True)
        except BaseException as exc:
            reports(ctx, receipts, completed, f"{type(exc).__name__}: {exc}")
            raise
        verify_profile_identity()
        return reports(ctx, receipts, completed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["freeze", "freeze-candidate", "plan", "smoke", "run", "resume", "report"])
    parser.add_argument("--config", type=Path)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    if args.action == "freeze-candidate":
        if args.manifest is None:
            parser.error("freeze-candidate requires explicit --manifest outside the repository")
        value = freeze_candidate(args.manifest)
        print(json.dumps(dict(manifest=str(args.manifest), profile_kind=value["profile_kind"],
                              parser_fingerprint=value["parser_fingerprint"])))
    elif args.action == "freeze":
        target = args.manifest or b2.REPO / PROFILE
        b2.publish(target, runner.encoded(profile()))
        print(json.dumps(dict(manifest=str(target))))
    else:
        if not args.config:
            parser.error("--config is required")
        result = operate(audit.read(args.config), args.action)
        output = {k: v for k, v in result.items() if k != "summary"}
        if "summary" in result:
            summary = result["summary"]
            output.update({k: summary[k] for k in ("processing_status", "identity_kind", "versions", "papers", "statuses",
                "raw_success_fraction_all", "raw_success_fraction_eligible", "gate_accepted_fraction_all",
                "gate_accepted_fraction_eligible", "quarantined_versions", "parse_audit_seconds")})
        print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
