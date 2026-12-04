"""Các batch tuần tự kèm log kiểm toán bền vững; chỉ `CorpusStorage` mới xác minh source.

Một tiến trình/một writer. Import module này không thực hiện I/O hay gọi mạng.
"""
from collections.abc import Iterable, Iterator
import copy
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
import time
from datetime import datetime
from typing import Callable
from uuid import uuid4

from src.m1.common import utc_now_iso
from src.m1.arxiv import client as arxiv_client
from src.m1.runtime import paper_pipeline as pipeline
from src.m1.runtime import http_metrics
from src.m1.storage.corpus import CorpusStorage, _atomic_json, _pairs


class BatchError(ValueError):
    """Đầu vào không hợp lệ, định nghĩa batch thay đổi hoặc lịch sử chạy không hợp lệ."""


class BatchLogError(RuntimeError):
    """Ghi log bắt buộc thất bại; không được phép gửi yêu cầu cho bài nào nữa."""


_now = utc_now_iso


def _safe(path):
    path = Path(path).expanduser().absolute()
    for part in (path, *path.parents):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise BatchError("Links/junctions are not allowed in log paths")
    if path.exists():
        info = path.stat()
        if not (stat.S_ISDIR(info.st_mode) or
                stat.S_ISREG(info.st_mode) and info.st_nlink == 1):
            raise BatchError("Unsafe log path")
    return path.resolve()


def _read(path):
    try:
        path = _safe(path)
        if not path.is_file():
            raise BatchError("Missing run log")
        with path.open(encoding="utf-8") as stream:
            def nonfinite(value):
                raise BatchError("Nonfinite run log")
            value = json.load(stream, object_pairs_hook=_pairs, parse_constant=nonfinite)
        if not isinstance(value, dict):
            raise BatchError("Run log must be an object")
        return value
    except (OSError, UnicodeError, ValueError) as exc:
        raise BatchError("Cannot read valid run log: " + path.name) from exc


def _save(path, value):
    try:
        _atomic_json(_safe(path), value)
    except Exception as exc:
        raise BatchLogError("Mandatory run log write failed") from exc


def check_arxiv_cooldown(log_root):
    """Đọc mốc cooldown toàn nhà cung cấp trên các batch trước mọi thao tác ghi hoặc gọi mạng.

    Các lượt chạy cũ không có danh sách sự kiện tùy chọn vẫn đọc được. Bằng chứng mới
    không hợp lệ sẽ fail-closed; không tự sửa hay ghi đè log/checkpoint.
    """
    root = _safe(log_root)
    latest = None
    for path in sorted(root.glob("*/attempts/*.json")):
        value = _read(path)
        if "arxiv_http_requests" not in value:
            continue
        events = value["arxiv_http_requests"]
        _require(isinstance(events, list))
        for event in events:
            try:
                _require(isinstance(event, dict))
                arxiv_client._parse_utc(event["request_started_at_utc"])
                http, received, raw = (event["http_status"], event["response_received_at_utc"],
                                       event["retry_after"])
                _require(http is None or type(http) is int and 100 <= http <= 599)
                _require(type(event["attempt"]) is int and event["attempt"] > 0)
                _require(raw is None or isinstance(raw, str))
                _require(event["endpoint"] is None or isinstance(event["endpoint"], str))
                if received is None:
                    _require(http is None and raw is None)
                else:
                    arxiv_client._parse_utc(received)
                deadline = event["cooldown_deadline_utc"]
                _require(deadline == arxiv_client._retry_deadline(raw, received))
                # Trường retry_once cũ (đã bỏ) không còn được ghi; log mang chúng là log cũ.
                _require(not {"retry_wait_source", "retry_wait_deadline_utc",
                              "retry_wait_seconds", "retry_429_decision"}.intersection(event))
                if deadline is not None:
                    date = arxiv_client._parse_utc(deadline)
                    if latest is None or date > latest:
                        latest = date
            except (KeyError, TypeError, ValueError, OverflowError):
                raise BatchError("Invalid arXiv HTTP audit evidence; preserve and review") from None
    if latest is not None and latest.timestamp() > time.time():
        raise arxiv_client.ArxivCooldownError(latest.isoformat().replace("+00:00", "Z"))


def _stats(rows):
    done = [row["result"] for row in rows if row["state"] == "processed"]
    discovery = {}
    source = {}
    statuses = {}
    for result in done:
        action = result["discovery"]["action"]
        discovery[action] = discovery.get(action, 0) + 1
        state = result["paper_status"] or "unknown"
        statuses[state] = statuses.get(state, 0) + 1
        for record in result["source"].values():
            action = record["action"]
            source[action] = source.get(action, 0) + 1
    return dict(
        selected_papers=len(rows), processed_papers=len(done),
        unprocessed_papers=len(rows) - len(done),
        discovery_actions=discovery, source_actions=source,
        paper_statuses=statuses,
        http_requests=None, http_errors=None,
        http_metrics_status="not_collected",
    )


def _require(condition):
    if not condition:
        raise BatchError("Invalid run history")


def _history(directory, batch_id, selection):
    history = []
    try:
        paths = sorted(directory.iterdir()) if directory.exists() else []
    except OSError as exc:
        raise BatchError("Cannot inspect attempt history") from exc
    for path in paths:
        if path.suffix != ".json":
            continue  # Giữ bằng chứng tạm do tiến trình ghi bị dừng đột ngột để lại.
        value = _read(path)
        try:
            _require(re.fullmatch(r"[0-9a-f]{32}", path.stem))
            _require(value["schema_version"] == 1 and value["batch_id"] == batch_id)
            _require(value["attempt_id"] == path.stem)
            _require(value["run_id"] == batch_id + "-" + path.stem)
            _require(type(value["attempt_number"]) is int and value["attempt_number"] > 0)
            _require(value["status"] in {"running", "finished", "stopped", "interrupted", "failed"})
            _require(isinstance(value["started_at"], str))
            datetime.fromisoformat(value["started_at"])
            _require((value["ended_at"] is None) == (value["status"] == "running"))
            if value["ended_at"] is not None:
                datetime.fromisoformat(value["ended_at"])
            _require(len(value["papers"]) == len(selection))
            for index, (row, pair) in enumerate(zip(value["papers"], selection)):
                _require(row["index"] == index)
                _require([row["mssv"], row["arxiv_id"]] == pair)
                _require(row["state"] in {"pending", "in_progress", "processed", "interrupted", "failed"})
                _require(row["result"] is None or isinstance(row["result"], dict))
                if row["state"] == "processed":
                    _require(isinstance(row["result"], dict))
            if value["status"] == "finished":
                _require(all(row["state"] == "processed" for row in value["papers"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise BatchError("Invalid attempt history: " + path.name) from exc
        history.append(value)
    history.sort(key=lambda value: value["attempt_number"])
    if [h["attempt_number"] for h in history] != list(range(1, len(history) + 1)):
        raise BatchError("Attempt history has missing or duplicate sequence numbers")
    return history


def _make_definition(
    validated: list[tuple[str, str]], corpus: Path, max_ids: int,
    versions: frozenset[str] | None, timeout: float, max_attempts: int,
    user_agent: str, revision_history: bool, discovery_batch_size: int,
    force_discovery_refresh: bool,
) -> dict:
    """Dựng định nghĩa chuẩn từ đầu vào đã được bên gọi kiểm tra."""
    definition = dict(
        input_pairs=[list(pair) for pair in validated],
        selection=[list(pair) for pair in validated[:max_ids]],
        corpus_root=os.path.normcase(str(corpus)), max_ids=max_ids,
        versions=None if versions is None else sorted(versions, key=lambda v: int(v[1:])),
        timeout=float(timeout), max_attempts=max_attempts, user_agent=user_agent,
    )
    if revision_history:
        definition["revision_history"] = True
    if discovery_batch_size > 1:
        definition["discovery_batch_size"] = discovery_batch_size
    if force_discovery_refresh:
        definition["force_discovery_refresh"] = True
    return definition


def run_batch(
    pairs, corpus_root, *, batch_id, max_ids, log_root, resume=False,
    versions=None, timeout=30.0, max_attempts=1,
    user_agent=arxiv_client.USER_AGENT, revision_history=None,
    should_stop=None, on_progress: Callable[[str, dict], None] | None = None,
    on_discovery_progress: Callable[[str, dict], None] | None = None,
    bbl_artifact_dir=None, discovery_batch_size=1, force_discovery_refresh=False,
):
    """Chạy `max_ids` cặp đầu tiên đã kiểm định, giữ nguyên thứ tự đầu vào.

    Batch đã tồn tại bắt buộc `resume=True`, kể cả lần chạy lại có chủ đích sau 403/429.
    Mỗi lần gọi đều kiểm lại qua `CorpusStorage`/checksum. Lỗi ghi log và ngắt tiến trình
    được nổi lên ngay; không tự retry vòng ngoài. `revision_history=None` bật lịch sử cho
    batch mới và kế thừa định nghĩa cũ (thiếu cờ nghĩa là legacy/tắt). Thay đổi tường minh
    cần `batch_id` mới; không ghi đè định nghĩa hay log cũ. Nếu truyền, `on_progress(event, summary)`
    chạy sau mỗi cập nhật bền vững theo bài; `on_discovery_progress(event, detail)` báo ranh giới
    request Atom.
    """
    with open_attempt(
        pairs, corpus_root, batch_id=batch_id, max_ids=max_ids, log_root=log_root,
        resume=resume, versions=versions, timeout=timeout,
        max_attempts=max_attempts, user_agent=user_agent,
        revision_history=revision_history, on_progress=on_progress,
        on_discovery_progress=on_discovery_progress,
        discovery_batch_size=discovery_batch_size,
        force_discovery_refresh=force_discovery_refresh,
    ) as attempt:
        attempt.summary = pipeline.run_selected(
            attempt.selection, attempt.corpus, run_id=attempt.run_id,
            timeout=timeout, max_attempts=max_attempts, user_agent=user_agent,
            versions=attempt.definition["versions"], on_progress=attempt.progress,
            on_discovery_progress=on_discovery_progress,
            revision_history=attempt.revision_history,
            bbl_artifact_dir=bbl_artifact_dir,
            discovery_batch_size=discovery_batch_size,
            force_discovery_refresh=force_discovery_refresh,
            should_stop=should_stop,
        )
    return copy.deepcopy(attempt.value)


@dataclass
class BatchAttempt:
    """Ngữ cảnh ghi attempt; bên gọi chịu trách nhiệm chạy các bài."""

    selection: list[list[str]]
    corpus: Path
    run_id: str
    definition: dict
    revision_history: bool
    progress: Callable[[str, dict], None]
    value: dict
    summary: dict | None = None


@contextmanager
def open_attempt(
    pairs: Iterable[tuple[str, str]], corpus_root: str | Path, *,
    batch_id: str, max_ids: int, log_root: str | Path, resume: bool = False,
    versions: Iterable[str] | None = None, timeout: float = 30.0,
    max_attempts: int = 1, user_agent: str = arxiv_client.USER_AGENT,
    revision_history: bool | None = None,
    on_progress: Callable[[str, dict], None] | None = None,
    on_discovery_progress: Callable[[str, dict], None] | None = None,
    discovery_batch_size: int = 1, force_discovery_refresh: bool = False,
) -> Iterator[BatchAttempt]:
    """Mở và chốt nhật ký bền vững, không tự điều phối xử lý bài."""
    if (not isinstance(batch_id, str) or
            re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", batch_id) is None or
            batch_id.upper() in {"CON", "PRN", "AUX", "NUL"} |
            {f"{prefix}{i}" for prefix in ("COM", "LPT") for i in range(1, 10)}):
        raise BatchError("Invalid batch_id")
    if type(max_ids) is not int or max_ids < 1:
        raise BatchError("max_ids must be a positive integer")
    if type(resume) is not bool:
        raise BatchError("resume must be bool")
    if revision_history is not None and type(revision_history) is not bool:
        raise BatchError("revision_history must be bool or None")
    if on_progress is not None and not callable(on_progress):
        raise BatchError("on_progress must be callable or None")
    if on_discovery_progress is not None and not callable(on_discovery_progress):
        raise BatchError("on_discovery_progress must be callable or None")
    if type(discovery_batch_size) is not int or not 1 <= discovery_batch_size <= 20:
        raise BatchError("discovery_batch_size must be from 1 to 20")
    if type(force_discovery_refresh) is not bool:
        raise BatchError("force_discovery_refresh must be bool")
    chosen_versions = pipeline._version_selection(versions)
    store = CorpusStorage(corpus_root)
    validated = pipeline._inputs(pairs, store, timeout, max_attempts, user_agent)
    selection = [list(pair) for pair in validated[:max_ids]]
    logs = _safe(log_root)
    corpus = store.root
    if logs == corpus or logs.is_relative_to(corpus) or corpus.is_relative_to(logs):
        raise BatchError("Log root and corpus root must be separate directories")
    check_arxiv_cooldown(logs)
    directory = _safe(logs / batch_id)
    manifest_path = directory / "batch.json"
    attempts = _safe(directory / "attempts")
    existing = _read(manifest_path) if directory.exists() else None
    if existing is not None and not isinstance(existing.get("definition"), dict):
        raise BatchError("Invalid batch definition")
    if revision_history is None:
        revision_history = existing["definition"].get("revision_history", False) if existing else True
    if type(revision_history) is not bool:
        raise BatchError("Invalid stored revision_history")
    definition = _make_definition(
        validated, corpus, max_ids, chosen_versions, timeout, max_attempts,
        user_agent, revision_history, discovery_batch_size, force_discovery_refresh,
    )
    if directory.exists():
        manifest = existing
        # Định nghĩa cũ có cấu hình S2 (pha arXiv từng gọi S2) không bằng định nghĩa mới.
        stored_def = copy.deepcopy(manifest.get("definition"))
        if (manifest.get("schema_version") != 1 or manifest.get("batch_id") != batch_id or
                stored_def != definition):
            raise BatchError("Batch definition changed; create a new batch_id")
        if not resume:
            raise BatchError("Existing batch requires an explicit resume=True")
        history = _history(attempts, batch_id, selection)
    else:
        if resume:
            raise BatchError("Cannot resume a missing batch")
        history = []
        try:
            directory.mkdir(parents=True, exist_ok=False)
        except OSError as exc:
            raise BatchLogError("Cannot create batch log directory") from exc
        _save(manifest_path, dict(
            schema_version=1, batch_id=batch_id, created_at=_now(), definition=definition,
        ))
    try:
        attempts.mkdir(exist_ok=True)
    except OSError as exc:
        raise BatchLogError("Cannot create attempt log directory") from exc
    attempt_id = uuid4().hex
    path = _safe(attempts / (attempt_id + ".json"))
    if path.exists():
        raise BatchError("Attempt ID collision")
    run_id = batch_id + "-" + attempt_id
    started = time.perf_counter()
    value = dict(
        schema_version=1, batch_id=batch_id, attempt_id=attempt_id, run_id=run_id,
        attempt_number=len(history) + 1, started_at=_now(), ended_at=None,
        wall_seconds=0.0, status="running", stopped=False, stop_reason=None, error=None,
        previous_incomplete_attempts=[
            h["attempt_id"] for h in history if h["status"] == "running"
        ],
        arxiv_http_requests=[],
        papers=[dict(
            index=index, mssv=pair[0], arxiv_id=pair[1], state="pending",
            started_at=None, ended_at=None, wall_seconds=None, result=None,
        ) for index, pair in enumerate(selection)],
    )
    paper_starts = {}
    metrics = http_metrics.HttpMetrics()

    def persist():
        value["wall_seconds"] = max(0.0, time.perf_counter() - started)
        value["stats"] = _stats(value["papers"])
        value["http_metrics"] = metrics.snapshot(complete=value["status"] != "running")
        total = value["http_metrics"]["total"]
        collected = value["http_metrics"]["status"] == "collected"
        value["stats"].update(
            http_requests=total["attempts"] if collected else None,
            http_errors=total["http_errors"] if collected else None,
            http_metrics_status=value["http_metrics"]["status"],
        )
        _save(path, value)

    def progress(event, summary):
        index = len(summary["papers"]) - 1
        row = value["papers"][index]
        row["result"] = copy.deepcopy(summary["papers"][-1])
        value["stopped"] = summary["stopped"]
        value["stop_reason"] = copy.deepcopy(summary.get("stop_reason"))
        if event == "paper_started":
            row.update(state="in_progress", started_at=_now())
            paper_starts[index] = time.perf_counter()
        else:
            row.update(state="processed", ended_at=_now(),
                       wall_seconds=max(0.0, time.perf_counter() - paper_starts[index]))
        persist()
        if on_progress is not None:
            on_progress(event, copy.deepcopy(summary))

    def record_http(event):
        value["arxiv_http_requests"].append(copy.deepcopy(event))
        persist()  # Ghi bền vững trước khi trả về Pipeline hoặc gửi request HTTP khác.

    persist()  # Ý định của lượt chạy được ghi bền vững trước mọi request HTTP hoặc thao tác ghi corpus.
    attempt = BatchAttempt(
        selection, corpus, run_id, definition, revision_history, progress, value,
    )
    try:
        with http_metrics.collect(metrics), arxiv_client.record_requests(record_http):
            yield attempt
    except BatchLogError:
        raise  # Giữ bản chụp bền vững gần nhất; không tiếp tục hoặc thử lại.
    except BaseException as exc:
        value["status"] = "interrupted" if isinstance(exc, (KeyboardInterrupt, SystemExit)) else "failed"
        value["stopped"] = True
        value["error"] = dict(type=type(exc).__name__)
        partial = exc.summary if isinstance(exc, pipeline.PipelineStopped) else None
        if partial:
            value["stop_reason"] = copy.deepcopy(partial.get("stop_reason"))
            for index, result in enumerate(partial["papers"]):
                value["papers"][index]["result"] = copy.deepcopy(result)
        for row in value["papers"]:
            if row["state"] == "in_progress":
                row.update(state=value["status"], ended_at=_now(),
                           wall_seconds=max(0.0, time.perf_counter() - paper_starts[row["index"]]))
        value["ended_at"] = _now()
        persist()
        raise
    summary = attempt.summary
    value.update(
        status="stopped" if summary["stopped"] else "finished",
        stopped=summary["stopped"], stop_reason=copy.deepcopy(summary.get("stop_reason")),
        ended_at=_now(),
    )
    persist()
