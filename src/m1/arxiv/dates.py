"""Chuẩn hóa ngày arXiv/Kaggle về độ chính xác ngày lịch UTC (module lá, không phụ thuộc M1 khác)."""

from __future__ import annotations

import email.utils
import re
from datetime import date, datetime, timezone


def _calendar_day_utc(value: str | None) -> str | None:
    """Chuẩn hóa chuỗi ngày hoặc timestamp ISO về độ chính xác ngày lịch UTC (`YYYY-MM-DD`)."""
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).date().isoformat()
    except (ValueError, TypeError, OverflowError):
        pass
    # Bản chụp Cornell/Kaggle thực tế lưu giá trị ``created`` của phiên bản dưới dạng
    # dấu thời gian RFC 2822 (ví dụ ``Mon, 2 Apr 2007 19:18:42 GMT``).
    # Giữ khả năng đọc các bản ghi này và chuẩn hóa về độ chính xác ngày UTC.
    try:
        parsed = email.utils.parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).date().isoformat()
    except (ValueError, TypeError, OverflowError):
        return None
