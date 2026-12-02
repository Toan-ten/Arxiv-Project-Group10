"""Hỗ trợ intent, đo tài nguyên và tổng hợp bằng chứng cohort.

run_benchmark dùng chung cho production và API thư viện: chuẩn bị, đo quanh
attempt và xử lý bài, rồi chốt báo cáo. Mỗi corpus chỉ có một writer.
"""
from collections.abc import Iterable
import copy
from dataclasses import dataclass
import hashlib
import json
import math
import os
import platform
from pathlib import Path
import re
from typing import Callable
from uuid import uuid4

from src.m1.arxiv import client as arxiv_client
from src.m1.runtime import batch
from src.m1.runtime import benchmark
from src.m1.runtime import paper_pipeline as pipeline
from src.m1.runtime import http_metrics
from src.m1.runtime.resources import sampling_config, timing_summary
from src.m1.storage.contract import StorageError, TERMINAL, DISCOVERY_STATES, SOURCE_ERRORS, _atomic_json
from src.m1.storage.corpus import CorpusStorage


class BenchmarkError(ValueError):
    """Invalid experiment, batch definition, or report destination."""


class _ExecutionFailed(RuntimeError):
    """Sanitized signal to the foundation; original exceptions stay in memory."""


def _require(condition):
    if not condition:
        raise BenchmarkError("Invalid benchmark input or evidence")


def _identifier(value):
    _require(isinstance(value, str)
             and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value) is not None
             and value.upper() not in {"CON", "PRN", "AUX", "NUL"} |
             {f"{prefix}{n}" for prefix in ("COM", "LPT") for n in range(1, 10)})
    return value


def _number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _fingerprint(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _definition(pairs, corpus, max_ids, versions, timeout, max_attempts, user_agent,
                revision_history=False, discovery_batch_size=1, force_discovery_refresh=False):
    _require(type(max_ids) is int and max_ids > 0)
    _require(type(revision_history) is bool)
    _require(type(discovery_batch_size) is int and 1 <= discovery_batch_size <= 20)
    _require(type(force_discovery_refresh) is bool)
    chosen = pipeline._version_selection(versions)
    validated = pipeline._inputs(pairs, CorpusStorage(corpus), timeout, max_attempts, user_agent)
    _require(bool(validated))
    return batch._make_definition(
        validated, corpus, max_ids, chosen, timeout, max_attempts,
        user_agent, revision_history, discovery_batch_size, force_discovery_refresh,
    )


def _locations(corpus_root, log_root, batch_id):
    _identifier(batch_id)
    corpus, logs = batch._safe(corpus_root), batch._safe(log_root)
    _require(not (corpus.is_relative_to(logs) or logs.is_relative_to(corpus)))
    return corpus, logs, batch._safe(logs / batch_id)


def _load_evidence(directory, batch_id, corpus):
    value = batch._read(directory / "batch.json")
    _require(value.get("schema_version") == 1 and value.get("batch_id") == batch_id)
    definition = copy.deepcopy(value["definition"])
    _require(isinstance(definition, dict))
    # Pha arXiv không còn gọi S2: batch cũ có cấu hình S2 không được tiếp tục.
    _require("s2" not in definition and "s2_config" not in definition)
    expected = _definition(
        definition["input_pairs"], corpus, definition["max_ids"],
        definition["versions"], definition["timeout"], definition["max_attempts"],
        definition["user_agent"], definition.get("revision_history", False),
        definition.get("discovery_batch_size", 1),
        definition.get("force_discovery_refresh", False),
    )
    _require(definition == expected)
    history = batch._history(batch._safe(directory / "attempts"), batch_id, definition["selection"])
    _require(bool(history))
    for attempt in history:
        _require(_number(attempt["wall_seconds"]))
        _require(type(attempt["stopped"]) is bool)
        _require((attempt["status"] == "stopped") <= attempt["stopped"])
        for row in attempt["papers"]:
            _require(row["wall_seconds"] is None or _number(row["wall_seconds"]))
            if row["state"] == "processed":
                _require(_number(row["wall_seconds"]))
            result = row["result"]
            if result is None:
                continue
            _require(result.get("mssv") == row["mssv"]
                     and result.get("arxiv_id") == row["arxiv_id"])
            discovery, sources = result["discovery"], result["source"]
            _require(isinstance(discovery, dict) and isinstance(sources, dict))
            _require(discovery["action"] in {"not_attempted", "queried", "cached"})
            _require(discovery.get("status") is None
                     or isinstance(discovery["status"], str) and discovery["status"] in DISCOVERY_STATES)
            _require(isinstance(result["errors"], list) and isinstance(result["blocked"], dict))
            for name, source in sources.items():
                _require(re.fullmatch(r"v[1-9][0-9]*", name) is not None
                         and isinstance(source, dict))
                _require(source["action"] in {
                    "pending", "in_progress", "downloaded", "skipped", "failed", "blocked",
                })
                _require(source.get("status") is None
                         or isinstance(source["status"], str))
            for error in result["errors"]:
                _require(error.get("version") is None or isinstance(error["version"], str)
                         and re.fullmatch(r"v[1-9][0-9]*", error["version"]) is not None)
                _require(isinstance(error, dict) and isinstance(error.get("stage"), str)
                         and isinstance(error.get("type"), str))
    return definition, history


def _load(directory, batch_id, corpus):
    try:
        return _load_evidence(directory, batch_id, corpus)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise BenchmarkError("Missing or invalid batch definition/history") from None


def _stop_reason(attempt):
    reason = attempt.get("stop_reason")
    if not isinstance(reason, dict):
        return None
    return dict(
        type="http_policy" if reason.get("type") == "http_policy" else "unclassified",
        stage=reason.get("stage") if reason.get("stage") in (
            "source", "discovery", "revision_history") else None,
        http_status=reason.get("http_status") if reason.get("http_status") in (403, 429) else None,
        arxiv_id=reason.get("arxiv_id") if any(
            row["arxiv_id"] == reason.get("arxiv_id") for row in attempt["papers"]) else None,
        version=reason.get("version") if isinstance(reason.get("version"), str)
        and re.fullmatch(r"v[1-9][0-9]*", reason["version"]) else None,
    )


def _history_summary(history):
    attempts, errors = [], []
    operations = dict(discovery_queried=0, discovery_cached=0,
                      source_downloaded=0, source_skipped=0, source_failed=0)
    for attempt in history:
        attempts.append({key: attempt[key] for key in (
            "attempt_id", "run_id", "attempt_number", "status",
            "started_at", "ended_at", "wall_seconds",
        )})
        attempts[-1].update(stop_reason=_stop_reason(attempt),
                            environment_provenance=None, resource_measurements=None,
                            timing_metrics=timing_summary([attempt]))
        for row in attempt["papers"]:
            result = row["result"]
            if result is None:
                continue
            # Chỉ bản chụp cuối của bài báo mới được tính thao tác; bản chụp đang xử lý
            # không chứng minh được lượt tải đã hoàn tất.
            if row["state"] == "processed":
                action = result["discovery"]["action"]
                if action in {"queried", "cached"}:
                    operations["discovery_" + action] += 1
                for source in result["source"].values():
                    action = source["action"]
                    if action in {"downloaded", "skipped", "failed"}:
                        operations["source_" + action] += 1
            for error in result["errors"]:
                errors.append(dict(
                    attempt_id=attempt["attempt_id"], arxiv_id=row["arxiv_id"],
                    mssv=row["mssv"],
                    stage=error["stage"] if error["stage"] in {
                        "source", "discovery", "storage", "checkpoint", "pipeline",
                        "revision_history",
                    } else "unclassified",
                    type=error["type"] if error["type"] in SOURCE_ERRORS | DISCOVERY_STATES | {
                        "needs_verification", "not_discovered", "StorageError", "IntegrityError",
                        "OSError", "RuntimeError", "ValueError", "PipelineStopped",
                    } else "unclassified",
                    version=error.get("version"),
                ))  # Cố ý loại thông báo tự do và traceback.
        if attempt.get("error"):
            errors.append(dict(attempt_id=attempt["attempt_id"], stage="batch",
                               type="execution_exception"))
    paper_times = []
    for row in history[0]["papers"]:
        durations = [a["papers"][row["index"]]["wall_seconds"] for a in history]
        paper_times.append(dict(
            mssv=row["mssv"], arxiv_id=row["arxiv_id"],
            logged_wall_seconds=sum(d for d in durations if d is not None),
            missing_intervals=sum(d is None for d in durations),
        ))
    return dict(
        timings=timing_summary(history),
        attempts=attempts, error_history=errors, operations=operations,
        operations_scope="final processed-paper snapshots; not HTTP request counts",
        logged_attempt_wall_seconds=sum(a["wall_seconds"] for a in history),
        wall_scope="sum of Batch persisted perf_counter intervals; excludes session gaps and final log writes",
        wall_status="lower_bound" if any(a["status"] == "running" for a in history) else "logged_intervals",
        paper_wall_seconds=paper_times,
        **http_metrics.summarize(history),
        downloaded_bytes=None, downloaded_bytes_status="not_collected",
    )


def _paper(store, pair, batch_id, known_runs):
    mssv, identifier = pair
    manifest = store.read_manifest(*pair)
    metadata, references = store.read_metadata(*pair), store.read_references(*pair)
    # _sync xác minh các phụ thuộc nhưng không ghi dữ liệu. So sánh bản trong bộ nhớ
    # để từ chối lần ghi nhiều JSON chưa đầy đủ thay vì tự sửa chúng.
    synced = copy.deepcopy(manifest)
    store._sync(synced, metadata, references)
    _require(synced == manifest)
    provenance = metadata["provenance"]["arxiv"]
    if manifest["discovery_status"] in {"found", "not_found"}:
        _require(isinstance(provenance, dict)
                 and provenance["snapshot"]["status"] == manifest["discovery_status"])
    versions = []
    for name, record in manifest["versions"].items():
        if record["run_id"] and record["run_id"].startswith(batch_id + "-"):
            _require(record["run_id"] in known_runs)
        valid = False
        if record["status"] in TERMINAL:
            valid = store.should_skip_version(*pair, name)
            _require(valid)
        else:
            # Thư mục mã nguồn đang chờ hoặc báo lỗi không phải bằng chứng thành công.
            _require(not store._safe(store.paper_path(*pair) / name).exists())
        versions.append(dict(
            version=name, status=record["status"], verified=valid,
            files=len(record["files"]) if valid else None,
            kept_bytes=record["kept_bytes"] if valid else None,
            archive_bytes=record["archive_bytes"] if valid else None,
            extracted_bytes=record.get("extracted_bytes") if valid else None,
        ))
    if manifest["run_id"] and manifest["run_id"].startswith(batch_id + "-"):
        _require(manifest["run_id"] in known_runs)
    complete = (
        manifest["discovery_status"] == "found"
        and manifest["version_status"] == "resolved" and bool(versions)
        and all(v["verified"] for v in versions)
        and metadata["status"] == references["status"] == "complete"
    )
    # Bài báo được khai báo hoàn tất phải đáp ứng mọi điều kiện hợp đồng, không chỉ
    # có một phiên bản mã nguồn tải thành công.
    if manifest["status"] in {"complete", "complete_with_no_tex", "complete_with_withdrawn"}:
        _require(complete)
        expected = "complete_with_withdrawn" if any(
            v["status"] == "withdrawn_version" for v in versions) else (
            "complete_with_no_tex" if any(
            v["status"] == "no_tex_source" for v in versions) else "complete")
        _require(manifest["status"] == expected)
    return dict(
        mssv=mssv, arxiv_id=identifier, checkpoint_status="verified",
        paper_status=manifest["status"], discovery_status=manifest["discovery_status"],
        version_status=manifest["version_status"], versions=versions,
        references_status=references["status"],
        reference_items=len(references["items"]) if references["status"] == "complete" else None,
        publication_complete=complete and manifest["status"] in {"complete", "complete_with_no_tex", "complete_with_withdrawn"},
    )


def _valid_resources(value):
    """Validate v2 numeric invariants before including a persisted measurement."""
    _require(isinstance(value, dict) and value["schema_version"] == 2
             and _number(value["wall_seconds"]))
    series_names = ["ram", "disk"]
    if "system_ram" in value:
        series_names.append("system_ram")
    for key in series_names:
        series = value[key]
        _require(isinstance(series, dict) and series["unit"] == "bytes")
        count = series["sample_count"]
        _require(type(count) is int and count >= 0)
        _require(series["status"] in {"collected", "partial", "not_collected"})
        if count:
            _require(series["status"] != "not_collected")
            _require(all(_number(series[f]) for f in (
                "sum_sample_bytes", "initial_bytes", "final_bytes", "sampled_peak_bytes",
            )))
            _require(series["sampled_peak_bytes"] >= max(series["initial_bytes"], series["final_bytes"])
                     and series["sampled_peak_bytes"] <= series["sum_sample_bytes"]
                     <= series["sampled_peak_bytes"] * count)
            if key in {"ram", "system_ram"}:
                _require(_number(series["average_bytes"])
                         and math.isclose(series["average_bytes"], series["sum_sample_bytes"] / count))
        else:
            _require(series["status"] == "not_collected")
            _require(all(series[f] is None for f in (
                "sum_sample_bytes", "sampled_peak_bytes", "initial_bytes", "final_bytes",
            )))
            if key in {"ram", "system_ram"}:
                _require(series["average_bytes"] is None)
    disk = value["disk"]
    _require(disk["final_corpus_bytes"] is None or _number(disk["final_corpus_bytes"]))
    _require(isinstance(disk["roots"], list) and bool(disk["roots"])
             and all(isinstance(p, str) for p in disk["roots"]))
    root_samples = None
    if "root_samples" in disk:
        raw_samples = disk["root_samples"]
        _require(isinstance(raw_samples, dict)
                 and set(raw_samples) == set(disk["roots"]))
        root_samples = {}
        # Tuple, không phải set: thứ tự khóa trong report phải tất định
        # (set chuỗi đổi thứ tự theo PYTHONHASHSEED giữa các tiến trình).
        keys = (
            "latest_status", "latest_bytes", "latest_error_type",
            "final_status", "final_bytes", "final_error_type",
        )
        for root in disk["roots"]:
            item = raw_samples[root]
            _require(isinstance(item, dict) and set(keys) <= item.keys())
            _require(item["latest_status"] in {"not_collected", "failed", "collected"})
            _require(item["final_status"] in {
                "not_attempted", "not_collected", "failed", "collected",
            })
            for prefix in ("latest", "final"):
                status, size, error = (
                    item[f"{prefix}_status"], item[f"{prefix}_bytes"],
                    item[f"{prefix}_error_type"],
                )
                _require((type(size) is int and size >= 0)
                         if status == "collected" else size is None)
                _require(error is None or (
                    isinstance(error, str) and error.isidentifier() and len(error) <= 80
                ))
            root_samples[root] = {key: item[key] for key in keys}
        corpus_sample = root_samples[disk["corpus_root"]]
        if disk["final_corpus_bytes"] is not None:
            _require(corpus_sample["final_status"] == "collected"
                     and corpus_sample["final_bytes"] == disk["final_corpus_bytes"])
    for key in ("ram", "system_ram"):
        if key in value:
            _require(isinstance(value[key]["source"], str)
                     and isinstance(value[key]["scope"], str))
    _require(isinstance(value["sampling"], dict))
    # Không chuyển tiếp trường không xác định như thông tin xác thực từ sidecar đã bị sửa.
    result = {k: value[k] for k in ("schema_version", "wall_seconds", "sampling")}
    if "wall_scope" in value:
        result["wall_scope"] = value["wall_scope"]
    fields = {
        "status", "reason", "failure_reasons", "unit", "sample_count", "failed_sample_count",
        "sum_sample_bytes", "initial_bytes", "final_bytes", "sampled_peak_bytes",
        "average_bytes", "average_method", "first_sample_seconds", "last_sample_seconds",
        "source", "scope", "backend_version", "peak_method", "roots", "corpus_root", "final_corpus_bytes",
        "final_corpus_status",
    }
    for kind in ("ram", "disk"):
        result[kind] = {k: v for k, v in value[kind].items() if k in fields}
    if root_samples is not None:
        result["disk"]["root_samples"] = root_samples
    if "system_ram" in value:
        result["system_ram"] = {
            k: v for k, v in value["system_ram"].items() if k in fields
        }
    return result


def _measurement_summary(attempts, directory, fingerprint):
    observations, missing, invalid = [], [], []
    for attempt in attempts:
        path = directory / "measurements" / (attempt["attempt_id"] + ".json")
        if not path.exists():
            missing.append(attempt["attempt_id"])
            continue
        try:
            value = batch._read(path)
            _require(value["schema_version"] == 2
                     and value["batch_id"] == directory.name
                     and value["attempt_id"] == attempt["attempt_id"]
                     and value["run_id"] == attempt["run_id"]
                     and value["selection_fingerprint"] == fingerprint)
            resources = _valid_resources(value["resources"])
            observations.append(dict(
                attempt_id=attempt["attempt_id"], run_id=attempt["run_id"],
                resources=resources, environment={k: v for k, v in value["environment"].items()
                    if k in {"git_commit", "git_dirty", "python", "operating_system",
                             "cpu_count", "measurement_environment"}},
                report_path=value["report_path"],
            ))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            invalid.append(attempt["attempt_id"])
    complete = bool(attempts) and not missing and not invalid
    resources = [o["resources"] for o in observations]
    rams, disks = [r["ram"] for r in resources], [r["disk"] for r in resources]
    system_rams = [r.get("system_ram") for r in resources]
    ram_scopes = {(r["source"], r["scope"]) for r in rams}
    disk_scopes = {tuple(sorted(d["roots"])) for d in disks}
    system_ram_scopes = {
        (r["source"], r["scope"]) for r in system_rams
        if isinstance(r, dict) and isinstance(r.get("source"), str)
        and isinstance(r.get("scope"), str)
    }
    good_ram = complete and len(ram_scopes) == 1 and all(r["status"] == "collected" for r in rams)
    good_disk = complete and len(disk_scopes) == 1 and all(d["status"] == "collected" for d in disks)
    good_system_ram = (
        complete and len(system_rams) == len(resources) and len(system_ram_scopes) == 1
        and all(isinstance(r, dict) and r.get("status") == "collected" for r in system_rams)
    )
    samples = sum(r["sample_count"] for r in rams)
    system_ram_samples = sum(r["sample_count"] for r in system_rams if isinstance(r, dict))
    last = next((o["resources"] for o in observations
                 if o["attempt_id"] == attempts[-1]["attempt_id"]), None) if attempts else None
    return dict(
        status="collected" if complete and good_ram and good_disk else
               "partial" if observations else "not_collected",
        missing_attempt_ids=missing, invalid_attempt_ids=invalid,
        scope_mismatch=dict(ram=len(ram_scopes) > 1,
                            system_ram=len(system_ram_scopes) > 1,
                            disk=len(disk_scopes) > 1),
        attempts=observations, unit_bytes="bytes", unit_time="seconds",
        end_to_end_wall_seconds=sum(r["wall_seconds"] for r in resources) if complete else None,
        known_end_to_end_wall_seconds=sum(r["wall_seconds"] for r in resources),
        wall_scope="sum of measured callback intervals only; never calendar gaps or logged Batch time again",
        average_ram_bytes=sum(r["sum_sample_bytes"] or 0 for r in rams) / samples if good_ram and samples else None,
        average_ram_method="sample-count weighted mean across all valid per-attempt RSS observations",
        sampled_peak_ram_bytes=max((r["sampled_peak_bytes"] for r in rams), default=None) if good_ram else None,
        system_ram_status=("collected" if good_system_ram else
                           "partial" if any(isinstance(r, dict) and r.get("sample_count", 0)
                                            for r in system_rams) else "not_collected"),
        average_system_ram_bytes=(
            sum(r["sum_sample_bytes"] or 0 for r in system_rams) / system_ram_samples
            if good_system_ram and system_ram_samples else None
        ),
        average_system_ram_method=(
            "sample-count weighted mean across valid host-wide used-RAM observations"
        ),
        sampled_peak_system_ram_bytes=(
            max((r["sampled_peak_bytes"] for r in system_rams), default=None)
            if good_system_ram else None
        ),
        system_ram_scope=(next(iter(system_ram_scopes))[1]
                          if len(system_ram_scopes) == 1 else None),
        system_ram_source=(next(iter(system_ram_scopes))[0]
                           if len(system_ram_scopes) == 1 else None),
        sampled_peak_disk_bytes=max((d["sampled_peak_bytes"] for d in disks), default=None) if good_disk else None,
        final_corpus_bytes=last["disk"]["final_corpus_bytes"] if last else None,
        final_size_scope="last measured attempt's corpus snapshot; never a sum across attempts or a fresh audit size",
    )


def _bbl_artifact_versions_required(manifest):
    """Return terminal versions whose BBL policy requires external artifacts.

    With no artifact root, those versions cannot be verified. Only recognize a
    structurally plausible current policy here; malformed policies continue
    through normal validation and are reported as invalid evidence.
    """
    from src.m1.archive.bbl import BBL_POLICY_VERSION

    required = []
    for version, record in manifest.get("versions", {}).items():
        if not isinstance(record, dict) or record.get("status") not in TERMINAL:
            continue
        policy = record.get("bbl_policy")
        if (isinstance(policy, dict)
                and policy.get("policy_version") == BBL_POLICY_VERSION
                and policy.get("status") == "complete"
                and isinstance(policy.get("items"), list)
                and isinstance(policy.get("index_path"), str)
                and bool(policy["index_path"])):
            required.append(version)
    return required


def aggregate_batch(corpus_root, *, batch_id, log_root, bbl_artifact_root=None):
    """Read one batch's entire history and cohort Storage without any writes.

    Invalid/missing evidence yields issues and incomplete coverage, never repair.
    Time and operation histories are observations; final coverage is checksum-led.
    ``bbl_artifact_root`` must point to the external policy artifacts when any
    terminal source checkpoint references them. Without it, affected papers are
    reported as unverified rather than invalid.
    """
    corpus, logs, directory = _locations(corpus_root, log_root, batch_id)
    artifact_root = (Path(bbl_artifact_root).expanduser().resolve()
                     if bbl_artifact_root is not None else None)
    if artifact_root is not None:
        _require(not (artifact_root == corpus or artifact_root.is_relative_to(corpus)
                      or corpus.is_relative_to(artifact_root)))
    report = dict(
        schema_version=1, batch_id=batch_id, audited_at=batch._now(),
        corpus_root=str(corpus), log_root=str(logs), issues=[],
        configuration=None, history=None, benchmark_metrics=None,
        data_coverage=None, publication_complete=None,
        bbl_artifact_root=str(artifact_root) if artifact_root is not None else None,
    )
    try:
        definition, history = _load(directory, batch_id, corpus)
        report["history"] = _history_summary(history)
        report["benchmark_metrics"] = _measurement_summary(
            report["history"]["attempts"], directory, _fingerprint(definition["selection"]),
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        report["issues"].append(dict(scope="run_logs", code="missing_or_invalid_history"))
        report["status"] = "incomplete"
        return report
    selection = definition["selection"]
    report["configuration"] = {
        key: definition[key] for key in ("selection", "max_ids", "versions", "timeout", "max_attempts")
    }
    report["configuration"]["selection_fingerprint"] = _fingerprint(selection)
    report["configuration"]["user_agent"] = "not_recorded"
    store = CorpusStorage(corpus, bbl_artifact_root=artifact_root)
    papers = []
    runs = {a["run_id"] for a in history}
    persisted_ids = {
        row["arxiv_id"] for attempt in history for row in attempt["papers"]
        if row["result"] and (row["result"]["discovery"].get("status") is not None
                             or row["result"]["source"])
    }
    for pair in selection:
        if pair[1] not in persisted_ids and not store.paper_path(*pair).exists():
            papers.append(dict(mssv=pair[0], arxiv_id=pair[1], checkpoint_status="not_created"))
            continue
        if artifact_root is None:
            try:
                manifest = store.read_manifest(*pair)
                required_versions = _bbl_artifact_versions_required(manifest)
            except (OSError, StorageError, KeyError, TypeError, AttributeError):
                required_versions = []
            if required_versions:
                report["issues"].append(dict(
                    scope="checkpoint", code="bbl_artifact_root_unconfigured",
                    mssv=pair[0], arxiv_id=pair[1], versions=required_versions,
                ))
                papers.append(dict(
                    mssv=pair[0], arxiv_id=pair[1], checkpoint_status="unverified",
                    reason="bbl_artifact_root_unconfigured",
                    unverified_versions=required_versions,
                ))
                continue
        try:
            paper = _paper(store, pair, batch_id, runs)
        except (OSError, StorageError, BenchmarkError, KeyError, TypeError, AttributeError):
            report["issues"].append(dict(
                scope="checkpoint", code="missing_inconsistent_or_invalid_source",
                mssv=pair[0], arxiv_id=pair[1],
            ))
            paper = dict(mssv=pair[0], arxiv_id=pair[1], checkpoint_status="invalid")
        papers.append(paper)
    valid = [p for p in papers if p["checkpoint_status"] == "verified"]
    versions = [v for p in valid for v in p["versions"]]
    terminal = [v for v in versions if v["verified"]]
    selected = definition["versions"]
    def selected_ok(p):
        by_name = {v["version"]: v for v in p["versions"]}
        names = list(by_name) if selected is None else selected
        return (p["discovery_status"] == "found" and p["version_status"] == "resolved"
                and bool(names) and all(n in by_name and by_name[n]["verified"] for n in names))
    def all_ok(p):
        return (p["discovery_status"] == "found" and bool(p["versions"])
                and all(v["verified"] for v in p["versions"]))
    complete_count = sum(p["publication_complete"] for p in valid)
    found_sources = [p for p in valid if p["discovery_status"] == "found"]
    def logical_before(version):
        return 0 if version["status"] == "withdrawn_version" else version["extracted_bytes"]
    measured_sources = bool(found_sources) and len(valid) == len(papers) and all(
        all_ok(p) and all(logical_before(v) is not None and v["kept_bytes"] is not None
                          for v in p["versions"]) for p in found_sources
    )
    report["data_coverage"] = dict(
        cohort_papers=len(selection), verified_checkpoints=len(valid),
        invalid_checkpoints=sum(p["checkpoint_status"] == "invalid" for p in papers),
        unverified_checkpoints=sum(p["checkpoint_status"] == "unverified" for p in papers),
        not_created_checkpoints=sum(p["checkpoint_status"] == "not_created" for p in papers),
        found_papers=sum(p["discovery_status"] == "found" for p in valid),
        not_found_papers=sum(p["discovery_status"] == "not_found" for p in valid),
        papers_with_valid_tex=sum(any(v["status"] == "success" and v["verified"]
                                     for v in p["versions"]) for p in valid),
        known_versions=len(versions),
        valid_tex_versions=sum(v["status"] == "success" for v in terminal),
        no_tex_versions=sum(v["status"] == "no_tex_source" for v in terminal),
        version_statuses={s: sum(v["status"] == s for v in versions)
                          for s in sorted({v["status"] for v in versions})},
        selected_sources_terminal=not report["issues"] and len(valid) == len(selection) and all(selected_ok(p) for p in valid),
        all_version_sources_terminal=not report["issues"] and len(valid) == len(selection) and all(all_ok(p) for p in valid),
        verified_source_files=sum(v["files"] for v in terminal),
        verified_source_bytes=sum(v["kept_bytes"] for v in terminal),
        final_archive_payload_bytes=sum(v["archive_bytes"] for v in terminal
                                        if v["archive_bytes"] is not None),
        missing_archive_size_versions=sum(v["archive_bytes"] is None for v in terminal),
        logical_before_filter_bytes=sum(v["extracted_bytes"] for v in terminal
                                        if v["extracted_bytes"] is not None),
        logical_after_filter_bytes=sum(v["kept_bytes"] for v in terminal
                                       if v["extracted_bytes"] is not None),
        missing_logical_before_versions=sum(v["extracted_bytes"] is None for v in terminal),
        average_logical_before_bytes_per_paper=(
            sum(logical_before(v) for p in found_sources for v in p["versions"]) / len(found_sources)
            if measured_sources else None),
        average_logical_after_bytes_per_paper=(
            sum(v["kept_bytes"] for p in found_sources for v in p["versions"]) / len(found_sources)
            if measured_sources else None),
        logical_size_scope="uncompressed regular member bytes before filtering versus kept source bytes; "
                           "filtering removes non-source files in addition to figures",
        size_scope="current verified cohort source snapshot, counted once; not traffic or whole-root disk usage",
        reference_items=(sum(p["reference_items"] for p in valid)
                         if len(valid) == len(papers) and all(p["reference_items"] is not None for p in valid)
                         else None),
        references_complete_papers=sum(p["references_status"] == "complete" for p in valid),
        paper_statuses={s: sum(p["paper_status"] == s for p in valid)
                        for s in sorted({p["paper_status"] for p in valid})},
        unresolved_papers=sum(p["version_status"] == "needs_verification" for p in valid),
        papers=papers,
    )
    report["publication_complete"] = dict(
        papers=complete_count, cohort_papers=len(selection),
        all_complete=not report["issues"] and complete_count == len(selection),
    )
    report["status"] = "verified" if not report["issues"] else "incomplete"
    return report


def _environment():
    from src.m1.runtime.provenance import runtime_commit, runtime_dirty
    commit, dirty = runtime_commit(), runtime_dirty()
    return dict(
        git_commit=commit, git_dirty=dirty, python=platform.python_version(),
        operating_system=platform.platform(), cpu_count=os.cpu_count(),
        measurement_environment="not_collected",
    )


@dataclass
class MeasuredRun:
    """Đường dẫn và ý định đã kiểm tra, dùng để chốt báo cáo sau phép đo."""

    corpus: Path
    logs: Path
    directory: Path
    destination: Path
    intent: dict
    revision_history: bool


def prepare_run(
    pairs: Iterable[tuple[str, str]], corpus_root: str | Path, *,
    batch_id: str, max_ids: int, log_root: str | Path, report_root: str | Path,
    experiment_id: str | None = None, resume: bool = False,
    versions: Iterable[str] | None = None, timeout: float = 30.0,
    max_attempts: int = 1, user_agent: str = arxiv_client.USER_AGENT,
    sample_interval: float = 0.1, disk_interval: float = 30.0,
    disk_roots: Iterable[str | Path] | None = None,
    revision_history: bool | None = None,
    on_progress: Callable[[str, dict], None] | None = None,
    on_discovery_progress: Callable[[str, dict], None] | None = None,
    discovery_batch_size: int = 1, force_discovery_refresh: bool = False,
) -> MeasuredRun:
    """Kiểm bằng chứng và dành chỗ báo cáo trước khi bắt đầu đo."""
    corpus, logs, directory = _locations(corpus_root, log_root, batch_id)
    _require(revision_history is None or type(revision_history) is bool)
    _require(on_progress is None or callable(on_progress))
    _require(on_discovery_progress is None or callable(on_discovery_progress))
    _require(type(resume) is bool and _number(sample_interval) and sample_interval > 0)
    sampling = sampling_config(corpus, sample_interval, disk_interval, disk_roots)
    previous, existing = [], None
    if directory.exists():
        existing, previous = _load(directory, batch_id, corpus)
    if revision_history is None:
        revision_history = existing.get("revision_history", False) if existing else True
    definition = _definition(pairs, corpus, max_ids, versions, timeout, max_attempts,
                             user_agent, revision_history, discovery_batch_size,
                             force_discovery_refresh)
    if existing is not None:
        _require(resume and existing == definition)
    else:
        _require(not resume)
    reports = batch._safe(report_root)
    for other in (corpus, logs):
        _require(not (reports.is_relative_to(other) or other.is_relative_to(reports)))
    experiment_id = _identifier(uuid4().hex if experiment_id is None else experiment_id)
    destination = batch._safe(reports / experiment_id)
    try:
        destination.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        raise BenchmarkError("Experiment already exists; reports are never overwritten") from None
    started_at = batch._now()
    intent = dict(
        schema_version=1, experiment_id=experiment_id, batch_id=batch_id,
        started_at=started_at, environment=_environment(),
        metrics_version=2, measurement_configuration=sampling,
        configuration={k: definition[k] for k in (
            "selection", "max_ids", "versions", "timeout", "max_attempts",
        )},
        selection_fingerprint=_fingerprint(definition["selection"]),
        corpus_root=str(corpus), log_root=str(logs),
        report_path=str(destination / "report.json"),
        resources_path=str(destination / "resources.json"),
        previous_attempt_ids=[a["attempt_id"] for a in previous],
    )
    if "revision_history" in definition:
        intent["configuration"]["revision_history"] = definition["revision_history"]
    if "discovery_batch_size" in definition:
        intent["configuration"]["discovery_batch_size"] = definition["discovery_batch_size"]
    if "force_discovery_refresh" in definition:
        intent["configuration"]["force_discovery_refresh"] = True
    _atomic_json(destination / "intent.json", intent)
    return MeasuredRun(corpus, logs, directory, destination, intent, revision_history)


def finish_run(
    prepared: MeasuredRun, resources: dict | None,
    failure: list[BaseException], measured_failure: BaseException | None,
    *, bbl_artifact_dir: str | Path | None = None,
) -> dict:
    """Tổng hợp bằng chứng, ghi báo cáo rồi phát sinh lại lỗi gốc nếu có."""
    corpus, logs = prepared.corpus, prepared.logs
    directory, destination = prepared.directory, prepared.destination
    intent = prepared.intent
    batch_id = intent["batch_id"]
    if resources is not None and resources.get("ram_source") == "unavailable":
        resources = copy.deepcopy(resources)
        for field in ("initial_ram_mb", "final_ram_mb", "peak_ram_mb"):
            resources[field] = None
    audit = aggregate_batch(
        corpus, batch_id=batch_id, log_root=logs,
        bbl_artifact_root=bbl_artifact_dir,
    )
    history = audit["history"]
    old_ids = set(intent["previous_attempt_ids"])
    current = [a for a in history["attempts"] if a["attempt_id"] not in old_ids] if history else []
    batch_status = current[0]["status"] if len(current) == 1 and current[0]["status"] != "running" else None
    sidecar_issue, current_v2 = None, None
    if len(current) == 1 and resources is not None and "metrics_v2" in resources:
        try:
            sampled = _valid_resources(resources["metrics_v2"])
            current_v2 = sampled
            measurements = batch._safe(directory / "measurements")
            measurements.mkdir(exist_ok=True)
            path = batch._safe(measurements / (current[0]["attempt_id"] + ".json"))
            _require(not path.exists())
            _atomic_json(path, dict(
                schema_version=2, batch_id=batch_id,
                attempt_id=current[0]["attempt_id"], run_id=current[0]["run_id"],
                selection_fingerprint=intent["selection_fingerprint"],
                resources=sampled, environment=intent["environment"],
                report_path=intent["report_path"],
            ))
            audit["benchmark_metrics"] = _measurement_summary(
                history["attempts"], directory, intent["selection_fingerprint"],
            )
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            sidecar_issue = "measurement_not_persisted"
    metrics = audit.get("benchmark_metrics")
    timings = history["timings"] if history else None
    unavailable = dict(http_requests=None, http_errors=None)
    if not current_v2 or current_v2["ram"]["average_bytes"] is None:
        unavailable["average_ram_bytes"] = None
    if not current_v2 or current_v2["disk"]["sampled_peak_bytes"] is None:
        unavailable["peak_disk_bytes"] = None
    if not timings or timings["discovery_wall_seconds"] is None:
        unavailable["discovery_wall_seconds"] = None
    execution_status = "raised" if failure or measured_failure else "returned"
    report = dict(
        **intent, ended_at=batch._now(), execution_status=execution_status,
        execution_error="batch_exception" if failure else ("measurement_exception" if measured_failure else None),
        batch_status=batch_status,
        stop_reason=current[0]["stop_reason"] if len(current) == 1 else None,
        durable_batch_status=current[0]["status"] if len(current) == 1 else None,
        attempt_ids=[a["attempt_id"] for a in current],
        run_ids=[a["run_id"] for a in current],
        measurement_status="recorded" if resources is not None else "not_collected",
        resource_metrics=resources,
        benchmark_metrics=metrics, measurement_issue=sidecar_issue,
        timing_metrics=timings,
        foundation_status_semantics="execution only; never corpus or publication success",
        resource_scope="one invocation including pacing/retry; excludes adapter aggregation and session gaps",
        resource_size_scope="whole-root logical bytes, including non-cohort files; v2 strict scan, legacy reports may be best-effort",
        resource_units="foundation *_mb fields are MiB (1024**2 bytes); elapsed time is seconds",
        aggregation=audit,
        data_coverage=audit["data_coverage"],
        publication_complete=audit["publication_complete"],
        unavailable_metrics=unavailable,
    )
    if len(current) != 1:
        report["aggregation"]["issues"].append(dict(scope="attempt_link", code="missing_or_ambiguous_attempt"))
        report["aggregation"]["status"] = "incomplete"
        if report["data_coverage"]:
            report["data_coverage"]["selected_sources_terminal"] = False
            report["data_coverage"]["all_version_sources_terminal"] = False
            report["publication_complete"]["all_complete"] = False
    _atomic_json(destination / "report.json", report)
    if failure:
        raise failure[0]
    if measured_failure:
        raise measured_failure
    return report


def run_benchmark(
    pairs, corpus_root, *, batch_id, max_ids, log_root, report_root,
    experiment_id=None, resume=False, versions=None, timeout=30.0,
    max_attempts=1, user_agent=arxiv_client.USER_AGENT, sample_interval=0.1,
    disk_interval=30.0, disk_roots=None, revision_history=None,
    should_stop=None, on_progress: Callable[[str, dict], None] | None = None,
    on_discovery_progress: Callable[[str, dict], None] | None = None,
    bbl_artifact_dir=None, discovery_batch_size=1, force_discovery_refresh=False,
):
    """Measure one Batch invocation with the existing foundation, then audit.

    Reports are isolated in a newly reserved experiment directory. Exceptions
    produce a failed execution report then re-raise the original exception.
    Historical attempts have logs only, not retroactively measured RAM/time.
    revision_history follows Batch: enabled for new definitions, inherited on
    resume. Sampling and wall time enclose the automatic history step. The
    optional paper progress callback is forwarded to Batch after durable
    updates; the optional discovery callback reports Atom request boundaries.
    """
    prepared = prepare_run(
        pairs, corpus_root, batch_id=batch_id, max_ids=max_ids,
        log_root=log_root, report_root=report_root, experiment_id=experiment_id,
        resume=resume, versions=versions, timeout=timeout,
        max_attempts=max_attempts, user_agent=user_agent,
        sample_interval=sample_interval, disk_interval=disk_interval,
        disk_roots=disk_roots, revision_history=revision_history,
        on_progress=on_progress, on_discovery_progress=on_discovery_progress,
        discovery_batch_size=discovery_batch_size,
        force_discovery_refresh=force_discovery_refresh,
    )
    corpus, logs, destination = prepared.corpus, prepared.logs, prepared.destination
    revision_history = prepared.revision_history
    failure, measured_failure = [], None

    def measured_batch():
        try:
            batch.run_batch(
                pairs, corpus, batch_id=batch_id, max_ids=max_ids, log_root=logs,
                resume=resume, versions=versions, timeout=timeout,
                max_attempts=max_attempts, user_agent=user_agent,
                revision_history=revision_history, should_stop=should_stop,
                on_progress=on_progress, on_discovery_progress=on_discovery_progress,
                bbl_artifact_dir=bbl_artifact_dir,
                discovery_batch_size=discovery_batch_size,
                force_discovery_refresh=force_discovery_refresh,
            )
        except BaseException as exc:
            failure.append(exc)
            # Ẩn ngữ cảnh exception để traceback của lớp nền không thể ghi lại
            # thông tin xác thực có trong nội dung exception tùy ý.
            raise _ExecutionFailed("Batch exception; original details withheld") from None

    resources = None
    try:
        resources = benchmark.benchmark_pipeline(
            measured_batch, corpus_output_dir=corpus,
            report_path=destination / "resources.json",
            sample_interval=sample_interval, verbose=False,
            disk_interval=disk_interval, disk_roots=disk_roots,
        )
    except BaseException as exc:
        measured_failure = exc
        if (destination / "resources.json").is_file():
            try:
                resources = batch._read(destination / "resources.json")
            except (OSError, ValueError):
                pass  # Không thay bằng chứng hỏng bằng phép đo thành công khác.
    return finish_run(
        prepared, resources, failure, measured_failure,
        bbl_artifact_dir=bbl_artifact_dir,
    )
