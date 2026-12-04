import math
import random
import re
import socket
import ssl
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree as ET

from src.m1.common import log_progress
from src.m1.http.backoff import backoff_delay
from src.m1.http.retry_after import parse_retry_after
from src.m1.runtime import http_metrics
from src.m1.arxiv.discovery import ID_PATTERN, parse_arxiv_response, parse_arxiv_batch_response


API_URL = "https://export.arxiv.org/api/query"
USER_AGENT = (
    "Arxiv-Project-Group10/0.1 "
    "(+https://github.com/Toan-ten/Arxiv-Project-Group10)"
)
MIN_INTERVAL = 3.0
PHI = (1.0 + math.sqrt(5.0)) / 2.0
XML_CONTENT_TYPES = {"application/atom+xml", "application/xml", "text/xml"}


class _NoRedirect(HTTPRedirectHandler):
    # urllib có thể tự gửi request mới qua redirect mà không chờ.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = build_opener(_NoRedirect())
_request_lock = Lock()
_next_request_at = 0.0
_REQUEST_LOG = ContextVar("arxiv_request_log", default=None)
_BACKOFF_SCHEDULE = ContextVar("arxiv_backoff_schedule", default=None)


class _BackoffPolicy:
    """Lịch backoff theo tỷ lệ vàng có thể cấu hình kèm tùy chọn hạn mức thời gian chờ cộng dồn."""

    def __init__(
        self,
        base_seconds: float = 8.0,
        cap_seconds: float = 60.0,
        wait_budget_seconds: float | None = None,
    ):
        if type(base_seconds) not in (int, float) or not math.isfinite(base_seconds) or base_seconds < MIN_INTERVAL:
            raise ValueError("base_seconds must be a finite number >= MIN_INTERVAL")
        if type(cap_seconds) not in (int, float) or not math.isfinite(cap_seconds) or cap_seconds < base_seconds:
            raise ValueError("cap_seconds must be a finite number >= base_seconds")
        if wait_budget_seconds is not None and (
            type(wait_budget_seconds) not in (int, float)
            or not math.isfinite(wait_budget_seconds)
            or wait_budget_seconds < 0
        ):
            raise ValueError("wait_budget_seconds must be a finite nonnegative number or None")
        self.base_seconds = float(base_seconds)
        self.cap_seconds = float(cap_seconds)
        self.budget = None if wait_budget_seconds is None else float(wait_budget_seconds)
        self.waited = 0.0
        self.exhausted = False

    @property
    def remaining(self) -> float | None:
        return None if self.budget is None else max(0.0, self.budget - self.waited)

    def __call__(self, attempt: int) -> float:
        return backoff_delay(
            attempt, base=self.base_seconds, cap=self.cap_seconds,
            growth=PHI, uniform=random.uniform,
        )

    def next_delay(self, attempt: int, retry_after: float = 0.0) -> float | None:
        computed = self(attempt)
        delay = max(computed, float(retry_after or 0.0), MIN_INTERVAL)
        if self.budget is not None and delay > (self.remaining or 0.0) + 1e-6:
            self.exhausted = True
            return None
        return delay


@contextmanager
def golden_ratio_backoff_policy(
    base_seconds: float = 8.0,
    cap_seconds: float = 60.0,
    wait_budget_seconds: float | None = None,
):
    """Tùy chọn lịch backoff tỷ lệ vàng / Fibonacci `w_k = min(base * phi^(k-1), cap) + U(0, 1)`."""
    policy = _BackoffPolicy(
        base_seconds=base_seconds,
        cap_seconds=cap_seconds,
        wait_budget_seconds=wait_budget_seconds,
    )
    token = _BACKOFF_SCHEDULE.set(policy)
    try:
        yield policy
    finally:
        _BACKOFF_SCHEDULE.reset(token)


class ArxivCooldownError(RuntimeError):
    """Mốc cooldown đã lưu từ máy chủ cấm gửi lượt thử mới; chưa có request nào được gửi."""

    def __init__(self, retry_at_utc):
        self.retry_at_utc = retry_at_utc
        super().__init__("arXiv cooldown active; may continue at " + retry_at_utc + " (UTC)")


@contextmanager
def record_requests(callback):
    """Kênh ghi log kiểm toán HTTP tùy chọn theo batch; lỗi ghi sẽ nổi lên trước request kế tiếp."""
    token = _REQUEST_LOG.set(callback)
    try:
        yield
    finally:
        _REQUEST_LOG.reset(token)


def _utc(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_utc(value):
    if not isinstance(value, str):
        raise ValueError("Invalid HTTP log timestamp")
    date = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if date.tzinfo is None or date.utcoffset() != timedelta(0):
        raise ValueError("HTTP log timestamp must be UTC")
    return date


def _retry_deadline(value, received_at_utc):
    """Chỉ dùng mốc hạn do máy chủ gửi; thiếu hoặc sai header không tự bịa cooldown."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    try:
        if re.fullmatch(r"[0-9]+", value):
            date = _parse_utc(received_at_utc) + timedelta(seconds=int(value))
        else:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
        return date.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (ValueError, TypeError, OverflowError):
        return None


def _request_event(url, attempt):
    # Chỉ cho phép endpoint và ID arXiv; không ghi query tùy ý,
    # header request, nội dung response, User-Agent hoặc thông báo exception.
    parts = urlsplit(url)
    endpoint, identifier = None, None
    if parts.scheme == "https" and parts.netloc == "export.arxiv.org":
        if parts.path == "/api/query":
            endpoint = API_URL
            ids = parse_qs(parts.query).get("id_list", [])
            if len(ids) == 1 and ID_PATTERN.fullmatch(ids[0]):
                identifier = ids[0]
        elif parts.path.startswith("/src/") and ID_PATTERN.fullmatch(unquote(parts.path[5:])):
            endpoint = "https://export.arxiv.org" + parts.path
            identifier = unquote(parts.path[5:])
        elif parts.path.startswith("/abs/") and ID_PATTERN.fullmatch(unquote(parts.path[5:])):
            endpoint = "https://export.arxiv.org" + parts.path
            identifier = unquote(parts.path[5:])
    return dict(request_started_at_utc=_utc(time.time()), response_received_at_utc=None,
                endpoint=endpoint, query_identifier=identifier, attempt=attempt,
                http_status=None, retry_after=None, cooldown_deadline_utc=None)


def _response_event(event, status, headers):
    if event is not None and event["response_received_at_utc"] is None:
        received = _utc(time.time())
        raw = headers.get("Retry-After") if headers else None
        event.update(response_received_at_utc=received, http_status=status,
                     retry_after=raw, cooldown_deadline_utc=_retry_deadline(raw, received))


def _retry_after(value: str | None) -> float:
    return parse_retry_after(
        value, overflow="zero", now=time.time, parse_date=parsedate_to_datetime,
    )


def _network_status(error: Exception) -> str:
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, TimeoutError):
        return "timeout"
    if isinstance(reason, socket.gaierror):
        return "dns_error"
    if isinstance(reason, ssl.SSLError):
        return "tls_error"
    return "connection_error"


def _request_arxiv(
    url: str,
    *,
    timeout: float,
    max_attempts: int,
    user_agent: str,
    accept: str,
    read_response,
) -> dict:
    global _next_request_at

    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout) or timeout <= 0):
        raise ValueError("timeout must be a positive finite number")
    if type(max_attempts) is not int or max_attempts < 1:
        raise ValueError("max_attempts must be a positive integer")
    if (not isinstance(user_agent, str) or not user_agent.strip()
            or not user_agent.isascii() or "\r" in user_agent or "\n" in user_agent):
        raise ValueError("user_agent must be a non-empty ASCII header without newlines")

    request = Request(url, headers={
        "User-Agent": user_agent,
        "Accept": accept,
        "Connection": "close",
    })
    with _request_lock:
        last_failure = None
        backoff_policy = _BACKOFF_SCHEDULE.get()
        for attempt in range(1, max_attempts + 1):
            while (delay := _next_request_at - time.monotonic()) > 0:
                if (
                    isinstance(backoff_policy, _BackoffPolicy)
                    and backoff_policy.budget is not None
                    and attempt > 1
                    and delay > (backoff_policy.remaining or 0.0) + 1e-6
                ):
                    backoff_policy.exhausted = True
                    return last_failure
                started_wait = time.monotonic()
                try:
                    time.sleep(delay)
                finally:
                    elapsed = max(0.0, time.monotonic() - started_wait)
                    http_metrics.waited("arxiv", elapsed)
                    if isinstance(backoff_policy, _BackoffPolicy) and attempt > 1:
                        backoff_policy.waited += elapsed
                if (
                    isinstance(backoff_policy, _BackoffPolicy)
                    and backoff_policy.budget is not None
                    and attempt > 1
                    and backoff_policy.waited > backoff_policy.budget + 1e-6
                ):
                    backoff_policy.exhausted = True
                    return last_failure
            http_status = None
            retry_after = 0.0
            retry = False
            sink = _REQUEST_LOG.get()
            event = _request_event(url, attempt) if sink is not None else None
            event_flushed = False
            try:
                with http_metrics.request("arxiv", attempt) as observe:
                    with _opener.open(request, timeout=timeout) as response:
                        http_status = response.status
                        observe(http_status)
                        _response_event(event, http_status, response.headers)
                        retry_after = _retry_after(response.headers.get("Retry-After"))
                        if http_status != 200:
                            raise HTTPError(url, http_status, "Unexpected status", response.headers, None)
                        _next_request_at = max(
                            _next_request_at, time.monotonic() + max(MIN_INTERVAL, retry_after)
                        )
                        if sink is not None:
                            sink(event)
                            event_flushed = True
                        result = read_response(response)
                    extra_attempts = result.pop("_extra_attempts", 0) if isinstance(result, dict) else 0
                    if result.get("http_status") is None:
                        result["http_status"] = http_status
                    result["attempts"] = attempt + extra_attempts
                    return result
            except HTTPError as exc:
                http_status = exc.code
                try:
                    _response_event(event, http_status, exc.headers)
                    retry_after = _retry_after(exc.headers.get("Retry-After")) if exc.headers else 0.0
                    status = ("rate_limited" if exc.code == 429 else
                              "server_error" if 500 <= exc.code < 600 else "http_error")
                    error = str(exc)
                    retry = exc.code == 429 or 500 <= exc.code < 600
                finally:
                    exc.close()
            except (URLError, OSError, HTTPException) as exc:
                status = _network_status(exc)
                error = str(exc)
                retry = status != "tls_error"
            finally:
                _next_request_at = max(
                    _next_request_at, time.monotonic() + max(MIN_INTERVAL, retry_after)
                )
                if sink is not None and not event_flushed:
                    sink(event)

            last_failure = {
                "status": status, "http_status": http_status,
                "attempts": attempt, "error": error,
            }
            if not retry or attempt == max_attempts:
                if http_status == 429:
                    log_progress(
                        f"[arXiv Rate Limit] HTTP 429 on attempt {attempt}/{max_attempts} for {url}. "
                        f"Retries exhausted; stopping.",
                        flush=True,
                    )
                return last_failure
            if backoff_policy is not None:
                if isinstance(backoff_policy, _BackoffPolicy):
                    planned = backoff_policy.next_delay(attempt, retry_after)
                    if planned is None:
                        last_failure["error"] = f"Retry wait budget exhausted ({backoff_policy.waited:.1f}s >= {backoff_policy.budget:.1f}s)"
                        if http_status == 429:
                            log_progress(
                                f"[arXiv Rate Limit] HTTP 429 on attempt {attempt}/{max_attempts} for {url}. "
                                f"Wait budget exhausted ({backoff_policy.waited:.1f}s >= {backoff_policy.budget:.1f}s); stopping.",
                                flush=True,
                            )
                        return last_failure
                    backoff = planned
                else:
                    backoff = max(float(backoff_policy(attempt)), retry_after)
            else:
                backoff = max(backoff_delay(
                    attempt, base=3.0, cap=60.0, growth=2,
                    exponent_cap=5, uniform=random.uniform,
                ), retry_after)

            if http_status == 429:
                rem_str = f"{backoff_policy.remaining:.1f}s" if isinstance(backoff_policy, _BackoffPolicy) and backoff_policy.budget is not None else "unlimited"
                log_progress(
                    f"[arXiv Rate Limit] HTTP 429 on attempt {attempt}/{max_attempts} for {url}. "
                    f"Retry-After: {retry_after}s. Waiting {backoff:.1f}s (budget remaining: {rem_str}).",
                    flush=True,
                )
            _next_request_at = max(_next_request_at, time.monotonic() + backoff)


def _request_arxiv_range(
    url: str,
    *,
    start_byte: int,
    total_expected: int,
    timeout: float,
    user_agent: str,
    attempt_number: int,
    read_chunk,
    max_attempts: int = 1,
) -> dict:
    """Thực thi HTTP `Range` theo nhịp và có ghi nhận kiểm toán, retry backoff khi gặp 429/5xx trong khi giữ `_request_lock`."""
    global _next_request_at
    backoff_policy = _BACKOFF_SCHEDULE.get()
    last_failure = None
    for range_try in range(1, max_attempts + 1):
        current_attempt = attempt_number + (range_try - 1)
        while (delay := _next_request_at - time.monotonic()) > 0:
            if (
                isinstance(backoff_policy, _BackoffPolicy)
                and backoff_policy.budget is not None
                and delay > (backoff_policy.remaining or 0.0) + 1e-6
            ):
                backoff_policy.exhausted = True
                return {
                    "status": "rate_limited",
                    "http_status": 429,
                    "error": f"Retry wait budget exhausted ({backoff_policy.waited:.1f}s >= {backoff_policy.budget:.1f}s)",
                    "attempts": current_attempt,
                }
            started_wait = time.monotonic()
            try:
                time.sleep(delay)
            finally:
                elapsed = max(0.0, time.monotonic() - started_wait)
                http_metrics.waited("arxiv", elapsed)
                if isinstance(backoff_policy, _BackoffPolicy):
                    backoff_policy.waited += elapsed
            if (
                isinstance(backoff_policy, _BackoffPolicy)
                and backoff_policy.budget is not None
                and backoff_policy.waited > backoff_policy.budget + 1e-6
            ):
                backoff_policy.exhausted = True
                return {
                    "status": "rate_limited",
                    "http_status": 429,
                    "error": f"Retry wait budget exhausted ({backoff_policy.waited:.1f}s >= {backoff_policy.budget:.1f}s)",
                    "attempts": current_attempt,
                }

        range_req = Request(
            url,
            headers={
                "User-Agent": user_agent,
                "Accept": "application/octet-stream",
                "Range": f"bytes={start_byte}-{total_expected - 1}",
                "Connection": "close",
            },
        )
        http_status = None
        retry_after = 0.0
        sink = _REQUEST_LOG.get()
        event = _request_event(url, current_attempt) if sink is not None else None
        try:
            with http_metrics.request("arxiv", current_attempt) as observe:
                with _opener.open(range_req, timeout=timeout) as response:
                    http_status = response.status
                    observe(http_status)
                    _response_event(event, http_status, response.headers)
                    retry_after = _retry_after(response.headers.get("Retry-After"))
                    if http_status != 206:
                        raise HTTPError(url, http_status, "Unexpected range status", response.headers, None)
                    chunk_result = read_chunk(response)
                    return {"http_status": http_status, **chunk_result, "_extra_range_attempts": range_try - 1}
        except HTTPError as exc:
            http_status = exc.code
            try:
                _response_event(event, http_status, exc.headers)
                retry_after = _retry_after(exc.headers.get("Retry-After")) if exc.headers else 0.0
                status = (
                    "rate_limited" if exc.code == 429 else
                    "server_error" if 500 <= exc.code < 600 else "http_error"
                )
                retryable = exc.code == 429 or (500 <= exc.code < 600)
                error = str(exc)
            finally:
                exc.close()
        except (URLError, OSError, HTTPException) as exc:
            status = _network_status(exc)
            error = str(exc)
            retryable = status != "tls_error"
        finally:
            _next_request_at = max(
                _next_request_at, time.monotonic() + max(MIN_INTERVAL, retry_after)
            )
            if sink is not None:
                sink(event)

        last_failure = {
            "status": status,
            "http_status": http_status,
            "error": error,
            "attempts": current_attempt,
        }
        if not retryable or range_try >= max_attempts:
            if http_status == 429:
                log_progress(
                    f"[arXiv Rate Limit] HTTP 429 on Range request (attempt {range_try}/{max_attempts}) for {url}. "
                    f"Retries exhausted; stopping.",
                    flush=True,
                )
            return last_failure

        if backoff_policy is not None:
            if isinstance(backoff_policy, _BackoffPolicy):
                planned = backoff_policy.next_delay(range_try, retry_after)
                if planned is None:
                    last_failure["error"] = f"Retry wait budget exhausted ({backoff_policy.waited:.1f}s >= {backoff_policy.budget:.1f}s)"
                    if http_status == 429:
                        log_progress(
                            f"[arXiv Rate Limit] HTTP 429 on Range request (attempt {range_try}/{max_attempts}) for {url}. "
                            f"Wait budget exhausted ({backoff_policy.waited:.1f}s >= {backoff_policy.budget:.1f}s); stopping.",
                            flush=True,
                        )
                    return last_failure
                backoff = planned
            else:
                backoff = max(float(backoff_policy(range_try)), retry_after)
        else:
            backoff = max(backoff_delay(
                range_try, base=3.0, cap=60.0, growth=2,
                exponent_cap=5, uniform=random.uniform,
            ), retry_after)

        if http_status == 429:
            rem_str = f"{backoff_policy.remaining:.1f}s" if isinstance(backoff_policy, _BackoffPolicy) and backoff_policy.budget is not None else "unlimited"
            log_progress(
                f"[arXiv Rate Limit] HTTP 429 on Range request (attempt {range_try}/{max_attempts}) for {url}. "
                f"Retry-After: {retry_after}s. Waiting {backoff:.1f}s (budget remaining: {rem_str}).",
                flush=True,
            )
        _next_request_at = max(_next_request_at, time.monotonic() + backoff)

    return last_failure


def query_arxiv(
    mssv: str,
    arxiv_id: str,
    *,
    timeout: float = 30.0,
    max_attempts: int = 3,
    user_agent: str = USER_AGENT,
) -> dict:
    if not isinstance(mssv, str) or not re.fullmatch(r"[0-9]+", mssv):
        raise ValueError("mssv must be a non-empty string of digits")
    match = ID_PATTERN.fullmatch(arxiv_id) if isinstance(arxiv_id, str) else None
    if match is None or match.group("version") is not None:
        raise ValueError("arxiv_id must be a base ID without a version suffix")

    def read_xml(response):
        content_type = response.headers.get("Content-Type", "").split(";", 1)[0]
        if content_type.strip().lower() not in XML_CONTENT_TYPES:
            return {
                "status": "invalid_response",
                "error": f"Expected Atom/XML Content-Type, received {content_type!r}",
            }
        return parse_arxiv_response(response.read(), mssv, arxiv_id)

    url = API_URL + "?" + urlencode({"id_list": arxiv_id, "start": 0, "max_results": 1})
    result = _request_arxiv(
        url, timeout=timeout, max_attempts=max_attempts, user_agent=user_agent,
        accept="application/atom+xml", read_response=read_xml,
    )
    return {"mssv": mssv, "arxiv_id": arxiv_id, **result}


def query_arxiv_batch(
    mssv: str,
    arxiv_ids: list[str],
    *,
    timeout: float = 30.0,
    max_attempts: int = 3,
    user_agent: str = USER_AGENT,
) -> dict:
    """Truy vấn tối đa 20 ID qua limiter dùng chung; giữ trạng thái chưa giải quyết cho các ID không có trong phản hồi."""
    if not isinstance(mssv, str) or not re.fullmatch(r"[0-9]+", mssv):
        raise ValueError("mssv must be digits")
    if (not isinstance(arxiv_ids, list) or not 1 <= len(arxiv_ids) <= 20
            or len(arxiv_ids) != len(set(arxiv_ids))):
        raise ValueError("arxiv_ids must be 1..20 unique IDs")
    for identifier in arxiv_ids:
        match = ID_PATTERN.fullmatch(identifier) if isinstance(identifier, str) else None
        if match is None or match.group("version") is not None:
            raise ValueError("arxiv_ids must contain base IDs only")

    def read_xml(response):
        mime = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if mime not in XML_CONTENT_TYPES:
            return {"status": "invalid_response", "results": {}, "error": "Expected Atom/XML"}
        body = response.read(5_000_001)
        if len(body) > 5_000_000:
            return {"status": "invalid_response", "results": {}, "error": "Batch Atom response too large"}
        try:
            parsed = parse_arxiv_batch_response(body, mssv, arxiv_ids)
        except (ET.ParseError, ValueError, TypeError) as exc:
            return {"status": "invalid_response", "results": {}, "error": str(exc)}
        return {"status": "found", "results": parsed, "error": None,
                "raw_xml": body.decode("utf-8")}

    url = API_URL + "?" + urlencode({
        "id_list": ",".join(arxiv_ids), "start": 0, "max_results": len(arxiv_ids),
    })
    response = _request_arxiv(
        url, timeout=timeout, max_attempts=max_attempts, user_agent=user_agent,
        accept="application/atom+xml", read_response=read_xml,
    )
    response.setdefault("results", {})
    for value in response["results"].values():
        value.update(http_status=response.get("http_status"), attempts=response.get("attempts"))
    return response
