"""Ngoại lệ của thao tác archive/restore cohort."""

from __future__ import annotations


class RestoreRollbackError(RuntimeError):
    """Lỗi khôi phục thất bại và đã giữ lại bài gốc trong thư mục sao lưu được nêu tên."""
