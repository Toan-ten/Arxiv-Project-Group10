"""Xuất xứ một lượt chạy M1: commit runtime, trạng thái cây Git và môi trường máy.

Nguồn duy nhất cho các thông tin này; phiên (``session.json``), observation từng
stage và báo cáo đều ghi cùng một bản ghi để benchmark không phải đoán runtime.
Không đọc hay ghi thông tin xác thực.
"""
from __future__ import annotations

import os
import platform
import re
import subprocess
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
_SHA = re.compile(r"[0-9a-f]{40}")


def _git(*arguments: str) -> str | None:
    try:
        return subprocess.check_output(
            ["git", *arguments], cwd=REPO_ROOT, text=True, stderr=subprocess.DEVNULL,
            env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"), timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def runtime_commit() -> str | None:
    """SHA notebook ghim (``M1_RUNTIME_COMMIT``) nếu hợp lệ, nếu không thì ``git rev-parse HEAD``."""
    pinned = os.environ.get("M1_RUNTIME_COMMIT")
    if pinned and _SHA.fullmatch(pinned):
        return pinned
    value = (_git("rev-parse", "HEAD") or "").strip()
    return value if _SHA.fullmatch(value) else None


def runtime_dirty() -> bool | None:
    """True khi cây làm việc có thay đổi chưa commit; None khi không đọc được Git."""
    value = _git("status", "--porcelain", "--untracked-files=normal")
    return None if value is None else bool(value.strip())


def environment() -> dict[str, Any]:
    """Môi trường máy chỉ từ bằng chứng tường minh; không suy Colab từ đường dẫn hay hệ điều hành."""
    from src.m1.runtime import benchmark

    is_colab = "COLAB_RELEASE_TAG" in os.environ or "COLAB_GPU" in os.environ
    if os.environ.get("COLAB_TPU_ADDR"):
        accelerator = "tpu"
    elif os.environ.get("COLAB_GPU") == "1":
        accelerator = "gpu"
    else:
        accelerator = "cpu" if is_colab else None  # Máy local: không khẳng định khi chưa đo.
    return {
        "provider": "colab" if is_colab else "local",
        "is_colab": is_colab,
        "accelerator": accelerator,
        "colab_release": os.environ.get("COLAB_RELEASE_TAG"),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "cpu_count": os.cpu_count(),
        "total_ram_bytes": benchmark._total_ram_bytes(),
    }


def runtime_record() -> dict[str, Any]:
    """Bản ghi xuất xứ gắn vào mỗi phiên và observation."""
    return {"runtime_commit": runtime_commit(), "runtime_dirty": runtime_dirty(),
            "environment": environment()}
