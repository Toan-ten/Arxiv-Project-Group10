"""Helper dùng chung cho hash tệp thông thường và thời gian UTC."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def file_sha256(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    """Băm SHA-256 theo từng khối, không nạp toàn bộ tệp vào bộ nhớ."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(chunk_size), b""):
            digest.update(block)
    return digest.hexdigest()


def log_progress(*args: Any, **kwargs: Any) -> None:
    """Kênh log tiến độ duy nhất cho notebook M1; chuyển tiếp nguyên đối số tới `print`."""
    print(*args, **kwargs)


def utc_now_iso() -> str:
    """Trả thời gian UTC dạng ISO, giữ độ chính xác tự động và +00:00."""
    return datetime.now(timezone.utc).isoformat()
