"""Kiểm toàn vẹn cả cohort bằng cách gộp kết quả từng bài."""

from __future__ import annotations

from typing import (
    Any,
    Dict,
    Iterable,
    Optional,
    Tuple,
)

from src.m1.validation.models import CohortIntegrityReport, PaperIntegrityResult
from src.m1.validation.paper import audit_paper_integrity


def audit_cohort_integrity(
    store: Any,
    pairs: Iterable[Tuple[str, str]],
    cohort_number: Optional[int] = None,
) -> CohortIntegrityReport:
    """Kiểm toán toàn vẹn mọi bài ứng viên trong một cohort hoặc danh sách cặp được giao."""
    papers_dict: Dict[str, PaperIntegrityResult] = {}
    valid_count = 0
    invalid_count = 0
    missing_count = 0
    incomplete_count = 0
    corrupted_count = 0
    source_complete_count = 0
    m1_complete_count = 0
    cat_counts: Dict[str, int] = {}

    pairs_list = list(pairs)
    total_candidates = len(pairs_list)

    for mssv, arxiv_id in pairs_list:
        res = audit_paper_integrity(store, mssv, arxiv_id)
        papers_dict[arxiv_id] = res

        if res.status == "valid":
            valid_count += 1
        elif res.status == "invalid":
            invalid_count += 1
        elif res.status == "missing":
            missing_count += 1
        elif res.status == "incomplete":
            incomplete_count += 1
        elif res.status == "corrupted":
            corrupted_count += 1

        if res.is_source_complete:
            source_complete_count += 1
        if res.is_m1_complete:
            m1_complete_count += 1

        for v in res.violations:
            cat_counts[v.category] = cat_counts.get(v.category, 0) + 1

    return CohortIntegrityReport(
        cohort_number=cohort_number,
        total_candidates=total_candidates,
        valid_count=valid_count,
        invalid_count=invalid_count,
        missing_count=missing_count,
        incomplete_count=incomplete_count,
        corrupted_count=corrupted_count,
        source_complete_count=source_complete_count,
        m1_complete_count=m1_complete_count,
        papers=papers_dict,
        violations_by_category=cat_counts,
    )
