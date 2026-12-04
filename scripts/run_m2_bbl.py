"""CLI điều phối chuyển đổi BBL -> BibTeX cho Nhóm A trên dữ liệu của cả 4 thành viên."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from src.m2.bbl_cohort import run_bbl_qa
from src.m2.latex import ParseError


def _parse_sources(items: list[str]) -> dict[str, str]:
    sources: dict[str, str] = {}
    for raw in items:
        if "=" not in raw:
            raise ParseError(f"Tham số --source phải có dạng MSSV=DIR: {raw}")
        mssv, directory = raw.split("=", 1)
        mssv = mssv.strip()
        directory = directory.strip()
        if not mssv or not directory:
            raise ParseError(f"Tham số --source không hợp lệ: {raw}")
        if mssv in sources:
            raise ParseError(f"Trùng MSSV trong --source: {mssv}")
        sources[mssv] = directory
    return sources


def main(argv: list[str] | None = None) -> int:
    """Chạy chuyển đổi BBL -> BibTeX cho Nhóm A theo MSSV và cohort."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        action="append",
        help="Cặp MSSV=DIR trỏ tới thư mục archives của thành viên (có thể lặp; không bắt buộc khi dùng --aggregate-only)",
    )
    parser.add_argument(
        "--output",
        required=True,
        help="Thư mục xuất kết quả ngoài mã nguồn và ngoài thư mục nguồn",
    )
    parser.add_argument(
        "--scratch",
        help="Thư mục giải nén tạm từng cohort (mặc định nằm cạnh --output)",
    )
    parser.add_argument(
        "--aggregate-only",
        action="store_true",
        help="Chỉ dựng lại summary.json và group/* từ checkpoint/output cục bộ đã xác minh checksum, không chạm nguồn",
    )
    parser.add_argument(
        "--aggregate-output",
        help="Thư mục đích ghi summary/group khi dùng --aggregate-only (mặc định ghi tại --output)",
    )
    parser.add_argument(
        "--cohorts",
        action="append",
        help="Danh sách hoặc dải cohort cần chạy, ví dụ 1,51,101-102",
    )
    parser.add_argument(
        "--limit-cohorts",
        type=int,
        help="Giới hạn số cohort đầu tiên mỗi MSSV",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Không in tiến độ từng cohort ra stderr",
    )
    args = parser.parse_args(argv)

    def _log_progress(ckpt: dict) -> None:
        if args.quiet:
            return
        status = ckpt["status"]
        if status == "blocked":
            msg = (
                f"[{ckpt['mssv']}] {ckpt['cohort']} BLOCKED "
                f"({ckpt.get('wall_seconds', 0)}s): {ckpt.get('reason', '')}"
            )
        else:
            tag = "REUSED" if ckpt.get("reused") else "DONE"
            msg = (
                f"[{ckpt['mssv']}] {ckpt['cohort']} {tag} "
                f"group_a={ckpt.get('group_a_versions', 0)} "
                f"(conv={ckpt.get('converted', 0)}, fb={ckpt.get('bbl_fallback', 0)}, "
                f"nc={ckpt.get('not_converted', 0)}, bib={ckpt.get('bibtex_entries', 0)}) "
                f"{ckpt.get('wall_seconds', 0)}s"
            )
        print(msg, file=sys.stderr, flush=True)

    try:
        sources = _parse_sources(args.source) if args.source else None
        summary = run_bbl_qa(
            sources,
            args.output,
            scratch=args.scratch,
            cohorts=args.cohorts,
            limit_cohorts=args.limit_cohorts,
            progress_callback=_log_progress,
            aggregate_only=args.aggregate_only,
            aggregate_output=args.aggregate_output,
        )
    except (ParseError, OSError, ValueError) as exc:
        print(f"M2 BBL QA dừng: {exc}", file=sys.stderr)
        return 2

    print(
        json.dumps(
            {
                "totals": summary["totals"],
                "wall_seconds": summary["wall_seconds"],
                "blocked_cohorts": summary["blocked_cohorts"],
                "not_converted_reasons": summary["not_converted_reasons"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 1 if summary["totals"]["cohorts_blocked"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
