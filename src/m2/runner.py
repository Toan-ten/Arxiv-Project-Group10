"""Offline M1-corpus -> M2 tables, with isolated immutable run directories."""
from __future__ import annotations

from contextlib import ExitStack
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import math
import subprocess
import sys
import tempfile
import time
import uuid

# Each version uses a bounded child worker on Windows and Linux alike.
PARSE_TIMEOUT_SECONDS = 300
from collections import Counter
from datetime import datetime, timezone

from .artifacts import stage_bbl_artifacts
from .latex import ParseError, safe_path
from src.m2.parser import parse_versions
from .bbl_selection import inspect_group_a
from .bbl_group_a import NOTE_COLUMNS
from .execution import VersionExecutor


TABLE_COLUMNS = {
    "elements": ("element_id", "arxiv_id", "kind", "content"),
    "hierarchy": ("arxiv_id", "version", "element_id", "parent_id"),
    "bibtex": ("arxiv_id", "citation_key", "entry_type", "title", "authors", "year", "doi", "journal", "url"),
}


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def parser_fingerprint():
    """Băm phẳng mọi tệp `src/m2/*.py` theo thứ tự tên; giữ đồng bộ với LEGACY_HELPERS."""
    return digest(b"".join(p.read_bytes() for p in sorted(Path(__file__).resolve().parent.glob("*.py"))))


def measurement_environment():
    """Name the testbed instead of hardcoding it; the course benchmark is Colab CPU-only."""
    try:
        import google.colab  # noqa: F401
    except ImportError:
        return "local"
    if os.environ.get("COLAB_GPU") == "1":
        return "colab-gpu"
    if os.environ.get("COLAB_TPU_ADDR"):
        return "colab-tpu"
    return "colab-cpu"


def peak_rss_kib_linux():
    """ru_maxrss is KiB on Linux; elsewhere the platform does not expose it this way."""
    if sys.platform != "linux":
        return None
    import resource
    return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


def output_bytes(root):
    """Current publication size, excluding bookkeeping and retry history."""
    total = 0
    for path in root.rglob("*"):
        parts = path.relative_to(root).parts
        history = (parts[0] in {"attempts", "summaries", "partial_attempts"}
                   or len(parts) > 2 and parts[0] == "papers" and parts[2] == "partial")
        if path.is_file() and not history:
            total += path.stat().st_size
    return total


def write_new(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != data:
            raise ParseError(f"Refusing to overwrite existing output: {path}")
        return
    temporary = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def source_fingerprint(root):
    hashes = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ParseError(f"Symlink in input corpus: {path}")
        if path.is_file():
            hashes[path.relative_to(root).as_posix()] = digest(path.read_bytes())
    return digest(encoded(hashes)), len(hashes)


def selection(corpus, paper=None, version=None, limit_versions=None, selected_versions=None):
    selected = []
    for directory in sorted(corpus.iterdir()):
        if not directory.is_dir():
            continue
        manifest_path = directory / "manifest.json"
        if not manifest_path.is_file():
            raise ParseError(f"Missing M1 manifest: {directory.name}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        metadata = json.loads((directory / "metadata.json").read_text(encoding="utf-8"))
        aid, owner = manifest["arxiv_id"], manifest["mssv"]
        if (metadata.get("arxiv_id") != aid or metadata.get("mssv") != owner
                or manifest.get("contract_version") != 2 or metadata.get("contract_version") != 2):
            raise ParseError(f"Input metadata/manifest identity mismatch: {directory.name}")
        if paper is not None and aid != paper:
            continue
        versions = manifest.get("versions")
        if not isinstance(versions, dict):
            raise ParseError(f"Invalid M1 versions: {aid}")
        for name, record in sorted(versions.items(), key=lambda x: int(x[0][1:]) if re.fullmatch(r"v[1-9]\d*", x[0]) else -1):
            if not re.fullmatch(r"v[1-9]\d*", name) or not isinstance(record, dict):
                raise ParseError(f"Invalid M1 version record: {aid}")
            if version is not None and name != version:
                continue
            selected.append((aid, owner, int(name[1:]), directory, record))
    if selected_versions is not None:
        if paper is not None or version is not None or limit_versions is not None:
            raise ParseError("--selection cannot be combined with other selection flags")
        if not isinstance(selected_versions, list) or not selected_versions:
            raise ParseError("Selection must be a nonempty list")
        requested = []
        for item in selected_versions:
            if not isinstance(item, dict) or set(item) != {"arxiv_id", "version"}:
                raise ParseError("Each selection item needs arxiv_id and version")
            aid, ver = item["arxiv_id"], item["version"]
            if not isinstance(aid, str) or not isinstance(ver, str) or not re.fullmatch(r"v[1-9]\d*", ver):
                raise ParseError("Invalid selection ID/version")
            requested.append((aid, int(ver[1:])))
        if len(set(requested)) != len(requested):
            raise ParseError("Duplicate requested ID/version")
        available = {(a, ver): row for row in selected for a, _, ver, _, _ in [row]}
        if any(key not in available for key in requested):
            raise ParseError("Requested ID/version is absent from M1 manifest")
        selected = [available[key] for key in requested]
        # One canonical order for run identity, publication aggregation and audit.
        selected.sort(key=lambda row: (row[0], row[2]))
    if limit_versions is not None:
        selected = selected[:limit_versions]
    identities = [(a, v) for a, _, v, _, _ in selected]
    if len(identities) != len(set(identities)):
        raise ParseError("Duplicate arXiv ID/version in corpus selection")
    if not selected:
        raise ParseError("No matching versions; check --paper / --version")
    return selected


def no_tex_bbl_source(directory, version, record):
    """Thư mục BBL đã kiểm checksum của phiên bản M1 ``no_tex_source``, hoặc ``None``.

    Chỉ nhận khi M1 ghi đúng các tệp ``.bbl`` trong ``files``/``file_checksums``
    và đĩa khớp từng byte; sai lệch là lỗi đầu vào, không bỏ qua im lặng.
    """
    root = directory / f"v{version}"
    files, checksums = record.get("files"), record.get("file_checksums")
    if not files:
        return None
    if (not root.is_dir() or not isinstance(files, list) or not isinstance(checksums, dict)
            or set(files) != set(checksums)
            or not all(isinstance(name, str) and name.lower().endswith(".bbl") for name in files)):
        raise ParseError("M1 no_tex_source has inconsistent retained-file evidence")
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if actual != set(files):
        raise ParseError("M1 files differ from manifest")
    for name in files:
        path = safe_path(root, name)
        if not path.is_file() or digest(path.read_bytes()) != checksums[name]:
            raise ParseError(f"M1 source checksum mismatch: {name}")
    return root


def inspect_source(directory, version, record):
    root = directory / f"v{version}"
    status = record.get("status")
    if status == "no_tex_source":
        if root.exists() and list(root.rglob("*.tex")):
            raise ParseError("M1 no_tex_source conflicts with TeX on disk")
        return "empty_no_tex"
    if status != "success":
        return "source_unavailable"
    if not root.is_dir():
        raise ParseError("M1 success has no version directory")
    checksums, files = record.get("file_checksums"), record.get("files")
    if not isinstance(checksums, dict) or not checksums or not isinstance(files, list) or set(checksums) != set(files):
        raise ParseError("Missing/inconsistent M1 source checksum evidence")
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if actual != set(files):
        raise ParseError("M1 files differ from manifest")
    for name in files:
        path = safe_path(root, name)
        if not path.is_file() or digest(path.read_bytes()) != checksums[name]:
            raise ParseError(f"M1 source checksum mismatch: {name}")
    if not list(root.rglob("*.tex")):
        raise ParseError("M1 success has no TeX")
    return "ready"


def validate_tables(tables):
    for name, columns in TABLE_COLUMNS.items():
        for row in tables[name]:
            if set(row) != set(columns):
                raise ParseError(f"Wrong official columns in {name}")
            if not isinstance(row["arxiv_id"], str) or not row["arxiv_id"]:
                raise ParseError("Invalid output paper identity")
    nodes = {r["element_id"]: r for r in tables["elements"]}
    if len(nodes) != len(tables["elements"]):
        raise ParseError("Duplicate element IDs")
    seen = set()
    parents = {}
    for edge in tables["hierarchy"]:
        if type(edge["version"]) is not int or edge["version"] <= 0:
            raise ParseError("Invalid hierarchy version")
        for key in ("element_id", "parent_id"):
            if edge[key] not in nodes or nodes[edge[key]]["arxiv_id"] != edge["arxiv_id"]:
                raise ParseError("Dangling/cross-publication hierarchy edge")
        key = (edge["arxiv_id"], edge["version"], edge["element_id"])
        if key in seen:
            raise ParseError("Duplicate/multiple-parent edge")
        seen.add(key)
        parents[key] = edge["parent_id"]
    for aid, version, node in parents:
        visiting = set()
        while (aid, version, node) in parents:
            if node in visiting:
                raise ParseError("Hierarchy cycle")
            visiting.add(node)
            node = parents[aid, version, node]
        if nodes[node]["kind"] != "document":
            raise ParseError("Hierarchy does not reach a document root")
    keys = [(r["arxiv_id"], r["citation_key"]) for r in tables["bibtex"]]
    if len(set(keys)) != len(keys):
        raise ParseError("Duplicate citation keys")
    for row in tables["bibtex"]:
        if row["authors"] is not None and (not isinstance(row["authors"], list)
                or not all(isinstance(a, str) for a in row["authors"])):
            raise ParseError("Invalid BibTeX authors")
        if row["year"] is not None and type(row["year"]) is not int:
            raise ParseError("Invalid BibTeX year")


def export_parquet(root, tables):
    # Explicit flat schemas also work for empty tables and all-null columns.
    import pyarrow as pa
    import pyarrow.parquet as pq
    string, dictionary = pa.string(), pa.dictionary(pa.int32(), pa.string())
    schemas = {
        "elements": pa.schema([pa.field("element_id", string, False), pa.field("arxiv_id", string, False),
                               pa.field("kind", dictionary, False), pa.field("content", string)]),
        "hierarchy": pa.schema([pa.field("arxiv_id", string, False), pa.field("version", pa.int64(), False),
                                pa.field("element_id", string, False), pa.field("parent_id", string, False)]),
        "bibtex": pa.schema([pa.field("arxiv_id", string, False), pa.field("citation_key", string, False),
                             pa.field("entry_type", dictionary, False), pa.field("title", string),
                             pa.field("authors", pa.list_(string)), pa.field("year", pa.int64()),
                             pa.field("doi", string), pa.field("journal", string), pa.field("url", string)]),
    }
    checksums = {}
    for name in TABLE_COLUMNS:
        target = root / "data" / name / "part-00000.parquet"
        table = pa.Table.from_pylist(tables[name], schema=schemas[name])
        if target.exists():
            if pq.read_table(target).to_pylist() != tables[name] or pq.read_schema(target) != schemas[name]:
                raise ParseError(f"Existing Parquet differs from verified rows: {name}")
        else:
            buffer = pa.BufferOutputStream()
            pq.write_table(table, buffer, compression="zstd")
            write_new(target, buffer.getvalue().to_pybytes())
        checksums[target.relative_to(root).as_posix()] = digest(target.read_bytes())
    return checksums


def _render_bbl_conversion_notes_csv(version_records):
    columns = NOTE_COLUMNS
    rows = {}
    for rec in version_records:
        note = rec.get("bbl_conversion_note")
        if note is None:
            continue
        key = (str(note["arxiv_id"]), int(note["version"]))
        if key in rows:
            raise ParseError(f"Duplicate Group A BBL note for {key[0]} v{key[1]}")
        rows[key] = {col: note.get(col, "") for col in columns}
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n", extrasaction="raise")
    writer.writeheader()
    for key in sorted(rows):
        writer.writerow(rows[key])
    return buffer.getvalue().encode("utf-8")


def run(corpus, output, *, paper=None, version=None, limit_versions=None, selected_versions=None, parse_timeout_seconds=PARSE_TIMEOUT_SECONDS, bbl_artifacts=None,
        tolerant=False):
    if (isinstance(parse_timeout_seconds, bool) or not isinstance(parse_timeout_seconds, (int, float))
            or not math.isfinite(parse_timeout_seconds) or parse_timeout_seconds <= 0):
        raise ParseError("parse_timeout_seconds must be finite and positive")
    started = time.perf_counter()
    started_at = datetime.now(timezone.utc).isoformat()
    corpus, output = Path(corpus).resolve(), Path(output).resolve()
    code_root = Path(__file__).resolve().parents[2]
    if (output.is_relative_to(corpus) or corpus.is_relative_to(output)
            or output.is_relative_to(code_root)):
        raise ParseError("Output must be outside corpus and code worktree")
    # Also protect the main repository containing an ignored input corpus.
    for parent in corpus.parents:
        if (parent / ".git").exists() and output.is_relative_to(parent):
            raise ParseError("Output must be outside the source Git repository")
    if version is not None and not re.fullmatch(r"v[1-9]\d*", version):
        raise ParseError("--version must be v1, v2, ...")
    if limit_versions is not None and (type(limit_versions) is not int or limit_versions <= 0):
        raise ParseError("--limit-versions must be positive")
    cohort = selection(corpus, paper, version, limit_versions, selected_versions)
    # The fingerprint is the reproducibility anchor of a run, so every run pays for it:
    # recording "dev-skip" would make a measurement impossible to certify afterwards.
    before, file_count = source_fingerprint(corpus)
    code_hash = parser_fingerprint()
    with ExitStack() as stack:
        staged_artifact_root = None
        artifact_fp = None
        if bbl_artifacts is not None:
            raw_items = [bbl_artifacts] if isinstance(bbl_artifacts, (str, Path)) else list(bbl_artifacts)
            for item in raw_items:
                item_path = Path(item).resolve()
                if output.is_relative_to(item_path) or item_path.is_relative_to(output):
                    raise ParseError("Output must be outside BBL artifacts")
            stage_dir = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="m2-bbl-stage-")))
            staged_artifact_root, artifact_fp = stage_bbl_artifacts(bbl_artifacts, stage_dir)
        definition = dict(input_fingerprint=before, parser_fingerprint=code_hash,
                          selection=[(a, owner, v) for a, owner, v, _, _ in cohort],
                          parse_timeout_seconds=parse_timeout_seconds)
        if artifact_fp is not None:
            definition["bbl_artifacts_fingerprint"] = artifact_fp
        if tolerant:
            # ADR-003 output differs from strict output: never share a run/checkpoint.
            definition["unverified_constructs_policy"] = "adr-003-v1"
        run_root = output / ("run-" + digest(encoded(definition))[:16])
        run_root.mkdir(parents=True, exist_ok=True)
        lock = run_root / ".writer.lock"
        try:
            fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as exc:
            raise ParseError("M2 writer lock exists; review previous interrupted run before retry") from exc
        os.close(fd)
        try:
            write_new(run_root / "definition.json", encoded(definition))
            grouped = {}
            for row in cohort:
                grouped.setdefault(row[0], []).append(row)
            all_tables = {name: [] for name in TABLE_COLUMNS}
            version_records, cached = [], 0
            for aid, selected in grouped.items():
                result_path = run_root / "papers" / selected[0][3].name / "result.json"
                if result_path.exists():
                    envelope = json.loads(result_path.read_text(encoding="utf-8"))
                    result = envelope["payload"]
                    if digest(encoded(result)) != envelope["sha256"]:
                        raise ParseError(f"Corrupt M2 paper checkpoint: {aid}")
                    cached += 1
                else:
                    ready, no_tex_bbl, records = [], [], []
                    for _, owner, ver, directory, source_record in selected:
                        record = dict(arxiv_id=aid, mssv=owner, version=ver,
                                      m1_source_status=source_record.get("status"), status=None, error=None)
                        try:
                            record["status"] = inspect_source(directory, ver, source_record)
                            if record["status"] == "ready":
                                ready.append((ver, directory / f"v{ver}"))
                            elif record["status"] == "empty_no_tex":
                                bbl_root = no_tex_bbl_source(directory, ver, source_record)
                                if bbl_root is not None:
                                    no_tex_bbl.append((ver, bbl_root))
                        except (ParseError, OSError) as exc:
                            record.update(status="input_error", error=str(exc))
                            group_a = inspect_group_a(directory / f"v{ver}", aid, ver, artifact_root=staged_artifact_root)
                            if group_a["is_group_a"]:
                                record["bbl_conversion_note"] = dict(
                                    arxiv_id=aid, version=ver,
                                    bbl_path=group_a["summary_path"], bbl_sha256=group_a["summary_sha256"],
                                    source_layout=group_a["source_layout"], status="not_converted",
                                    entries=0, reason=record["error"],
                                )
                        records.append(record)
                    result = parse_versions(
                        aid, ready,
                        version_executor=VersionExecutor(parse_timeout_seconds),
                        bbl_fallback=True,
                        artifact_root=staged_artifact_root,
                        tolerant=tolerant,
                        no_tex_bbl_sources=no_tex_bbl,
                    )
                    by_version = {r["version"]: r for r in result.pop("versions")}
                    for rec in records:
                        if rec["version"] in by_version:
                            rec.update(by_version[rec["version"]])
                    result["versions"] = records
                    validate_tables(result)
                    checkpoint = encoded(dict(payload=result, sha256=digest(encoded(result))))
                    if any(record.get("retryable") for record in result["versions"]):
                        # Preserve good tables from this attempt, but never freeze a
                        # temporary timeout into the immutable completed-paper cache.
                        write_new(result_path.parent / "partial" / (uuid.uuid4().hex + ".json"), checkpoint)
                    else:
                        write_new(result_path, checkpoint)
                validate_tables(result)
                for table in TABLE_COLUMNS:
                    all_tables[table].extend(result[table])
                version_records.extend(result["versions"])
            validate_tables(all_tables)
            retryable = any(record.get("retryable") for record in version_records)
            publication_root = run_root / "partial_attempts" / uuid.uuid4().hex if retryable else run_root
            checksums = export_parquet(publication_root, all_tables)
            write_new(publication_root / "output_checksums.json", encoded(checksums))
            notes_path = publication_root / "bbl_conversion_notes.csv"
            write_new(notes_path, _render_bbl_conversion_notes_csv(version_records))
            after, _ = source_fingerprint(corpus)
            if after != before:
                raise ParseError("Input changed during M2 run; results must not be certified")
            provenance = dict(python=platform.python_version(), platform=platform.platform(),
                              measurement_environment=measurement_environment(),
                              corpus_root=str(corpus), input_files=file_count,
                              input_fingerprint=before, parser_fingerprint=code_hash)
            try:
                git = ["git", "-c", "safe.directory=" + code_root.as_posix(), "-C", str(code_root)]
                provenance["git_commit"] = subprocess.check_output(git + ["rev-parse", "HEAD"], text=True).strip()
                provenance["git_dirty"] = bool(subprocess.check_output(git + ["status", "--porcelain"], text=True).strip())
            except (OSError, subprocess.SubprocessError):
                provenance.update(git_commit=None, git_dirty=None)
            statuses = Counter(r["status"] for r in version_records)
            origins = Counter(r.get("error_origin") for r in version_records if r["status"] == "parse_error")
            peak_rss = peak_rss_kib_linux()
            size_bytes = output_bytes(publication_root)
            wall_seconds = time.perf_counter() - started
            # parse_versions records element_count per successful version, so the
            # before/after deduplication figures come from evidence, not estimation.
            elements_before = sum(r.get("element_count") or 0 for r in version_records)
            elements_after = len(all_tables["elements"])
            # bibliography_count = entries a version contributes before cross-version unify.
            bibliography_before = sum(r.get("bibliography_count") or 0 for r in version_records)
            bibliography_after = len(all_tables["bibtex"])
            attempt = dict(started_at=started_at, ended_at=datetime.now(timezone.utc).isoformat(),
                           wall_seconds=wall_seconds,
                           avg_seconds_per_publication=wall_seconds / len(grouped),
                           timing_scope="read/fingerprint input, parse, validate, write and reread Parquet; cached reruns recorded separately; resource reads included; attempt/summary writes excluded",
                           papers=len(grouped), versions=len(version_records), statuses=dict(statuses),
                           error_origins=dict(origins),
                           cached_papers=cached, tables={n: len(rows) for n, rows in all_tables.items()},
                           dedup=dict(elements_before_dedup=elements_before,
                                      elements_after_dedup=elements_after,
                                      elements_removed=elements_before - elements_after,
                                      element_removal_ratio=((elements_before - elements_after) / elements_before
                                                             if elements_before else None),
                                      bibliography_before_dedup=bibliography_before,
                                      bibliography_after_dedup=bibliography_after,
                                      bibliography_removal_ratio=((bibliography_before - bibliography_after) / bibliography_before
                                                                  if bibliography_before else None)),
                           peak_rss_kib_linux=peak_rss,
                           peak_rss_scope="current_process_lifetime_excludes_children",
                           output_bytes=size_bytes,
                           output_bytes_scope="current_publication_directory_excludes_attempts_summaries_partial_history",
                           publication_root=str(publication_root), retryable=retryable,
                           bbl_conversion_notes_path=str(notes_path),
                           all_versions_processed=all(r["status"] in {"success", "empty_no_tex"} for r in version_records),
                           versions_detail=version_records, provenance=provenance, run_root=str(run_root))
            attempt_id = uuid.uuid4().hex
            write_new(run_root / "attempts" / (attempt_id + ".json"), encoded(attempt))
            # The full attempt carries per-version bibliography evidence, which reaches
            # hundreds of megabytes on a corpus-wide run. The report only needs the
            # counters and the per-version outcome, so record that separately.
            compact = {key: value for key, value in attempt.items() if key != "versions_detail"}
            compact["versions_detail"] = [
                {k: record[k] for k in ("arxiv_id", "version", "status", "error", "error_origin", "retryable", "element_count",
                                        "m1_source_status", "bibliography_status", "body_parse_error",
                                        "bibliography_sources", "bbl_provenance") if k in record}
                for record in version_records
            ]
            write_new(run_root / "summaries" / (attempt_id + ".json"), encoded(compact))
            return attempt
        finally:
            lock.unlink()
