"""Ngoại lệ của thao tác archive/restore cohort."""

from __future__ import annotations


class RestoreRollbackError(RuntimeError):
    """A failed restore left the original paper in the named backup directory."""
