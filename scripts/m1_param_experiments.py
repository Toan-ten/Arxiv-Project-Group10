"""Thí nghiệm tham số M1 riêng biệt; mặc định chỉ in kế hoạch, không gọi mạng.

Quy tắc đăng ký trước: chỉ so các lượt đủ dữ liệu, đa tập khớp baseline,
không tăng 429/lỗi; chọn trung vị wall time nhỏ nhất. Cải thiện <5% giữ
giá trị hiện tại. Cần ít nhất hai lượt xác nhận để kết luận. E4 chỉ đọc bằng chứng, tuyệt đối không phát lại request.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import inspect
import json
import math
import os
from pathlib import Path
import platform
import re
import random
import statistics
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import s2_batch, semantic_scholar as s2
from src.m1_phase_modules.s2_phase import S2_DEFAULTS, run_m1_s2_member

S2_RETRY = {key: S2_DEFAULTS[key] for key in
            ("max_attempts", "max_retry_wait", "backoff_base", "backoff_cap")}

# Lấy chính default của API production, không sao chép chính sách trong script.
_RESUME_DEFAULTS = inspect.signature(run_m1_s2_member).parameters
AUTO_RESUME = {name: _RESUME_DEFAULTS["auto_resume_429_" + name].default for name in (
    "max_per_cohort", "max_per_session", "cooldown_min_seconds", "cooldown_max_seconds",
)}


class ResumeCampaign:
    """Giữ seed và số lượt resume dùng chung cho mọi trial của chiến dịch."""

    def __init__(self, seed: int | None = None):
        self.seed = random.SystemRandom().getrandbits(64) if seed is None else seed
        self.rng = random.Random(self.seed)
        self.auto_resume_count = 0

IDS = tuple(f"2501.{number:05d}" for number in range(2642, 2842))
E2_SIZES = (20, 50, 100, 250, 500)
CURRENT = {"e2": "100"}
RULE = "median wall time; >=2 confirmation runs; complete matching multisets; no increased 429/errors; <5% keeps current"
TRIAL = ContextVar("experiment_trial", default=None)
CALL = ContextVar("experiment_call", default=None)


def canonical(value: object) -> str:
    """Biểu diễn ổn định dùng cho checksum và đa tập."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def file_sha(path: Path) -> str:
    """Băm theo khối để không nạp toàn bộ source vào RAM."""
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def write_json(path: Path, value: object) -> None:
    """Ghi JSON UTF-8; bên gọi quản lý thư mục đầu ra mới."""
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def ratio(numerator: int | float, denominator: int | float, unit: str) -> dict:
    """Tỷ lệ luôn giữ số đếm và đơn vị; mẫu số 0 trả null."""
    return dict(numerator=numerator, denominator=denominator, unit=unit,
                value=numerator / denominator if denominator else None)


def utc() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def environment() -> dict:
    """Chỉ thu thông tin môi trường thuộc danh sách cho phép, không đọc secrets."""
    import psutil
    root = Path(__file__).resolve().parents[1]
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=root, text=True))
    cpu = platform.processor() or platform.machine()
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        cpu = next((line.split(":", 1)[1].strip() for line in cpuinfo.read_text().splitlines()
                    if line.startswith("model name") and ":" in line), cpu)
    return dict(cpu=cpu, cpu_count=os.cpu_count(), ram_bytes=psutil.virtual_memory().total,
                python=sys.version, platform=platform.platform(), commit=commit, dirty=dirty,
                script_sha256=file_sha(Path(__file__)), captured_at=utc(),
                sample_ids=list(IDS), sample_sha256=digest(IDS), rule=RULE)


class SafeStop(BaseException):
    """Dừng xuyên các client vốn bắt Exception để không phát thêm tải."""


class Gate:
    """Một kết nối/provider; khoảng nghỉ tính từ lúc đóng response trước."""

    def __init__(self, interval: float, stop: threading.Event, deadline: float,
                 limit: int | None = None, clock=None, sleep=None):
        if not math.isfinite(interval) or interval < 1:
            raise ValueError("Invalid interval")
        self.interval, self.stop, self.deadline = interval, stop, deadline
        self.limit, self.clock, self.sleep = limit, clock or time.monotonic, sleep or time.sleep
        self.lock = threading.Lock()
        self.ready = 0.0
        self.count = 0

    def enter(self) -> None:
        self.lock.acquire()
        try:
            while True:
                if self.stop.is_set():
                    raise SafeStop("provider_stop")
                if self.clock() >= self.deadline or self.ready >= self.deadline:
                    raise SafeStop("time_budget")
                if self.limit is not None and self.count >= self.limit:
                    raise SafeStop("request_budget")
                delay = self.ready - self.clock()
                if delay <= 0:
                    break
                self.sleep(min(delay, 0.5))
            self.count += 1
        except BaseException:
            self.lock.release()
            raise

    def leave(self, retry_after: float = 0) -> None:
        self.ready = max(self.ready, self.clock() + max(self.interval, retry_after))
        self.lock.release()


def retry_seconds(value: object, now: float) -> float | None:
    """Đọc Retry-After dạng số hoặc HTTP-date, không lưu chuỗi tùy ý."""
    if type(value) in (int, float):
        return float(value) if math.isfinite(value) and value >= 0 else None
    if not isinstance(value, str) or len(value) > 128:
        return None
    try:
        if re.fullmatch(r"[0-9]+", value.strip()):
            delay = float(value)
        else:
            stamp = parsedate_to_datetime(value)
            delay = stamp.timestamp() - now
        return max(0.0, delay) if math.isfinite(delay) else None
    except (ValueError, TypeError, OverflowError):
        return None


class LoggedResponse:
    def __init__(self, response, owner, row):
        self.response, self.owner, self.row = response, owner, row
        self.headers, self.status = response.headers, response.status
        self.closed = False
        self.hasher = hashlib.sha256()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def read(self, *args):
        data = self.response.read(*args)
        self.row["bytes"] += len(data)
        self.hasher.update(data)
        return data

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.response.close()
        finally:
            self.row["body_sha256"] = self.hasher.hexdigest()
            self.owner.finish(self.row)


class LoggedOpener:
    """Bọc transport tạm thời, không sửa tệp runtime."""

    def __init__(self, opener, service: str, gate: Gate):
        self.opener, self.service, self.gate = opener, service, gate

    def open(self, request, timeout=30):
        call = CALL.get()
        if call and call.get("terminal"):
            raise SafeStop("terminal_request_error")
        self.gate.enter()
        trial = TRIAL.get()
        call = CALL.get()
        if trial is None or call is None:
            self.gate.leave()
            raise RuntimeError("HTTP requires an experiment context")
        signature = digest([request.full_url, (request.data or b"").hex(), request.get_header("Range")])
        call["attempts"][signature] += 1
        parts = urlsplit(request.full_url)
        batch_count = None
        if request.data:
            batch_count = len(json.loads(request.data).get("ids", []))
        row = dict(service=self.service, endpoint=parts.path, method=request.get_method(),
                   t_start=utc(), t_end=None, start_monotonic=self.gate.clock(),
                   end_monotonic=None, status=None, bytes=0, retry_after=None,
                   attempt=call["attempts"][signature], call_id=call["id"],
                   range_request=request.get_header("Range") is not None,
                   batch_ids_count=batch_count, error=None)
        try:
            response = self.opener.open(request, timeout=timeout)
        except HTTPError as exc:
            row["status"] = exc.code
            row["retry_after"] = retry_seconds(exc.headers.get("Retry-After") if exc.headers else None, time.time())
            failure = LoggedHTTPError(exc, self, row)
            # Giữ 429 cho client production xử lý; 403 chặn ngay.
            if exc.code == 403:
                failure.close()
                raise SafeStop(f"http_{exc.code}") from None
            raise failure from None
        except BaseException as exc:
            row["error"] = type(exc).__name__
            self.finish(row)
            raise
        row["status"] = response.status if type(response.status) is int and 100 <= response.status <= 599 else None
        row["retry_after"] = retry_seconds(response.headers.get("Retry-After"), time.time())
        wrapped = LoggedResponse(response, self, row)
        if response.status == 403:
            wrapped.close()
            raise SafeStop(f"http_{response.status}")
        return wrapped

    def finish(self, row: dict) -> None:
        row.update(t_end=utc(), end_monotonic=self.gate.clock())
        if row["status"] == 403:
            self.gate.stop.set()
        call = CALL.get()
        call["last"] = row
        retryable = row["status"] is None or row["status"] == 429 or row["status"] >= 500
        maximum = S2_RETRY["max_attempts"]
        call["terminal"] = retryable and row["attempt"] >= maximum
        row["retry_wait_seconds"] = 0.0
        try:
            TRIAL.get().event(row)
        except BaseException:
            self.gate.stop.set()
            raise SafeStop("evidence_write_error") from None
        finally:
            self.gate.leave(row["retry_after"] or 0)


class LoggedHTTPError(HTTPError):
    """Giữ việc đọc body lỗi của client trong cùng slot đo/pacing."""

    def __init__(self, original, owner, row):
        super().__init__(original.url, original.code, "HTTP failure", original.headers, None)
        self.body = LoggedResponse(original, owner, row)

    def read(self, *args):
        return self.body.read(*args)

    def close(self):
        body = getattr(self, "body", None)
        if body is not None:
            body.close()
        super().close()


@contextmanager
def logical_call(label: str):
    token = CALL.set({"id": label, "attempts": Counter()})
    try:
        yield
        last = CALL.get().get("last")
        if last and (last["status"] is None or last["status"] == 429 or last["status"] >= 500):
            raise SafeStop("terminal_request_error")
    finally:
        CALL.reset(token)


@contextmanager
def transports(s2_gate: Gate):
    """Chỉ bọc opener trong process thí nghiệm; khôi phục kể cả khi bị ngắt."""
    old_s2 = s2._opener
    original_sleep = time.sleep
    original_request_json = s2._request_json
    campaign = ResumeCampaign()

    def guarded_sleep(seconds):
        trial, call = TRIAL.get(), CALL.get()
        if trial is None or call is None:
            return original_sleep(seconds)
        row = call.get("last")
        retrying = (not call.get("cooldown") and row is not None
                    and (row["status"] is None or row["status"] == 429 or row["status"] >= 500))
        gate = s2_gate
        remaining = seconds
        # Limiter có thể chờ một phần rất nhỏ còn lại do sai số số thực.
        # Phải chuyển tiếp mọi delay dương để clock tiến tới lịch hẹn.
        while remaining > 0:
            if gate.stop.is_set():
                raise SafeStop("provider_stop")
            if gate.clock() >= gate.deadline:
                raise SafeStop("time_budget")
            part = min(remaining, 0.5, gate.deadline - gate.clock())
            started = gate.clock()
            try:
                original_sleep(part)
            finally:
                elapsed = max(0.0, gate.clock() - started)
                if retrying:
                    with trial.lock:
                        trial.retry_wait_seconds += elapsed
                        row["retry_wait_seconds"] += elapsed
                if call.get("cooldown"):
                    with trial.lock:
                        trial.cooldown_seconds += elapsed
            remaining -= part

    def resumable_request_json(*args, **kwargs):
        # Bọc từng request, kể cả batch split và từng trang references.
        # Client tự tạo _WaitBudget mới mỗi lần gọi; không phát lại cả pha.
        trial, call = TRIAL.get(), CALL.get()
        if trial is None or call is None:
            return original_request_json(*args, **kwargs)
        scope = trial.resume_campaign
        if scope is None:
            scope = trial.resume_campaign = campaign
        while True:
            call["terminal"] = False
            call["attempts"].clear()
            result = original_request_json(*args, **kwargs)
            if result.get("http_status") != 429:
                return result
            if trial.auto_resume_count >= AUTO_RESUME["max_per_cohort"]:
                raise SafeStop("auto_resume_429_trial_limit")
            if scope.auto_resume_count >= AUTO_RESUME["max_per_session"]:
                raise SafeStop("auto_resume_429_campaign_limit")
            delay = max(
                scope.rng.uniform(AUTO_RESUME["cooldown_min_seconds"],
                                  AUTO_RESUME["cooldown_max_seconds"]),
                kwargs["limiter"].cooldown_remaining_seconds,
            )
            trial.auto_resume_count += 1
            scope.auto_resume_count += 1
            call["cooldown"] = True
            try:
                guarded_sleep(delay)
            finally:
                call["cooldown"] = False

    time.sleep = guarded_sleep
    s2._request_json = resumable_request_json
    s2._opener = LoggedOpener(old_s2, "s2", s2_gate)
    try:
        yield
    finally:
        s2._opener = old_s2
        time.sleep = original_sleep
        s2._request_json = original_request_json


def multiset(values: list) -> list:
    """Giữ bội số, bỏ thứ tự; không so provenance hay raw quan hệ ngoài M1."""
    return sorted(Counter(canonical(value) for value in values).items())


class Trial:
    def __init__(self, root: Path, number: int, experiment: str, config: str, stage="confirmation", resume_campaign=None):
        self.path = root / f"{number:02d}-{config}"
        self.path.mkdir(exist_ok=False)
        self.experiment, self.config, self.stage = experiment, config, stage
        self.requests = []
        self.content = {"metadata": {}, "enrichment_metadata": {}, "references": {}}
        self.counts = Counter({name: 0 for name in (
            "s2_ids_matched", "s2_not_found", "s2_resolved", "references_complete",
            "references_items", "fallback_papers", "truncated_papers", "splits", "data_errors",
        )})
        self.lock = threading.Lock()
        self.phase_seconds = {}
        self.status = "COMPLETE"
        self.retry_wait_seconds = 0.0
        self.cooldown_seconds = 0.0
        self.auto_resume_count = 0
        self.resume_campaign = resume_campaign

    def event(self, row: dict) -> None:
        with self.lock:
            with (self.path / "requests.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(canonical(row) + "\n")
                stream.flush()
            self.requests.append(row)

    def add_count(self, name: str, amount: int = 1) -> None:
        """Cập nhật số đếm của lượt thí nghiệm."""
        with self.lock:
            self.counts[name] += amount

    def scholar(self, identifiers: tuple | list, size: int, limiter: s2.RateLimiter, metadata=True) -> None:
        if metadata:
            began = time.monotonic()
            with logical_call("metadata"):
                rows = s2.fetch_metadata(list(identifiers), batch_size=size, limiter=limiter, **S2_RETRY)
            write_json(self.path / "metadata.json", rows)
            for row in rows:
                identifier = row["arxiv_id"]
                self.content["metadata"][identifier] = dict(status=row["status"], paper=row.get("paper"))
                if row["status"] not in {"found", "not_found"}:
                    self.add_count("data_errors", 1)
            self.phase_seconds["metadata"] = time.monotonic() - began
        began = time.monotonic()
        with logical_call("enrichment"):
            enriched = s2_batch.fetch_enrichment(list(identifiers), batch_size=size, limiter=limiter,
                                                **S2_RETRY,
                                                on_split=lambda reason: self.add_count("splits"))
        for row in enriched:
            meta = row["metadata"]
            identifier = meta["arxiv_id"]
            refs = row["references"]
            self.content["enrichment_metadata"][identifier] = dict(status=meta["status"], paper=meta.get("paper"))
            if not metadata:
                self.content["metadata"][identifier] = dict(status=meta["status"], paper=meta.get("paper"))
            if meta["status"] == "not_found":
                self.counts["s2_not_found"] += 1
                self.counts["s2_resolved"] += 1
                self.content["references"][identifier] = dict(status="not_found", items=[])
                continue
            if meta["status"] != "found":
                self.add_count("data_errors", 1)
                continue
            self.counts["s2_ids_matched"] += 1
            if refs is None:
                self.add_count("fallback_papers", 1)
                fallback = meta.get("batch_fallback", {})
                expected = (meta.get("paper") or {}).get("referenceCount")
                nested = fallback.get("references")
                if isinstance(nested, list) and type(expected) is int and len(nested) < expected:
                    self.add_count("truncated_papers", 1)
                with logical_call(f"references-{identifier}"):
                    refs = s2.fetch_references(identifier, fields=s2_batch.PAPER_REFERENCE_FIELDS,
                                               limiter=limiter, **S2_RETRY)
                row["references"] = refs
            items = [{key: item.get(key) for key in s2._REFERENCE_ITEM_FIELDS} for item in refs["items"]]
            self.content["references"][identifier] = dict(status=refs["status"], items=multiset(items))
            count = (meta.get("paper") or {}).get("referenceCount")
            count_agrees = type(count) is int and count >= 0 and count == len(items)
            if refs["coverage"]["complete"] and count_agrees:
                self.add_count("references_complete", 1)
                self.counts["s2_resolved"] += 1
            else:
                self.add_count("data_errors", 1)
            self.add_count("references_items", len(items))
        write_json(self.path / "enrichment.json", enriched)
        self.phase_seconds["enrichment"] = time.monotonic() - began

    def finish(self, wall: float) -> dict:
        with (self.path / "requests.jsonl").open("w", encoding="utf-8") as stream:
            for row in self.requests:
                stream.write(canonical(row) + "\n")
        write_json(self.path / "content.json", self.content)
        statuses = Counter(row["status"] for row in self.requests)
        errors = sum(row["status"] is None or row["status"] >= 400 for row in self.requests)
        data_errors = self.counts["data_errors"]
        if self.counts["s2_resolved"] != 200:
            data_errors += 1
        self.counts["data_errors"] = data_errors
        result = dict(schema_version=1, experiment=self.experiment, config=self.config, stage=self.stage,
                      status=self.status, complete=self.status == "COMPLETE" and data_errors == 0,
                      wall_seconds=wall, retry_wait_seconds=self.retry_wait_seconds, phase_seconds=self.phase_seconds,
                      cooldown_seconds=self.cooldown_seconds, auto_resume_count=self.auto_resume_count,
                      auto_resume_seed=self.resume_campaign.seed if self.resume_campaign else None,
                      auto_resume_policy=AUTO_RESUME,
                      counts=dict(self.counts), requests=len(self.requests), http_429=statuses[429],
                      http_errors=errors, data_errors=data_errors,
                      response_bytes=sum(row["bytes"] for row in self.requests),
                      references_complete=ratio(self.counts["references_complete"], self.counts["s2_ids_matched"], "papers/papers found by S2"),
                      s2_coverage=ratio(self.counts["s2_resolved"], 200, "S2 resolved IDs/sample IDs"),
                      content_sha256=digest(self.content),
                      artifact_sha256={str(path.relative_to(self.path)): file_sha(path)
                                       for path in sorted(self.path.rglob("*")) if path.is_file()},
                      rule=RULE)
        write_json(self.path / "result.json", result)
        return result


def choose(rows: list[dict], current: str) -> dict:
    """Áp quy tắc đăng ký trước trên các lượt confirmation, không bỏ lượt lỗi."""
    groups = defaultdict(list)
    for row in rows:
        if row.get("stage") == "confirmation":
            groups[row["config"]].append(row)
    baseline = groups.get(current, [])
    if len(baseline) < 2 or any(not row.get("complete") for row in baseline):
        return dict(selected=current, status="INCOMPLETE", reason="baseline_needs_two_complete_runs", rule=RULE)
    expected = {row["content_sha256"] for row in baseline}
    if len(expected) != 1:
        return dict(selected=current, status="INCOMPLETE", reason="baseline_content_changed", rule=RULE)
    base_wall = statistics.median(row["wall_seconds"] for row in baseline)
    eligible = {}
    for config, trials in groups.items():
        if len(trials) < 2 or any(not row.get("complete") or row["content_sha256"] not in expected for row in trials):
            continue
        # So cả trung bình số lỗi/lượt lẫn cực đại; không chia cho số request
        # vì cấu hình batch lớn có ít request hơn trên cùng 200 ID.
        if any(statistics.mean(row[key] for row in trials) > statistics.mean(row[key] for row in baseline)
               or max(row[key] for row in trials) > max(row[key] for row in baseline)
               for key in ("http_429", "http_errors", "data_errors")):
            continue
        eligible[config] = statistics.median(row["wall_seconds"] for row in trials)
    best = min(eligible, key=eligible.get) if eligible else current
    improvement = (base_wall - eligible.get(best, base_wall)) / base_wall if base_wall > 0 else None
    selected = best if improvement is not None and improvement >= 0.05 - 1e-12 else current
    return dict(selected=selected, status="EVALUATED", median_wall_seconds=eligible,
                improvement=ratio(base_wall - eligible.get(best, base_wall), base_wall, "seconds/seconds"),
                reason="at_least_5_percent" if selected != current else "keep_current", rule=RULE)


def plan(experiment: str, batch_sizes=None) -> dict:
    """Ước lượng request S2 trước khi chạy, chưa tính split/fallback."""
    if experiment != "e2":
        raise ValueError("Only e2 supports an execution plan")
    sizes = batch_sizes or E2_SIZES
    calls = sum(math.ceil(200 / size) for size in sizes)
    return dict(experiment=experiment, sample_ids=list(IDS), rule=RULE,
                batch_sizes=list(sizes), s2_primary_requests=4 * calls,
                estimated_minutes="2–12",
                note="E2 250/500 both send 200 IDs; no evidence for full 250/500 batches. References fallback may exceed estimate.")


def run_experiment(args) -> int:
    """Chạy một chiến dịch độc lập, giữ limiter xuyên mọi lượt trong chiến dịch."""
    sizes = getattr(args, "batch_sizes", None)
    run_plan = plan(args.command, sizes)
    print(json.dumps(run_plan, ensure_ascii=False, indent=2), flush=True)
    if not args.execute:
        return 0
    if not os.environ.get("SEMANTIC_SCHOLAR_API_KEY", "").strip():
        raise ValueError("SEMANTIC_SCHOLAR_API_KEY is required")
    args.output.mkdir(parents=True, exist_ok=False)
    write_json(args.output / "env.json", environment())
    write_json(args.output / "plan.json", run_plan)
    stop = threading.Event()
    deadline = time.monotonic() + args.max_seconds
    scholar_gate = Gate(S2_DEFAULTS["min_interval"], stop, deadline)
    limiter = s2.RateLimiter(min_interval=S2_DEFAULTS["min_interval"], max_requests_per_window=None)
    results = []
    resume_campaign = ResumeCampaign()
    aborted = False
    confirmation = dict(status="not_applicable")

    def perform(config, stage="confirmation"):
        nonlocal aborted
        trial = Trial(args.output, len(results) + 1, args.command, str(config), stage, resume_campaign)
        token = TRIAL.set(trial)
        started = time.monotonic()
        try:
            trial.scholar(IDS, int(config), limiter)
        except SafeStop as exc:
            trial.status = str(exc)
            aborted = True
            stop.set()
        except KeyboardInterrupt:
            trial.status = "interrupted"
            aborted = True
            stop.set()
        except Exception:
            trial.status = "local_error"
            aborted = True
            stop.set()
        finally:
            TRIAL.reset(token)
            results.append(trial.finish(time.monotonic() - started))
            print(canonical({key: results[-1][key] for key in
                             ("experiment", "config", "stage", "status", "wall_seconds", "counts")}), flush=True)

    with transports(scholar_gate):
        for config in list(sizes) + list(reversed(sizes)):
            perform(config)
            if aborted:
                break
    write_json(args.output / "campaign.json", dict(experiment=args.command, confirmation=confirmation,
                                                  aborted=aborted, auto_resume_count=resume_campaign.auto_resume_count,
                                                  auto_resume_seed=resume_campaign.seed, auto_resume_policy=AUTO_RESUME,
                                                  s2_requests=scholar_gate.count))
    summary = summarize(args.output)
    write_json(args.output / "summary.json", summary)
    return 2 if aborted else 0


def run_notebook_experiments(repo: Path, output: Path, deadline: float) -> dict:
    """Chạy E2 trên Colab, lưu trạng thái và hiện log tiến trình con."""
    output.mkdir(parents=True, exist_ok=False)
    statuses = {}
    write_json(output / "run_status.json", statuses)
    for experiment in ("e2",):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            statuses[experiment] = dict(status="time_budget")
        else:
            result = subprocess.run(
                [sys.executable, str(repo / "scripts/m1_param_experiments.py"), experiment,
                 "--output", str(output / experiment), "--execute", "--max-seconds", str(remaining)],
                cwd=repo, check=False, capture_output=True, text=True)
            print(result.stdout[-20000:], flush=True)
            print(result.stderr[-20000:], file=sys.stderr, flush=True)
            statuses[experiment] = dict(status="completed" if result.returncode == 0 else "stopped",
                                        returncode=result.returncode)
        write_json(output / "run_status.json", statuses)
    write_json(output / "summary.json", summarize(output))
    return statuses


def verify_trial(path: Path) -> dict:
    """Kiểm checksum và đọc lại content thay vì tin chữ ký trong result."""
    result = json.loads(path.read_text(encoding="utf-8"))
    valid = True
    for name, expected in result.get("artifact_sha256", {}).items():
        target = path.parent / name
        if (Path(name).is_absolute() or ".." in Path(name).parts or target.is_symlink()
                or not target.is_file() or not target.resolve().is_relative_to(path.parent.resolve())):
            valid = False
        elif file_sha(target) != expected:
            valid = False
    content = path.parent / "content.json"
    if not content.is_file() or digest(json.loads(content.read_text(encoding="utf-8"))) != result["content_sha256"]:
        valid = False
    if not result.get("artifact_sha256") or "content.json" not in result["artifact_sha256"]:
        valid = False
    result["checksums_valid"] = valid
    result["complete"] = bool(result["complete"] and valid)
    result["trial"] = str(path.parent)
    return result


def summarize(root: Path) -> dict:
    """Tổng hợp ngoại tuyến; thiếu lượt hoặc nội dung lệch luôn giữ mặc định."""
    rows, invalid = [], []
    for path in sorted(root.rglob("result.json")):
        try:
            rows.append(verify_trial(path))
        except (ValueError, KeyError, TypeError, OSError):
            invalid.append(str(path))
    selections = {}
    for experiment, current in CURRENT.items():
        subset = [row for row in rows if row["experiment"] == experiment]
        selections[experiment] = choose(subset, current)
        if experiment == "e2":
            for phase, default in (("metadata", "50"), ("enrichment", "100")):
                phase_rows = [dict(row, wall_seconds=row["phase_seconds"][phase]) for row in subset
                              if phase in row.get("phase_seconds", {})]
                selections[f"e2_{phase}"] = choose(phase_rows, default)
    return dict(schema_version=1, status="COMPLETE" if rows and not invalid and all(row["complete"] for row in rows) else "INCOMPLETE",
                rows=rows, invalid_results=invalid, selections=selections, rule=RULE,
                note="COMPLETE describes observed trials, not all planned experiments. 250/500 are both effective size 200.")


def walk_events(value):
    """Chỉ nhận bản ghi có thời điểm request; không biến tổng phiên thành HTTP."""
    if isinstance(value, dict):
        if ("request_started_at_utc" in value or "t_start" in value) and ("http_status" in value or "status" in value):
            yield value
        else:
            for child in value.values():
                yield from walk_events(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk_events(child)


def timestamp(value):
    try:
        if isinstance(value, (float, int)) and not isinstance(value, bool):
            return float(value) if math.isfinite(value) else None
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.timestamp() if stamp.tzinfo is not None else None
    except (ValueError, TypeError, AttributeError, OverflowError):
        return None


def analyze_e4(inputs: list[Path], output: Path) -> dict:
    """Đọc log có sẵn, so lịch chờ giả định; không suy ra tốc độ phản thực."""
    output.mkdir(parents=True, exist_ok=False)
    records, sources, seen, event_keys = [], [], set(), set()
    duplicate_events = 0
    missing_inputs = [str(path) for path in inputs if not path.exists()]
    invalid_files, no_events = 0, 0
    for supplied in inputs:
        paths = sorted(supplied.rglob("*")) if supplied.is_dir() else [supplied]
        for path in paths:
            if not path.is_file() or path.suffix not in {".json", ".jsonl"}:
                continue
            try:
                raw = path.read_bytes()
            except OSError:
                invalid_files += 1
                continue
            source_hash = hashlib.sha256(raw).hexdigest()
            if source_hash in seen:
                continue
            seen.add(source_hash)
            try:
                text = raw.decode("utf-8")
                values = (json.loads(line) for line in text.splitlines() if line.strip()) if path.suffix == ".jsonl" else [json.loads(text)]
                count = 0
                for value in values:
                    for event in walk_events(value):
                        start = timestamp(event.get("t_start", event.get("request_started_at_utc")))
                        end = timestamp(event.get("t_end", event.get("response_received_at_utc")))
                        status = event.get("http_status", event.get("status"))
                        if start is None or status is not None and (type(status) is not int or not 100 <= status <= 599):
                            continue
                        count += 1
                        endpoint = event.get("endpoint") or ""
                        service = event.get("service")
                        if not isinstance(service, str) or service not in {"arxiv", "s2"}:
                            service = "arxiv" if isinstance(endpoint, str) and "arxiv.org" in endpoint else "unknown"
                        attempt = event.get("attempt")
                        attempt = attempt if type(attempt) is int and attempt > 0 else None
                        key = (start, end, status, attempt, service)
                        if key in event_keys:
                            duplicate_events += 1
                            continue
                        event_keys.add(key)
                        observed_wait = event.get("retry_wait_seconds")
                        observed_wait = observed_wait if type(observed_wait) in (int, float) and math.isfinite(observed_wait) and observed_wait >= 0 else None
                        records.append(dict(t_start=start, t_end=end, status=status, service=service,
                                            end_basis="body_closed" if event.get("t_end") is not None else "headers_received",
                                            attempt=attempt, source_sha256=source_hash,
                                            retry_after=retry_seconds(event.get("retry_after"), end or start),
                                            observed_wait_seconds=observed_wait))
                sources.append(dict(path=str(path), sha256=source_hash, events=count))
                no_events += count == 0
            except (ValueError, OSError, UnicodeError):
                invalid_files += 1
    schedule, spent = [], 0.0
    for attempt in range(1, 30):
        wait = min(8 * ((1 + math.sqrt(5)) / 2) ** (attempt - 1), 60)
        if spent + wait > 300:
            break
        schedule.append(wait)
        spent += wait
    delays, gaps = [], []
    streams = defaultdict(list)
    for event in records:
        streams[(event["source_sha256"], event["service"])].append(event)
    for stream in streams.values():
        stream.sort(key=lambda row: row["t_start"])
        spent = 0.0
        for index, event in enumerate(stream):
            if event["status"] != 429:
                spent = 0.0
                continue
            attempt = event["attempt"] if type(event["attempt"]) is int and event["attempt"] > 0 else 1
            modeled = max(min(8 * ((1 + math.sqrt(5)) / 2) ** min(attempt - 1, 100), 60), event["retry_after"] or 0)
            spent += modeled
            delays.append(dict(source_sha256=event["source_sha256"], attempt=attempt,
                               planned_seconds=modeled, cumulative_seconds=spent, exceeds_budget=spent > 300,
                               observed_wait_seconds=event["observed_wait_seconds"]))
            if event["t_end"] is not None and index + 1 < len(stream):
                gap = stream[index + 1]["t_start"] - event["t_end"]
                if gap >= 0:
                    gaps.append(dict(seconds=gap, retry_after=event["retry_after"], timing_basis=event["end_basis"]))
    with (output / "observed_requests.jsonl").open("w", encoding="utf-8") as stream:
        for row in records:
            stream.write(canonical(row) + "\n")
    completion_gaps = [gap for gap in gaps if gap["timing_basis"] == "body_closed"]
    result = dict(status="OBSERVATIONAL" if records else "INCOMPLETE", request_records=len(records),
                  missing_inputs=missing_inputs, unknown_http_status=sum(row["status"] is None for row in records),
                  http_429=ratio(sum(row["status"] == 429 for row in records), len(records), "HTTP 429/request records"),
                  invalid_files=invalid_files, files_without_request_events=no_events, sources=sources,
                  duplicate_events=duplicate_events, observed_429_successor_gaps=gaps,
                  cooldown_observation={str(seconds): ratio(sum(gap["seconds"] >= seconds for gap in completion_gaps), len(completion_gaps), "gaps >= cooldown/known body-completion gaps after 429") for seconds in (300, 600)},
                  policy=dict(base_seconds=8, cap_seconds=60, wait_budget_seconds=300, jitter_seconds=[0, 1],
                              no_jitter_schedule=schedule, no_jitter_total_seconds=sum(schedule),
                              cooldown_seconds=[300, 600]), modeled_429_delays=delays,
                  script_sha256=file_sha(Path(__file__)), analyzed_at=utc(),
                  limitations="No requests replayed. Jitter/Retry-After can consume budget earlier. Identical files/events deduplicated. Successor gaps only within one file/provider. Legacy response_received is header receipt, not body completion; excluded from cooldown verification. No counterfactual wall time or automatic recommendation.")
    write_json(output / "summary.json", result)
    return result


def main(argv=None) -> int:
    """CLI; chỉ --execute mới bật các thí nghiệm gọi dịch vụ."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("e2",):
        sub = commands.add_parser(name)
        sub.add_argument("--output", type=Path, required=True)
        sub.add_argument("--execute", action="store_true")
        sub.add_argument("--max-seconds", type=float, default=4500)
        choices = E2_SIZES
        sub.add_argument("--batch-sizes", type=int, nargs="+", choices=choices, default=list(choices))
    e4 = commands.add_parser("e4")
    e4.add_argument("--input", type=Path, nargs="+", default=[])
    e4.add_argument("--output", type=Path, required=True)
    summary = commands.add_parser("summarize")
    summary.add_argument("--input", type=Path, required=True)
    summary.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "e4":
        analyze_e4(args.input, args.output)
        return 0
    if args.command == "summarize":
        write_json(args.output, summarize(args.input))
        return 0
    if not math.isfinite(args.max_seconds) or args.max_seconds <= 0:
        parser.error("--max-seconds must be positive and finite")
    if args.command == "e2":
        required = {50, 100}
        if len(args.batch_sizes) != len(set(args.batch_sizes)) or not required.issubset(args.batch_sizes):
            parser.error("Unique batch sizes must include the current baseline(s)")
    return run_experiment(args)


if __name__ == "__main__":
    raise SystemExit(main())
