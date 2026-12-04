"""Kiểm hợp lệ và ghi Parquet cho bảng M1 đã chiếu (chiếu bảng nằm ở ``projection``)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List


def validate_exported_tables(
    papers_rows: List[Dict],
    references_rows: List[Dict],
) -> Dict[str, Any]:
    """Kiểm định các bảng xuất ra theo quy tắc schema chuẩn của M1.

    Kiểm tra:
    - `arxiv_id` không null trong `papers` và `references`.
    - Không trùng `arxiv_id` trong `papers`.
    - Đủ các khóa bắt buộc trong mọi bản ghi.
    - Ngữ nghĩa danh sách nullable hợp lệ (`authors`/`revised_dates`/`ref_authors` là `None` hoặc list chuỗi).
    - Nhất quán khóa ngoại và không trùng cạnh `(arxiv_id, ref_arxiv_id)`.
    """
    issues: List[str] = []
    paper_keys = {"arxiv_id", "title", "authors", "submission_date", "revised_dates", "venue"}
    ref_keys = {"arxiv_id", "ref_arxiv_id", "ref_title", "ref_authors", "ref_submission_date", "ref_s2_id"}

    seen_paper_ids = set()
    for idx, p in enumerate(papers_rows):
        if not isinstance(p, dict):
            issues.append(f"Paper row {idx} is not a dictionary")
            continue
        missing = paper_keys - set(p.keys())
        if missing:
            issues.append(f"Paper row {idx} missing fields: {missing}")
        aid = p.get("arxiv_id")
        if not aid or not isinstance(aid, str):
            issues.append(f"Paper row {idx} invalid arxiv_id")
        elif aid in seen_paper_ids:
            issues.append(f"Duplicate paper arxiv_id: {aid}")
        else:
            seen_paper_ids.add(aid)

        authors = p.get("authors")
        if authors is not None:
            if not isinstance(authors, list):
                issues.append(f"Paper row {idx} authors must be a list or None")
            elif not all(isinstance(a, str) for a in authors):
                issues.append(f"Paper row {idx} authors elements must be strings")

        revised_dates = p.get("revised_dates")
        if revised_dates is not None:
            if not isinstance(revised_dates, list):
                issues.append(f"Paper row {idx} revised_dates must be a list or None")
            elif not all(isinstance(d, str) for d in revised_dates):
                issues.append(f"Paper row {idx} revised_dates elements must be strings")

    seen_ref_pairs = set()
    for idx, r in enumerate(references_rows):
        if not isinstance(r, dict):
            issues.append(f"Reference row {idx} is not a dictionary")
            continue
        missing = ref_keys - set(r.keys())
        if missing:
            issues.append(f"Reference row {idx} missing fields: {missing}")
        src_id = r.get("arxiv_id")
        tgt_id = r.get("ref_arxiv_id")
        if not src_id or not isinstance(src_id, str):
            issues.append(f"Reference row {idx} invalid source arxiv_id")
        if not tgt_id or not isinstance(tgt_id, str):
            issues.append(f"Reference row {idx} invalid ref_arxiv_id")
        if isinstance(src_id, str) and src_id not in seen_paper_ids:
            issues.append(f"Reference row {idx} source paper is absent from papers table: {src_id}")
        pair_key = (src_id, tgt_id)
        if pair_key in seen_ref_pairs:
            issues.append(f"Duplicate reference edge: {pair_key}")
        else:
            seen_ref_pairs.add(pair_key)

        ref_authors = r.get("ref_authors")
        if ref_authors is not None:
            if not isinstance(ref_authors, list):
                issues.append(f"Reference row {idx} ref_authors must be a list or None")
            elif not all(isinstance(a, str) for a in ref_authors):
                issues.append(f"Reference row {idx} ref_authors elements must be strings")

    is_valid = len(issues) == 0
    return {
        "is_valid": is_valid,
        "total_papers": len(papers_rows),
        "total_references": len(references_rows),
        "unique_source_papers_with_refs": len({r.get("arxiv_id") for r in references_rows if r.get("arxiv_id")}),
        "issue_count": len(issues),
        "issues": issues[:20],
    }


def export_to_parquet(records: List[Dict], destination: str | Path) -> None:
    """Lưu các bản ghi ra định dạng Parquet bằng `pyarrow` (fallback sang JSONL)."""
    dest = Path(destination)
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        import pyarrow.parquet as pq
        from src.m1.tables.projection import to_arrow
        # Schema tường minh dùng chung với bảng công bố: khóa NOT NULL.
        table = to_arrow(records, "references" if "references" in dest.name else "papers")
        pq.write_table(table, dest)
    except ImportError:
        jsonl_path = dest.with_suffix(".jsonl")
        with open(jsonl_path, "w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
