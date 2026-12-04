"""Đối chiếu helper HTTP với hai triển khai trước FIN-C2, không gọi mạng."""

import math
import random
import re
import sys
import time
from datetime import timezone
from email.utils import parsedate_to_datetime
from unittest.mock import patch

import pytest

from src.m1.arxiv import client as arxiv
from src.m1.s2 import client as s2
from src.m1.http.backoff import backoff_delay
from src.m1.http.retry_after import parse_retry_after


def _legacy_arxiv(value: str | None) -> float:
    if value is None:
        return 0.0
    value = value.strip()
    try:
        if re.fullmatch(r"[0-9]+", value):
            delay = float(value)
        else:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            delay = date.timestamp() - time.time()
        return max(0.0, delay) if math.isfinite(delay) else 0.0
    except (ValueError, TypeError, OverflowError):
        return 0.0


def _legacy_s2(value):
    if not isinstance(value, str):
        return 0.0
    value = value.strip()
    try:
        if value.isascii() and value.isdigit():
            seconds = float(value)
        else:
            parsed = parsedate_to_datetime(value)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            seconds = parsed.timestamp() - time.time()
        # Số nguyên dương quá lớn vẫn là thời gian chờ hợp lệ rất dài, không phải
        # header bị thiếu; giữ giá trị này lớn hơn mọi ngân sách chờ thực tế.
        if not math.isfinite(seconds) and value.isascii() and value.isdigit():
            return sys.float_info.max
        return max(0.0, seconds) if math.isfinite(seconds) else 0.0
    except (ValueError, TypeError, OverflowError):
        return 0.0


@pytest.mark.parametrize("value", [
    None, "", "  12 ", "0", "-1", "+12", "1.5", "٣", "１２", "²",
    "9" * 309, "9" * 5000, "00012", "12\n", "12 garbage", "garbage",
    "Thu, 01 Jan 1970 00:00:00 GMT", "Fri, 01 Jan 2100 00:00:00 GMT",
    "Fri, 01 Jan 2100 00:00:00", "Fri, 01 Jan 2100 00:00:00 +0700",
    "Fri, 99 Jan 2100 00:00:00 GMT", 12, b"12", [],
])
@pytest.mark.parametrize("service,overflow,legacy", [
    (arxiv, "zero", _legacy_arxiv), (s2, "max", _legacy_s2),
])
def test_retry_after_matches_legacy(value, service, overflow, legacy):
    with patch.object(time, "time", return_value=1700000000.0) as clock:
        try:
            expected = legacy(value)
        except Exception as exc:
            with pytest.raises(type(exc), match=re.escape(str(exc))):
                service._retry_after(value)
            with pytest.raises(type(exc), match=re.escape(str(exc))):
                parse_retry_after(value, overflow=overflow, now=clock)
        else:
            assert service._retry_after(value) == expected
            assert parse_retry_after(value, overflow=overflow, now=clock) == expected


@pytest.mark.parametrize("seed", [0, 17, 12345])
@pytest.mark.parametrize("schedule", ["golden", "arxiv_default", "s2"])
def test_backoff_sequence_and_random_state_match_legacy(seed, schedule):
    old_random, new_random = random.Random(seed), random.Random(seed)
    policy = arxiv._BackoffPolicy(base_seconds=8.0, cap_seconds=60.0)
    for attempt in (1, 2, 3, 5, 6, 10, 30, 31, 32, 100):
        if schedule == "golden":
            expected = min(8.0 * arxiv.PHI ** (attempt - 1), 60.0)
            expected += old_random.uniform(0.0, 1.0)
            with patch.object(arxiv.random, "uniform", new_random.uniform):
                actual = policy(attempt)
        elif schedule == "arxiv_default":
            expected = min(3.0 * 2 ** min(attempt - 1, 5), 60.0)
            expected += old_random.uniform(0.0, 1.0)
            actual = backoff_delay(
                attempt, base=3.0, cap=60.0, growth=2,
                exponent_cap=5, uniform=new_random.uniform,
            )
        else:
            expected = min(
                1.0 * 2.0 ** min(attempt - 1, 30)
                + old_random.uniform(0, 1), 60.0,
            )
            actual = backoff_delay(
                attempt, base=1.0, cap=60.0, growth=2.0,
                exponent_cap=30, cap_after_jitter=True,
                uniform=new_random.uniform, jitter_bounds=(0, 1),
            )
        assert actual == expected
        assert new_random.getstate() == old_random.getstate()


def test_parser_retains_service_clock_and_date_hooks():
    for service in (arxiv, s2):
        with patch.object(service, "parsedate_to_datetime") as parse_date:
            parse_date.return_value.timestamp.return_value = 150.0
            with patch.object(service.time, "time", return_value=100.0) as clock:
                assert service._retry_after("date") == 50.0
                parse_date.assert_called_once_with("date")
                clock.assert_called_once_with()
