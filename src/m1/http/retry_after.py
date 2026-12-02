"""Đọc Retry-After, giữ chính sách tràn số của từng dịch vụ."""

import math
import re
import sys
import time
from collections.abc import Callable
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Literal


def parse_retry_after(
    value: str | None,
    *,
    overflow: Literal["zero", "max"] = "zero",
    now: Callable[[], float] = time.time,
    parse_date: Callable[[str], datetime] = parsedate_to_datetime,
) -> float:
    """Trả số giây chờ; dịch vụ truyền đồng hồ và hàm đọc ngày hiện hành."""
    if overflow == "max":
        if not isinstance(value, str):
            return 0.0
    elif value is None:
        return 0.0
    value = value.strip()
    try:
        numeric = (value.isascii() and value.isdigit()
                   if overflow == "max" else re.fullmatch(r"[0-9]+", value))
        if numeric:
            seconds = float(value)
        else:
            parsed = parse_date(value)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            seconds = parsed.timestamp() - now()
        if overflow == "max" and not math.isfinite(seconds) and numeric:
            return sys.float_info.max
        return max(0.0, seconds) if math.isfinite(seconds) else 0.0
    except (ValueError, TypeError, OverflowError):
        return 0.0
