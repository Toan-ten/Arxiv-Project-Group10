"""Đọc ngày trong snapshot Kaggle; không tạo bằng chứng discovery thay arXiv."""
from __future__ import annotations

import email.utils
import re
from typing import Optional

from src.m1.storage.contract import _valid_date


def _parse_iso_date(date_str: Optional[str]) -> Optional[str]:
    """Phân tích chuỗi ngày dạng email hoặc ISO thành chuỗi `YYYY-MM-DD`."""
    if not date_str or not isinstance(date_str, str):
        return None
    date_str = date_str.strip()
    # Kiểm tra giá trị đã ở dạng ISO YYYY-MM-DD chưa.
    if len(date_str) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", date_str):
        candidate = date_str[:10]
        if _valid_date(candidate):
            return candidate
    try:
        dt = email.utils.parsedate_to_datetime(date_str)
        candidate = dt.date().isoformat()
        if _valid_date(candidate):
            return candidate
    except Exception:
        pass
    return None
