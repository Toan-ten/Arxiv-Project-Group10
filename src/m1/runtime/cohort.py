"""Phân lô cohort 100 ID theo phân công nhóm và cache cặp (MSSV, arXiv ID)."""

from __future__ import annotations

from typing import List, Optional, Tuple

from src import id_ranges


COHORT_SIZE = 100
_CACHED_ASSIGNED_PAIRS: Optional[List[Tuple[str, str]]] = None


def cohort_pairs(number: int) -> List[Tuple[str, str]]:
    """Trả về 100 cặp ứng viên `(mssv, arxiv_id)` cho cohort `1..200`."""
    if not isinstance(number, int) or not 1 <= number <= 200:
        raise ValueError("Cohort number must be between 1 and 200")
    global _CACHED_ASSIGNED_PAIRS
    if _CACHED_ASSIGNED_PAIRS is None:
        config = id_ranges.load_config()
        _CACHED_ASSIGNED_PAIRS = list(id_ranges.iter_assigned_ids(config))
    start = (number - 1) * COHORT_SIZE
    return _CACHED_ASSIGNED_PAIRS[start:start + COHORT_SIZE]


def member_cohort_range(mssv: str) -> List[int]:
    """Trả về danh sách 50 số hiệu cohort được giao cho thành viên theo MSSV."""
    config = id_ranges.load_config()
    if mssv not in config:
        raise ValueError(f"Unknown MSSV {mssv}. Must be one of: {list(config.keys())}")
    member_keys = list(config.keys())
    idx = member_keys.index(mssv)
    start_cohort = idx * 50 + 1
    end_cohort = start_cohort + 50
    return list(range(start_cohort, end_cohort))
