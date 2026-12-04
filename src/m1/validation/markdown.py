"""Hiển thị báo cáo kiểm toàn vẹn cohort dưới dạng Markdown."""

from __future__ import annotations

from src.m1.validation.models import CohortIntegrityReport


def format_integrity_report_markdown(report: CohortIntegrityReport) -> str:
    """Định dạng kết quả kiểm toán toàn vẹn cohort thành tài liệu Markdown có cấu trúc."""
    lines = [
        f"### Storage Contract & Data Integrity Audit Report" + (f" — Cohort {report.cohort_number:04d}" if report.cohort_number is not None else ""),
        "",
        "#### 1. Tổng quan kiểm toán tính toàn vẹn (Integrity Overview)",
        "",
        "| Chỉ tiêu kiểm toán | Số lượng | Tỷ lệ (%) / Đánh giá |",
        "|---|---:|---:|",
        f"| Tổng số bài báo ứng viên | {report.total_candidates:,} | 100.0% |",
        f"| Hồ sơ đạt chuẩn hợp lệ (valid) | {report.valid_count:,} | {round(report.valid_count / report.total_candidates * 100.0, 1) if report.total_candidates else 0.0}% |",
        f"| Hồ sơ chưa hoàn tất (incomplete / partial) | {report.incomplete_count:,} | Cần resume |",
        f"| Hồ sơ hỏng (corrupted checksum / files) | {report.corrupted_count:,} | Cần khôi phục |",
        f"| Hồ sơ không hợp lệ (contract / schema invalid) | {report.invalid_count:,} | Lỗi contract |",
        f"| Hồ sơ chưa khởi tạo (missing) | {report.missing_count:,} | Chưa crawl |",
        f"| Bài báo hoàn tất mã nguồn (source_complete) | {report.source_complete_count:,} | Checksum verified |",
        f"| Bài báo hoàn tất toàn diện M1 (m1_complete) | {report.m1_complete_count:,} | Sẵn sàng nghiệm thu |",
        "",
        "#### 2. Phân loại vi phạm theo danh mục (Violations by Category)",
        "",
        "| Danh mục vi phạm | Số lượng vi phạm |",
        "|---|---:|",
    ]
    if report.violations_by_category:
        for cat, cnt in sorted(report.violations_by_category.items()):
            lines.append(f"| `{cat}` | {cnt:,} |")
    else:
        lines.append("| Không phát hiện vi phạm nào | 0 |")

    lines.append("")
    return "\n".join(lines) + "\n"
