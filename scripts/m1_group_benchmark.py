#!/usr/bin/env python3
"""Tổng hợp bằng chứng M1 ngoại tuyến; không sửa dữ liệu nguồn.

Chạy: python scripts/m1_group_benchmark.py --base-dir <validation-root>
      --output-dir <thư-mục-kết-quả>
CLI chỉ chạy khi evidence_copy.log có dòng ``24120260 done``. Exit 2 nghĩa
là kết quả INCOMPLETE, exit 0 nghĩa là đủ bằng chứng benchmark Colab CPU.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.m1.storage.layout import DriveLayout
from src.id_ranges import iter_assigned_ids, load_config
from scripts.m1_final_runtimes import load_final_runtimes
from src.m1.runtime.sessions import summarize_discovery_timings, summarize_paper_timings

# Runtime official theo MSSV và tập runtime phiên được chấp nhận (config/m1_final_runtimes.json).
RUNTIMES = load_final_runtimes()
PHASES = ("arxiv", "s2", "validation", "normalization", "export")
# Benchmark của đề đo bộ thu thập (scraper): discovery/source arXiv và S2.
BENCHMARK_PHASES = ("arxiv", "s2")
OUT_OF_SCOPE_PHASES = {
    "validation": "Kiểm định ngoại tuyến bằng chứng đã thu thập; không gọi arXiv/S2. Có đo, báo riêng, không cộng vào benchmark thu thập.",
    "normalization": "Chiếu bảng làm việc từ corpus đã thu thập; không thu thập dữ liệu và runtime không ghi phép đo.",
    "export": "Xuất bảng official; không thu thập dữ liệu và runtime không ghi phép đo.",
}
# Cờ chặn: thiếu hoặc mâu thuẫn bằng chứng làm số đo không dùng được. Các cờ khác là
# ghi chú về phạm vi/độ phủ mẫu; vẫn xuất trong `flags` để không che giấu.
BLOCKING_FLAGS = frozenset({
    "unknown_or_mixed_phase", "runtime_unknown", "unrecoverable_envelope",
    "source_paper_session_attribution_missing", "conflicting_duplicate_observation",
    "invalid_observation_id", "indexed_session_evidence_missing", "observation_outside_envelope",
    "missing_rss_evidence", "missing_system_ram_evidence",
})
ARCHIVE_NAME = re.compile(r"cohort_(\d{4})_(corpus|bbl_artifacts)\.(tar\.gz|manifest\.json|tar\.gz\.sha256)")


def blocking(flags) -> list[str]:
    return sorted(f for f in flags if f in BLOCKING_FLAGS or f.startswith("testbed_"))
ALIASES = {"source": "arxiv", "snapshot_prepare": "arxiv", "kaggle_index": "arxiv",
           "arxiv_retry_wait": "arxiv", "s2_retry_wait": "s2", "official_export": "export"}
CSV_FIELDS = (
    "mssv", "phase", "session_id", "runtime_commit", "machine", "testbed",
    "started_at_utc", "finished_at_utc", "wall_seconds", "known_wall_seconds",
    "wall_source", "processed_papers", "observed_history_unique_papers", "paper_count_scope", "execution_mode",
    "sampled_peak_rss_bytes", "sample_average_rss_bytes", "rss_sample_count",
    "rss_sum_sample_bytes", "rss_byte_seconds", "rss_sample_span_seconds",
    "sampled_peak_system_ram_bytes", "sample_average_system_ram_bytes",
    "system_ram_sample_count", "system_ram_sum_sample_bytes", "system_ram_byte_seconds",
    "system_ram_sample_span_seconds", "sampled_peak_disk_bytes", "disk_roots",
    "http_wait_seconds", "retry_wait_seconds", "provider_cooldown_seconds",
    "resource_scopes", "status", "flags", "blocking_flags", "in_benchmark_scope", "evidence_files",
)


def number(value: object) -> bool:
    """Chấp nhận số đo hữu hạn, không âm; loại bool."""
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def timestamp(value: object) -> float | None:
    """Đổi timestamp có múi giờ sang giây UTC; thiếu múi giờ là thiếu bằng chứng."""
    try:
        date = datetime.fromisoformat(value)
        return date.timestamp() if date.utcoffset() is not None else None
    except (ValueError, TypeError, OverflowError):
        return None


def utc(value: float | None) -> str | None:
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if value is not None else None


def phase(value: object) -> str:
    return ALIASES.get(value, value) if isinstance(value, str) else "unknown"


def union_seconds(intervals: list[tuple[float, float, float]]) -> float | None:
    """Cộng wall đo bằng monotonic, trừ phần chồng theo tỷ trọng thời gian UTC.

    Một khoảng đơn giữ nguyên wall_seconds. Bản sao trùng không tăng tổng.
    Sai lệch đồng hồ và các khoảng chồng phải được caller gắn cờ riêng.
    """
    if not intervals:
        return None
    total, covered_end = 0.0, -math.inf
    for start, end, wall in sorted(set(intervals)):
        fraction = 1.0 if end == start else max(0.0, end - max(start, covered_end)) / (end - start)
        total += wall * fraction
        covered_end = max(covered_end, end)
    return total


def interval(row: dict) -> tuple[float, float, float] | None:
    start, end = timestamp(row.get("started_at")), timestamp(row.get("finished_at"))
    wall = row.get("wall_seconds")
    if start is None or end is None or end < start or not number(wall):
        return None
    return start, end, float(wall)


def ratio(numerator: float | None, denominator: int, unit: str) -> dict:
    return {"value": numerator / denominator if numerator is not None and denominator else None,
            "numerator": numerator, "denominator": denominator, "unit": unit}


def processed_ids(rows: list[dict], assigned: set[str]) -> set[str]:
    """Đếm ID có kết quả từng bài, không dùng số mục tiêu trong cấu hình."""
    ids = set()
    for row in rows:
        result = row.get("result") or {}
        for item in (result.get("timing_metrics") or {}).get("paper_intervals", []):
            if item.get("state") == "processed" and item.get("arxiv_id") in assigned:
                ids.add(item["arxiv_id"])
        for item in result.get("paper_timings", []):
            if item.get("arxiv_id") in assigned and number(item.get("s2_wall_seconds")):
                ids.add(item["arxiv_id"])
    return ids


def observation_shape(row: dict) -> bool:
    """Chặn cấu trúc hỏng trước khi gọi các helper đọc schema runtime."""
    for name in ("configuration", "environment", "resources", "result"):
        if row.get(name) is not None and not isinstance(row[name], dict):
            return False
    resources, result = row.get("resources") or {}, row.get("result") or {}
    if any(resources.get(key) is not None and not isinstance(resources[key], dict)
           for key in ("ram", "system_ram", "disk")):
        return False
    timing = result.get("timing_metrics") or {}
    if not isinstance(timing, dict):
        return False
    for items in (timing.get("paper_intervals", []), result.get("paper_timings", [])):
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            return False
        if any(not isinstance(item.get("arxiv_id"), str) for item in items):
            return False
    return True


class Evidence:
    """Đọc JSON và giữ dấu vết tệp; lỗi không làm mất các phiên còn lại."""

    def __init__(self, base: Path):
        self.base = base
        self.files: list[dict] = []
        self.errors: list[dict] = []

    def read(self, path: Path) -> dict | None:
        relative = str(path.relative_to(self.base))
        try:
            raw = path.read_bytes()
            self.files.append({"path": relative, "bytes": len(raw),
                               "sha256": hashlib.sha256(raw).hexdigest()})
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError("object_required")
            return value
        except (OSError, ValueError) as exc:
            self.errors.append({"path": relative, "error": type(exc).__name__})
            return None


def resource(rows: list[dict], key: str) -> dict:
    samples, total, peaks, spans, missing = 0, 0, [], [], 0
    scopes, roots = set(), set()
    incomplete = False
    # Không tính lại mẫu của các observation chồng thời gian: giữ peak nhưng
    # để trung bình là null vì không có chuỗi mẫu thô để khử trùng.
    windows = []
    for row in rows:
        data = (row.get("resources") or {}).get(key) or {}
        scopes.add(data.get("scope", "unknown"))
        roots.update(p for p in data.get("roots", []) if isinstance(p, str))
        count, summed, peak = (data.get(k) for k in
                               ("sample_count", "sum_sample_bytes", "sampled_peak_bytes"))
        if type(count) is not int or count <= 0 or not number(summed) or not number(peak):
            missing += 1
            continue
        samples += count
        total += summed
        peaks.append(peak)
        incomplete |= data.get("status") != "collected"
        first, last = data.get("first_sample_seconds"), data.get("last_sample_seconds")
        if number(first) and number(last) and last > first:
            spans.append((summed / count, last - first))
        window = interval(row)
        if window:
            windows.append(window)
    windows.sort()
    overlap = any(b[0] < a[1] for a, b in zip(windows, windows[1:]))
    return {"sample_count": samples, "sum_sample_bytes": total if samples and not overlap else None,
            "sample_average_bytes": total / samples if samples and not overlap else None,
            "sampled_peak_bytes": max(peaks) if peaks else None,
            "byte_seconds": sum(avg * span for avg, span in spans) if spans and not overlap else None,
            "sample_span_seconds": sum(span for _, span in spans) if spans and not overlap else None,
            "missing_observations": missing, "partial_samples": incomplete,
            "overlapping_observations": overlap, "scopes": sorted(scopes), "roots": sorted(roots)}


def machine_evidence(envelopes: list[dict], rows: list[dict]) -> tuple[list[dict], str]:
    keys = ("provider", "runtime", "is_colab", "colab", "cpu", "cpu_model", "cpu_count",
            "gpu", "gpu_count", "gpu_name", "accelerator", "platform", "python")
    environments = []
    for row in envelopes + rows:
        env = row.get("environment") or {}
        if isinstance(env, dict):
            clean = {k: env[k] for k in keys if k in env}
            if clean and clean not in environments:
                environments.append(clean)
    is_colab = any(e.get("is_colab") is True or e.get("colab") is True or
                   str(e.get("provider", "")).lower() in {"colab", "google colab"}
                   for e in environments)
    non_colab = any(e.get("is_colab") is False or
                    str(e.get("provider", "")).lower() in {"local", "kaggle"}
                    for e in environments)
    has_gpu = any(e.get("gpu") is True or
                  (number(e.get("gpu_count")) and e["gpu_count"] > 0) or
                  str(e.get("accelerator", "")).lower() in {"gpu", "tpu"} or
                  bool(e.get("gpu_name")) for e in environments)
    cpu_only = bool(environments) and all(
        e.get("gpu_count") == 0 or str(e.get("accelerator", "")).lower() in {"cpu", "none"}
        or ("gpu" in e and e["gpu"] is None) for e in environments)
    if non_colab:
        return environments, "NON_COLAB"
    if has_gpu:
        return environments, "GPU_OR_TPU"
    if is_colab:
        return environments, "COLAB_CPU" if cpu_only else "COLAB_ACCELERATOR_UNKNOWN"
    return environments, "UNVERIFIED"


def cohort_batch(row: dict) -> str | None:
    """Batch của observation source; observation đang chạy chưa có result nên suy từ cohort."""
    batch = ((row.get("result") or {}).get("fast_runner") or {}).get("batch_id")
    if batch:
        return batch
    cohort = row.get("cohort")
    return f"cohort_{cohort:04d}_" if type(cohort) is int else None


def batch_matches(batch: str | None, log_batch: object) -> bool:
    if not batch or not isinstance(log_batch, str):
        return False
    return log_batch == batch or (batch.endswith("_") and log_batch.startswith(batch))


def attempt_span(log: dict) -> tuple[float, float] | None:
    """Khoảng attempt: đã đóng thì [started_at, ended_at]; đang chạy thì theo wall đã checkpoint."""
    start = timestamp(log.get("started_at"))
    if start is None:
        return None
    end = timestamp(log.get("ended_at"))
    if end is None:
        wall = log.get("wall_seconds")
        end = start + float(wall) if number(wall) else start
    return (start, end) if end >= start else None


def last_durable_event(rows: list[dict], logs: list[dict]) -> float | None:
    """Mốc bền vững cuối của một phiên bị ngắt: observation, attempt, bài và HTTP đã ghi."""
    moments = []
    for row in rows:
        moments += [timestamp(row.get("started_at")), timestamp(row.get("finished_at"))]
    for log in logs:
        span = attempt_span(log)
        if span:
            moments.append(span[1])
        for paper in log.get("papers") or []:
            if isinstance(paper, dict):
                moments.append(timestamp(paper.get("ended_at")))
        for request in log.get("arxiv_http_requests") or []:
            if isinstance(request, dict):
                for key in ("request_started_at_utc", "response_received_at_utc"):
                    value = request.get(key)
                    if isinstance(value, str) and value.endswith("Z"):
                        value = value[:-1] + "+00:00"
                    moments.append(timestamp(value))
    moments = [m for m in moments if m is not None]
    return max(moments) if moments else None


def session_row(member: str, sid: str, envelopes: list[dict], rows: list[dict],
                modes: dict, processed: set[str], files: list[str], logs: list[dict] | None = None) -> dict:
    logs = logs or []
    flags = set()
    phases = {phase(e.get("stage")) for e in envelopes if e.get("stage")}
    if not phases:
        phases = {phase(r.get("stage")) for r in rows}
    phases.discard("unknown")
    current_phase = next(iter(phases)) if len(phases) == 1 else "unknown"
    if current_phase not in PHASES:
        flags.add("unknown_or_mixed_phase")
    commits = sorted({c for r in envelopes + rows
                      if isinstance(c := r.get("commit") or r.get("runtime_commit"), str)})
    if not commits:
        flags.add("runtime_unknown")
    elif any(not RUNTIMES.accepts_session_commit(c) for c in commits):
        flags.add("runtime_mismatch")
    if len(commits) > 1:
        flags.add("mixed_runtime")
    environments, testbed = machine_evidence(envelopes + logs, rows)
    if testbed != "COLAB_CPU":
        flags.add("testbed_" + testbed.lower())
    spans = [iv for e in envelopes if e.get("status") == "finished" and (iv := interval(e))]
    # Một snapshot đang chạy và một snapshot đã chốt cùng phiên: dùng bản đã chốt.
    finished = bool(spans)
    start_values = [timestamp(e.get("started_at")) for e in envelopes + rows]
    starts = [v for v in start_values if v is not None]
    recovered_end = None
    if finished:
        source = "session_envelope"
        wall = union_seconds(spans)
        if any(abs(end - begin - duration) > 2 for begin, end, duration in spans):
            flags.add("utc_monotonic_clock_disagreement")
    else:
        # VM dừng trước khi đóng envelope: dựng lại tới sự kiện bền vững cuối cùng
        # (observation, attempt log, bài, HTTP). Đuôi sau mốc đó không có bằng chứng;
        # phần việc dở được làm lại và đo ở phiên kế tiếp.
        recovered_end = last_durable_event(rows, logs)
        if starts and recovered_end is not None and recovered_end >= min(starts):
            source = "recovered_last_durable_event"
            wall = recovered_end - min(starts)
            flags.add("recovered_from_logs")
        else:
            source, wall = "unrecoverable", None
            flags.add("unrecoverable_envelope")
    if len(set(spans)) > 1:
        flags.add("multiple_envelope_intervals")
    if spans and any((iv := interval(row)) is not None and not any(
            a <= iv[0] <= iv[1] <= b for a, b, _ in spans) for row in rows):
        flags.add("observation_outside_envelope")
    if any(row.get("execution_status") in {"running", "raised"} for row in rows):
        flags.add("unfinished_or_raised_observation")
    no_work = finished and not rows
    if no_work:
        # Phiên mở rồi đóng ngay (không chạy stage nào): thời gian có thật, không có bài.
        flags.add("no_work_session")
    finished_at = max(iv[1] for iv in spans) if finished else recovered_end
    known = wall if wall is not None else union_seconds([iv for row in rows if (iv := interval(row))])
    out = dict(mssv=member, phase=current_phase, session_id=sid,
               runtime_commit=";".join(commits) or None, machine=environments, testbed=testbed,
               started_at_utc=utc(min(starts) if starts else None),
               finished_at_utc=utc(finished_at) if wall is not None else None,
               wall_seconds=wall, known_wall_seconds=known,
               wall_source=source, processed_papers=len(processed) if processed else (0 if no_work else None),
               observed_history_unique_papers=len(processed),
               paper_count_scope="ID duy nhất có phép đo từng bài trong phiên",
               in_benchmark_scope=current_phase in BENCHMARK_PHASES,
               evidence_files=sorted(files))
    if current_phase == "s2" and rows:
        # S2 ghi thời gian từng bài trong paper_timings; phiên chỉ gặp bài đã xong thì 0.
        out["processed_papers"] = len(processed)
        out["paper_count_scope"] = "ID duy nhất có s2_wall_seconds trong paper_timings của phiên"
    if current_phase == "arxiv" and not no_work:
        source_rows = [r for r in rows if r.get("stage") == "source"]
        source_logs = [log for log in logs if isinstance(log.get("papers"), list)
                       and isinstance(log.get("attempt_id"), str)]
        batches = {cohort_batch(r) for r in source_rows}
        if source_rows and None not in batches and all(
                any(batch_matches(b, log.get("batch_id")) for log in source_logs) for b in batches):
            ids = {p.get("arxiv_id") for log in source_logs for p in log["papers"]
                   if isinstance(p, dict) and p.get("state") == "processed" and isinstance(p.get("arxiv_id"), str)}
            out["processed_papers"] = len(ids)
            out["paper_count_scope"] = "ID duy nhất processed trong các attempt log ghép đúng phiên/batch"
        elif source_rows:
            out["processed_papers"] = None
            out["paper_count_scope"] = "Không gán lịch sử source lũy kế vào phiên; xem observed_history_unique_papers"
            flags.add("source_paper_session_attribution_missing")
        else:
            out["processed_papers"] = 0
            out["paper_count_scope"] = "Phiên chỉ chuẩn bị Kaggle, không chạy source"
    effective_resume = {(r.get("result") or {}).get("fast_runner", {}).get("effective_resume")
                        for r in rows if isinstance((r.get("result") or {}).get("fast_runner", {}), dict)}
    states = [modes.get(e.get("selection_fingerprint"), {}) for e in envelopes]
    out["execution_mode"] = (
        "resume" if True in effective_resume or any(s.get("empty") is False for s in states)
        else "cold" if any(s.get("empty") is True and s.get("first_session") == sid for s in states)
        else "unknown"
    )
    if out["execution_mode"] == "unknown":
        flags.add("cold_resume_unknown")
    for key, prefix in (("ram", "rss"), ("system_ram", "system_ram")):
        data = resource(rows, key)
        out[f"sampled_peak_{prefix}_bytes"] = data["sampled_peak_bytes"]
        out[f"sample_average_{prefix}_bytes"] = data["sample_average_bytes"]
        for field in ("sample_count", "sum_sample_bytes", "byte_seconds", "sample_span_seconds"):
            out[f"{prefix}_{field}"] = data[field]
        if rows and not data["sample_count"]:
            flags.add(f"missing_{prefix}_evidence")
        elif data["missing_observations"]:
            # Thường là observation đang chạy khi VM dừng: chưa kịp ghi mẫu.
            flags.add(f"missing_{prefix}_samples")
        if data["partial_samples"]:
            flags.add(f"partial_{prefix}_samples")
        if rows and data["sample_span_seconds"] is None:
            flags.add(f"missing_{prefix}_sample_span")
        if data["overlapping_observations"]:
            flags.add(f"overlapping_{prefix}_observations")
    disk = resource(rows, "disk")
    out["sampled_peak_disk_bytes"], out["disk_roots"] = disk["sampled_peak_bytes"], disk["roots"]
    if rows and (disk["missing_observations"] or not disk["sample_count"]):
        flags.add("missing_disk_samples")
    if disk["partial_samples"]:
        flags.add("partial_disk_samples")
    out["resource_scopes"] = {
        key: sorted({((r.get("resources") or {}).get(key) or {}).get("scope", "unknown") for r in rows})
        for key in ("ram", "system_ram", "disk")
    }
    for field in ("http_wait_seconds", "retry_wait_seconds", "provider_cooldown_seconds"):
        values = []
        for row in rows:
            result = row.get("result") or {}
            value = result.get(field)
            if field == "retry_wait_seconds" and row.get("stage") in {"arxiv_retry_wait", "s2_retry_wait"}:
                value = row.get("wall_seconds")
            if number(value):
                values.append(value)
        out[field] = sum(values) if values else None
    log_waits = [(log.get("http_metrics") or {}).get("total", {}).get("wait_seconds") for log in logs
                 if isinstance(log.get("http_metrics"), dict)]
    measured_waits = [value for value in log_waits if number(value)]
    if out["http_wait_seconds"] is None and measured_waits:
        out["http_wait_seconds"] = sum(measured_waits)
    out["flags"] = sorted(flags)
    out["blocking_flags"] = blocking(flags)
    out["status"] = "INCOMPLETE" if out["blocking_flags"] else "COMPLETE"
    return out


def rollup(sessions: list[dict], paper_ids: set[str]) -> dict:
    """Cộng số đếm/thời gian; lấy max peak; RAM TB theo thời gian đã lấy mẫu."""
    known = [r["known_wall_seconds"] for r in sessions if number(r["known_wall_seconds"])]
    out = {"session_count": len(sessions), "known_wall_seconds": sum(known) if known else None,
           "wall_seconds": sum(r["wall_seconds"] for r in sessions)
           if sessions and all(number(r["wall_seconds"]) for r in sessions) else None,
           "processed_papers": len(paper_ids)}
    out["observed_wall_seconds_per_processed_paper"] = ratio(
        out["known_wall_seconds"], len(paper_ids), "seconds/unique observed ID")
    for name in ("rss", "system_ram"):
        peaks = [r[f"sampled_peak_{name}_bytes"] for r in sessions
                 if number(r[f"sampled_peak_{name}_bytes"])]
        weights = [(r[f"{name}_byte_seconds"], r[f"{name}_sample_span_seconds"])
                   for r in sessions if number(r[f"{name}_byte_seconds"])
                   and number(r[f"{name}_sample_span_seconds"])]
        numerator, denominator = sum(v for v, _ in weights), sum(w for _, w in weights)
        out[f"sampled_peak_{name}_bytes"] = max(peaks) if peaks else None
        out[f"time_weighted_average_{name}"] = {
            "value": numerator / denominator if denominator else None,
            "numerator_byte_seconds": numerator if weights else None,
            "denominator_sample_span_seconds": denominator, "unit": "bytes",
            "measured_sessions": len(weights), "total_sessions": len(sessions),
            "method": "TB mẫu của mỗi observation × khoảng từ mẫu đầu tới mẫu cuối; không có mẫu thô để tích phân chính xác",
        }
    peaks = [r["sampled_peak_disk_bytes"] for r in sessions if number(r["sampled_peak_disk_bytes"])]
    out["sampled_peak_disk_bytes"] = max(peaks) if peaks else None
    out["flagged_sessions"] = [r["session_id"] for r in sessions if r["blocking_flags"]]
    out["annotated_sessions"] = [r["session_id"] for r in sessions if r["flags"] and not r["blocking_flags"]]
    out["recovered_sessions"] = [r["session_id"] for r in sessions
                                 if r["wall_source"] == "recovered_last_durable_event"]
    out["status"] = "COMPLETE" if sessions and not out["flagged_sessions"] else "INCOMPLETE"
    for field in ("http_wait_seconds", "retry_wait_seconds", "provider_cooldown_seconds"):
        values = [r[field] for r in sessions if number(r[field])]
        out["known_" + field] = sum(values) if values else None
    out["resource_scopes"] = {
        key: sorted({scope for r in sessions for scope in r["resource_scopes"][key]})
        for key in ("ram", "system_ram", "disk")
    }
    return out


def archive_files(listing: list[dict] | None, cohorts: set[int]) -> dict | None:
    """Gói archive cuối theo cohort từ danh sách tệp Drive (rclone lsjson, chỉ đọc).

    Chỉ nhận đúng bộ ba corpus và bộ ba BBL artifact của các cohort được giao; bản
    sao lưu ``*.bak_*`` và tệp ngoài dải bị bỏ qua. Thiếu tệp corpus nào thì null.
    """
    if not listing:
        return None
    files = {}
    for row in listing:
        name, size = row.get("Name") or row.get("name"), row.get("Size", row.get("size"))
        match = ARCHIVE_NAME.fullmatch(name or "")
        if not match or int(match.group(1)) not in cohorts or row.get("IsDir"):
            continue
        if type(size) is not int or size < 0 or name in files:
            return None
        files[name] = size
    corpus = {f"cohort_{c:04d}_corpus{ext}" for c in cohorts for ext in (".tar.gz", ".manifest.json", ".tar.gz.sha256")}
    if not corpus <= set(files):
        return None
    return {"files": len(files), "bytes": sum(files.values()),
            "corpus_bytes": sum(v for k, v in files.items() if "_corpus." in k),
            "bbl_artifact_bytes": sum(v for k, v in files.items() if "_bbl_artifacts." in k)}


def output_sizes(base: Path, member: str, evidence: Evidence, listing: list[dict] | None = None,
                 cohorts: set[int] | None = None) -> dict:
    """Đếm official đầy đủ, byte shard từ manifest; archive từ manifest hoặc danh sách Drive."""
    manifests = sorted(DriveLayout(base / member / "official" / member).tables.glob("*/official/manifest.json"))
    if len(manifests) != 1:
        return {"status": "INCOMPLETE", "reason": "missing_or_ambiguous_official_manifest",
                "official_export_bytes": None, "source_archives_bytes": None,
                "final_output_storage_bytes": None}
    path = manifests[0]
    manifest = evidence.read(path)
    if manifest is None or manifest.get("mssv") != member or manifest.get("status") != "official":
        return {"status": "INCOMPLETE", "reason": "invalid_official_manifest",
                "official_export_bytes": None, "source_archives_bytes": None,
                "final_output_storage_bytes": None}
    if manifest.get("code_commit") != RUNTIMES.member_runtime(member):
        return {"status": "INCOMPLETE", "reason": "official_runtime_mismatch",
                "official_export_bytes": None, "source_archives_bytes": None,
                "final_output_storage_bytes": None}
    shard_rows = [r for rows in (manifest.get("shards") or {}).values() for r in rows]
    shard_bytes = (sum(r["bytes"] for r in shard_rows)
                   if shard_rows and all(type(r.get("bytes")) is int and r["bytes"] >= 0 for r in shard_rows)
                   else None)
    official_bytes = sum(p.stat().st_size for p in path.parent.rglob("*") if p.is_file() and not p.is_symlink())
    # Không lấy archive_bytes trong validation: đó là archive từng version,
    # khác archive cohort cuối dùng để bàn giao và có thể trùng nội dung.
    archives = manifest.get("source_archives")
    archive_bytes, archive_source, archive_detail = None, None, None
    if isinstance(archives, list) and archives and all(
            isinstance(r, dict) and type(r.get("bytes")) is int and r["bytes"] >= 0 for r in archives):
        paths = [r.get("path") for r in archives]
        if all(isinstance(p, str) and p for p in paths) and len(set(paths)) == len(paths):
            archive_bytes, archive_source = sum(r["bytes"] for r in archives), "official_manifest"
    if archive_bytes is None and cohorts:
        archive_detail = archive_files(listing, cohorts)
        if archive_detail:
            archive_bytes, archive_source = archive_detail["bytes"], "drive_archive_listing"
    return {"status": "COMPLETE" if archive_bytes is not None else "INCOMPLETE",
            "official_manifest": str(path.relative_to(base)),
            "official_export_bytes": official_bytes, "manifest_shard_bytes": shard_bytes,
            "source_archives_bytes": archive_bytes, "source_archives_source": archive_source,
            "source_archives_detail": archive_detail,
            "final_output_storage_bytes": official_bytes + archive_bytes if archive_bytes is not None else None,
            "scope": "byte logic thư mục official (gồm shard và bản parquet tương thích) cộng gói archive cohort cuối (corpus và BBL artifact, kèm manifest/sha256); không cộng archive từng version"}


def timing_records(observations: list[dict]) -> tuple[list[dict], dict]:
    """Bản sao observation cho helper thời gian từng ID, kèm số dòng đã điều chỉnh.

    - Dòng ``in_progress`` không có ``wall_seconds``: bài đang dở khi VM dừng, chưa có
      phép đo; cùng ID được xử lý lại và đo ở attempt sau. Bỏ khỏi thời gian từng ID
      (thời gian thật vẫn nằm trong wall của phiên dựng lại).
    - ``revision_action == "blocked"`` với ``revision_seconds`` null: không gửi request
      lịch sử phiên bản, nên đóng góp 0 giây.
    - Observation source ``running`` không có result: bỏ (không có số đo riêng).
    """
    cleaned, dropped, blocked, running = [], 0, 0, 0
    for record in observations:
        if (record.get("stage") == "source" and record.get("execution_status") == "running"
                and not record.get("result")):
            # Observation source chưa trả kết quả khi VM dừng: không có số đo riêng;
            # các bài của attempt đó nằm trong lịch sử lũy kế của observation sau.
            running += 1
            continue
        timing = (record.get("result") or {}).get("timing_metrics")
        if record.get("stage") != "source" or not isinstance(timing, dict):
            cleaned.append(record)
            continue
        rows = []
        for row in timing.get("paper_intervals", []):
            if row.get("state") == "in_progress" and row.get("wall_seconds") is None:
                dropped += 1
                continue
            if row.get("revision_action") == "blocked" and row.get("revision_seconds") is None:
                row = {**row, "revision_seconds": 0.0}
                blocked += 1
            rows.append(row)
        result = {**record["result"], "timing_metrics": {**timing, "paper_intervals": rows}}
        cleaned.append({**record, "result": result})
    return cleaned, {"running_source_observations_without_result": running,
                     "in_progress_intervals_without_wall": dropped,
                     "blocked_revision_without_request": blocked,
                     "scope": "Đếm theo dòng paper_intervals (có thể lặp giữa observation lũy kế); chỉ áp cho helper thời gian từng ID, không đổi wall phiên."}


def aggregate(base: Path, archive_listing_dir: Path | None = None) -> tuple[dict, list[dict]]:
    """Đọc toàn bộ thành viên theo config; giữ tổng phụ khi thiếu bằng chứng."""
    base = Path(base).resolve()
    evidence = Evidence(base)
    expected: dict[str, set[str]] = {m: set() for m in load_config()}
    for member, aid in iter_assigned_ids():
        expected[member].add(aid)
    sessions, members, all_observations = [], {}, []
    ids_by_member: dict[str, set[str]] = {}
    phase_ids: dict[str, set[str]] = {p: set() for p in PHASES}
    for member, assigned in expected.items():
        root = base / member / "evidence" / member
        layout = DriveLayout(root)
        grouped: dict[str, dict] = {}
        errors_before = len(evidence.errors)
        modes, indexes, cohorts = {}, [], set()
        for name in ("starting_state.json", "session_index.json", "selection.json"):
            for path in sorted(layout.checkpoints.glob(f"*/{name}")):
                value = evidence.read(path)
                if value is None:
                    continue
                if name == "starting_state.json":
                    modes.setdefault(value.get("fingerprint"), {})["empty"] = value.get("starting_state_empty")
                elif name == "session_index.json":
                    entries = [r for r in value.get("sessions", []) if isinstance(r, dict)]
                    indexes.extend(entries)
                    if entries:
                        modes.setdefault(value.get("fingerprint"), {})["first_session"] = entries[0].get("session_id")
                elif value.get("mssv") == member and isinstance(value.get("cohorts"), list):
                    cohorts.update(c for c in value["cohorts"] if type(c) is int)
        for pattern, kind in (("*/session.json", "envelopes"), ("*/stages/*.json", "rows")):
            seen = {}
            for path in sorted(layout.sessions.glob(pattern)):
                value = evidence.read(path)
                if value is None:
                    continue
                if not observation_shape(value):
                    evidence.errors.append({"path": str(path.relative_to(base)), "error": "invalid_record_shape"})
                    continue
                sid = value.get("session_id")
                identity_member = value.get("mssv") or (value.get("configuration") or {}).get("mssv")
                if not isinstance(sid, str) or not sid or identity_member not in (None, member):
                    evidence.errors.append({"path": str(path.relative_to(base)), "error": "identity_mismatch"})
                    continue
                bucket = grouped.setdefault(sid, {"envelopes": [], "rows": [], "files": [], "flags": []})
                bucket["files"].append(str(path.relative_to(base)))
                identity = (sid, value.get("observation_id")) if kind == "rows" else (sid, json.dumps(value, sort_keys=True))
                if kind == "rows" and not isinstance(value.get("observation_id"), str):
                    bucket["flags"].append("invalid_observation_id")
                    continue
                if identity in seen:
                    if seen[identity] != value:
                        bucket["flags"].append("conflicting_duplicate_observation")
                    continue
                seen[identity] = value
                bucket[kind].append(value)
        for index in indexes:
            sid = index.get("session_id")
            if isinstance(sid, str) and sid not in grouped:
                grouped[sid] = {"envelopes": [{"stage": index.get("stage")}], "rows": [],
                                "files": [], "flags": ["indexed_session_evidence_missing"]}
        # Mốc bắt đầu phiên kế tiếp của cùng MSSV giới hạn observation đang chạy khi VM dừng.
        session_starts = sorted(
            (start, sid) for sid, bucket in grouped.items()
            if (start := min((t for r in bucket["envelopes"] + bucket["rows"]
                              if (t := timestamp(r.get("started_at"))) is not None), default=None)) is not None)

        def observation_window(sid: str, obs: dict) -> tuple[float, float] | None:
            window = interval(obs)
            if window:
                return window[0], window[1]
            begin = timestamp(obs.get("started_at"))
            if begin is None or obs.get("execution_status") != "running":
                return None
            later = [start for start, other in session_starts if start > begin and other != sid]
            return begin, min(later) if later else math.inf

        # Ghép log theo session_id hoặc khoảng attempt nằm trọn trong đúng một
        # observation của batch tương ứng; không dùng mtime của bản copy.
        unassigned_logs = []
        seen_logs = set()
        for path in sorted(layout.arxiv_batch_logs.rglob("*.json")):
            value = evidence.read(path)
            if value is None:
                continue
            sid = value.get("session_id")
            if sid not in grouped:
                span = attempt_span(value)
                matches = set()
                if span:
                    for candidate, bucket in grouped.items():
                        for obs in bucket["rows"]:
                            if obs.get("stage") != "source":
                                continue
                            window = observation_window(candidate, obs)
                            if (batch_matches(cohort_batch(obs), value.get("batch_id")) and window
                                    and window[0] <= span[0] <= span[1] <= window[1]):
                                matches.add(candidate)
                sid = next(iter(matches)) if len(matches) == 1 else None
                if sid is None:
                    unassigned_logs.append(str(path.relative_to(base)))
                    continue
            grouped[sid]["files"].append(str(path.relative_to(base)))
            identity = (sid, value.get("batch_id"), value.get("attempt_id"))
            if identity in seen_logs:
                continue
            seen_logs.add(identity)
            grouped[sid].setdefault("logs", []).append(value)
        observations = [row for bucket in grouped.values() for row in bucket["rows"]]
        all_observations.extend(observations)
        member_ids = set()
        seen_attempts = set()
        for sid, bucket in sorted(grouped.items(), key=lambda item: min(
                (r.get("started_at") or "" for r in item[1]["rows"] + item[1]["envelopes"]), default="")):
            processed = set()
            for row in bucket["rows"]:
                result = row.get("result") or {}
                for item in (result.get("timing_metrics") or {}).get("paper_intervals", []):
                    key = (row.get("cohort"), item.get("attempt_id"), item.get("arxiv_id"))
                    if key in seen_attempts:
                        continue
                    seen_attempts.add(key)
                    if item.get("state") == "processed" and item.get("arxiv_id") in assigned:
                        processed.add(item["arxiv_id"])
                for item in result.get("paper_timings", []):
                    if item.get("arxiv_id") in assigned and number(item.get("s2_wall_seconds")):
                        processed.add(item["arxiv_id"])
            row = session_row(member, sid, bucket["envelopes"], bucket["rows"], modes, processed,
                              bucket["files"], bucket.get("logs"))
            row["flags"] = sorted(set(row["flags"] + bucket["flags"]))
            row["blocking_flags"] = blocking(row["flags"])
            row["status"] = "INCOMPLETE" if row["blocking_flags"] else "COMPLETE"
            sessions.append(row)
            member_ids.update(processed)
            phase_ids.setdefault(row["phase"], set()).update(processed)
        ids_by_member[member] = member_ids
        own_all = [r for r in sessions if r["mssv"] == member]
        own = [r for r in own_all if r["in_benchmark_scope"]]
        listing = None
        if archive_listing_dir is not None:
            listing_path = Path(archive_listing_dir) / f"{member}.json"
            if listing_path.is_file():
                raw = listing_path.read_bytes()
                evidence.files.append({"path": str(listing_path), "bytes": len(raw),
                                       "sha256": hashlib.sha256(raw).hexdigest()})
                try:
                    listing = json.loads(raw)
                except ValueError:
                    evidence.errors.append({"path": str(listing_path), "error": "ValueError"})
        sizes = output_sizes(base, member, evidence, listing, cohorts)
        timed, cleanup = timing_records(observations)
        paper = summarize_paper_timings(timed, sorted(assigned))
        discovery = summarize_discovery_timings(timed, sorted(assigned))
        missing_phases = sorted(set(BENCHMARK_PHASES) - {r["phase"] for r in own})
        member_flags = []
        if not own:
            member_flags.append("missing_sessions")
        if missing_phases:
            member_flags.append("missing_phase_measurements")
        if sizes["status"] != "COMPLETE":
            member_flags.append("incomplete_output_size")
        if paper["status"] != "complete" or discovery["components"]["discovery_with_kaggle_preparation"]["status"] != "complete":
            member_flags.append("incomplete_assigned_id_timings")
        if len(evidence.errors) > errors_before:
            member_flags.append("invalid_evidence_files")
        member_data = rollup(own, member_ids)
        # Các phiên khác ID vẫn có thể chồng giờ thực: tổng là chi phí cộng phiên,
        # không phải thời gian lịch chung. Khoảng nghỉ lấy hợp các khoảng theo MSSV.
        windows = [iv for r in own if (iv := interval({"started_at": r["started_at_utc"],
                   "finished_at": r["finished_at_utc"], "wall_seconds": r["wall_seconds"]}))]
        calendar_union = union_seconds([(a, b, b - a) for a, b, _ in windows])
        gaps = max(b for _, b, _ in windows) - min(a for a, _, _ in windows) - calendar_union if windows else None
        # Một thành viên có thể chạy phiên ở nhiều runtime chấp nhận (24120035: 1fb4f6f rồi f08804f).
        session_runtimes = sorted({c for r in own_all for c in (r["runtime_commit"] or "").split(";") if c})
        member_data.update(official_runtime=RUNTIMES.member_runtime(member),
                           session_runtime_commits=session_runtimes)
        member_data.update(mssv=member, expected_id_count=len(assigned), missing_phases=missing_phases,
                           session_gaps_seconds=gaps, flags=member_flags, output_size=sizes,
                           paper_timings=paper, discovery_timings=discovery, timing_cleanup=cleanup,
                           unassigned_log_files=unassigned_logs,
                           phases={p: rollup([r for r in own_all if r["phase"] == p], processed_ids(
                               [obs for obs in observations if phase(obs.get("stage")) == p], assigned))
                               for p in PHASES},
                           out_of_scope=rollup([r for r in own_all if not r["in_benchmark_scope"]], set()))
        member_data["status"] = "INCOMPLETE" if member_flags or member_data["flagged_sessions"] else "COMPLETE"
        member_data["end_to_end_wall_seconds"] = (
            member_data["wall_seconds"] if member_data["status"] == "COMPLETE" else None
        )
        member_data["end_to_end_seconds_per_assigned_id"] = ratio(
            member_data["wall_seconds"] if member_data["status"] == "COMPLETE" else None,
            len(assigned), "seconds/assigned ID")
        members[member] = member_data
    in_scope = [r for r in sessions if r["in_benchmark_scope"]]
    group = rollup(in_scope, set().union(*ids_by_member.values()))
    incomplete_members = [m for m, data in members.items() if data["status"] != "COMPLETE"]
    group["status"] = "INCOMPLETE" if incomplete_members or evidence.errors else "COMPLETE"
    group["incomplete_members"] = incomplete_members
    group["missing_members"] = [m for m, data in members.items() if not data["session_count"]]
    group["missing_official_members"] = [m for m, data in members.items()
                                         if data["output_size"].get("official_export_bytes") is None]
    group["expected_id_count"] = sum(map(len, expected.values()))
    group["end_to_end_wall_seconds"] = group["wall_seconds"] if group["status"] == "COMPLETE" else None
    group["runtime_mismatch_sessions"] = [
        {"mssv": r["mssv"], "session_id": r["session_id"], "runtime_commit": r["runtime_commit"]}
        for r in sessions if "runtime_mismatch" in r["flags"]
    ]
    group["testbed_session_counts"] = {
        name: sum(r["testbed"] == name for r in sessions) for name in sorted({r["testbed"] for r in sessions})
    }
    group["missing_ram_sessions"] = [
        {"mssv": r["mssv"], "session_id": r["session_id"]}
        for r in sessions if "missing_rss_evidence" in r["flags"] or "missing_system_ram_evidence" in r["flags"]
    ]
    group["end_to_end_seconds_per_assigned_id"] = ratio(
        group["wall_seconds"] if group["status"] == "COMPLETE" else None,
        group["expected_id_count"], "seconds/assigned ID")
    size_fields = ("official_export_bytes", "source_archives_bytes", "final_output_storage_bytes")
    group["output_size"] = {}
    for field in size_fields:
        values = [d["output_size"].get(field) for d in members.values()]
        group["output_size"][field] = sum(values) if all(number(v) for v in values) else None
        group["output_size"]["known_" + field] = sum(v for v in values if number(v)) if any(number(v) for v in values) else None
    timed_all, cleanup_all = timing_records(all_observations)
    discovery = summarize_discovery_timings(timed_all, sorted(set().union(*expected.values())))
    group["discovery_timings"] = discovery
    group["paper_timings"] = summarize_paper_timings(timed_all, sorted(set().union(*expected.values())))
    group["timing_cleanup"] = cleanup_all
    group["out_of_scope"] = rollup([r for r in sessions if not r["in_benchmark_scope"]], set())
    for data in list(members.values()) + [group]:
        timings = data["paper_timings"]
        timings["observed_average"] = ratio(sum(r["total_seconds"] for r in timings["papers"]),
                                               len(timings["papers"]), "seconds/observed ID with source and S2")
    phase_summaries = {}
    for p in PHASES:
        summary = rollup([r for r in sessions if r["phase"] == p], phase_ids[p])
        summary["in_benchmark_scope"] = p in BENCHMARK_PHASES
        summary["out_of_scope_reason"] = OUT_OF_SCOPE_PHASES.get(p)
        summary["missing_members"] = [m for m in expected if not any(
            r["mssv"] == m and r["phase"] == p for r in sessions)]
        if summary["missing_members"]:
            summary["status"] = "INCOMPLETE" if p in BENCHMARK_PHASES else "NOT_MEASURED"
        phase_summaries[p] = summary
    payload = {"schema_version": "m1-group-benchmark-v2", "status": group["status"],
               "generated_at_utc": datetime.now(timezone.utc).isoformat(),
               "expected_runtimes": RUNTIMES.provenance(), "base_dir": str(base),
               "benchmark_phases": list(BENCHMARK_PHASES), "out_of_scope_phases": OUT_OF_SCOPE_PHASES,
               "blocking_flags": sorted(BLOCKING_FLAGS) + ["testbed_*"],
               "group": group, "members": members,
               "phases": phase_summaries,
               "sessions": sessions, "evidence_files": evidence.files, "errors": evidence.errors,
               "definitions": {
                   "scope": "Benchmark đo bộ thu thập: pha arXiv (Kaggle, discovery, lịch sử phiên bản, source) và S2. Validation, normalization, export là xử lý sau thu thập, báo riêng ở out_of_scope và không cộng vào tổng.",
                   "wall": "Cộng session envelope theo MSSV/session_id, khử bản sao/khoảng chồng cùng phiên; gồm delay/retry và cleanup. Không cộng thêm stage vào envelope. Khoảng nghỉ giữa phiên tách riêng.",
                   "recovered": "Phiên bị dừng trước khi đóng envelope (VM Colab ngắt) lấy từ started_at tới sự kiện bền vững cuối cùng: observation, attempt log (ended_at hoặc wall đã checkpoint), bài và HTTP request. Đuôi sau mốc này không có bằng chứng; phần việc dở được làm lại và đo ở phiên sau.",
                   "known": "Tổng phụ bằng chứng có thật; với phiên đã dựng lại bằng wall dựng lại.",
                   "flags": "status chỉ INCOMPLETE khi có cờ trong blocking_flags. Các cờ còn lại là ghi chú phạm vi/độ phủ mẫu (vd. mẫu đĩa một phần, chế độ cold/resume chưa xác định, runtime phiên trước bản chốt) và vẫn được liệt kê.",
                   "ram": "RSS cây tiến trình và RAM used toàn host tách riêng. Peak là max mẫu. Trung bình thời gian chỉ trên khoảng đã lấy mẫu, không kéo dài ra toàn session.",
                   "waits": "Các số chờ là phần chẩn đoán đã nằm trong wall; các trường có thể chồng nhau, không cộng thêm vào runtime. Thiếu bộ đếm để null.",
                   "counts": "Source paper_intervals chứa lịch sử lũy kế; khử theo cohort/attempt_id/arxiv_id trên toàn MSSV. Không suy số bài validation/normalization/export từ số ID cấu hình.",
                   "timing_cleanup": "Thời gian từng ID bỏ dòng in_progress chưa có wall (bài dở khi VM dừng, đo lại ở attempt sau) và tính 0 giây cho revision blocked không gửi request; số dòng ghi ở timing_cleanup.",
                   "output_size": "official + gói archive cohort cuối; archive lấy từ manifest official nếu có, không thì từ danh sách tệp Drive chỉ đọc (rclone lsjson).",
                   "testbed": "Chỉ COLAB_CPU khi có bằng chứng môi trường tường minh cho Colab và CPU. Linux/cpu_count/đường dẫn /content không chứng nhận testbed.",
                   "execution_mode": "resume từ effective_resume hoặc trạng thái bắt đầu có dữ liệu; cold cần starting_state_empty=true và phiên đầu trong session_index. Cờ configuration.resume chỉ bật khả năng resume, không chứng minh cold/resume thực tế.",
               }}
    return payload, sessions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--archive-listing-dir", type=Path, default=None,
                        help="Thư mục <MSSV>.json (rclone lsjson 01_archives, chỉ đọc) cho kích thước archive cuối")
    args = parser.parse_args(argv)
    base, destination = args.base_dir.resolve(), args.output_dir.resolve()
    if destination == base or base in destination.parents:
        parser.error("Thư mục kết quả phải nằm ngoài dữ liệu đầu vào chỉ đọc.")
    log = base / "evidence_copy.log"
    completed = [] if not log.is_file() else [
        line.split() for line in log.read_text(encoding="utf-8").splitlines()
    ]
    def copy_done(parts: list[str]) -> bool:
        # "24120260 done", "24120260 done N files", or the same followed by "rc=0 <UTC time>".
        if parts == ["24120260", "done"]:
            return True
        if len(parts) < 4 or parts[:2] != ["24120260", "done"] or not parts[2].isdigit() or parts[3] != "files":
            return False
        tail = parts[4:]
        return not tail or (tail[0] == "rc=0" and len(tail) <= 2)

    if not any(copy_done(parts) for parts in completed):
        print("INCOMPLETE: evidence_copy.log chưa có dòng 24120260 done; chưa tổng hợp dữ liệu đang copy.")
        return 2
    payload, sessions = aggregate(base, args.archive_listing_dir)
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "m1_benchmark.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    with (destination / "m1_benchmark_sessions.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for row in sessions:
            writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
                             for k, v in row.items() if k in CSV_FIELDS})
    print(json.dumps({"status": payload["status"], "session_count": len(sessions),
                      "output_dir": str(destination)}, ensure_ascii=False))
    return 0 if payload["status"] == "COMPLETE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
