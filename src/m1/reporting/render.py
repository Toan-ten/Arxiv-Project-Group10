"""Hiển thị thống kê M1: bảng Markdown cho báo cáo kỹ thuật và tệp JSON chuẩn."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional


def _fmt_rate(val: Optional[float], suffix: str = "%") -> str:
    """Format nullable percentage/rate for Markdown tables."""
    if val is None:
        return "N/A"
    return f"{val}{suffix}"


def format_markdown_summary(stats: Dict[str, Any]) -> str:
    """Format computed statistics into standard, verified Markdown for technical reports."""
    prov = stats.get("provenance", {})
    reconciled_badge = "ĐẠT (Balanced)" if stats.get("is_reconciled") else "CẦN KIỂM TRA (Unbalanced)"

    lines = [
        "### Báo cáo kiểm toán và thống kê thu thập dữ liệu Milestone 1",
        "",
        "#### 1. Xuất xứ kiểm toán (Audit Provenance)",
        "",
        "| Thuộc tính | Giá trị |",
        "|---|---|",
        f"| Thời điểm tạo báo cáo | `{prov.get('report_generated_at', 'N/A')}` |",
        f"| Mã băm mã nguồn (Commit) | `{prov.get('repository_commit', 'N/A')}` |",
        f"| Thư mục lưu trữ Corpus | `{prov.get('corpus_root', 'N/A')}` |",
        f"| Phiên bản định nghĩa số liệu | `v{prov.get('metric_definition_version', 'N/A')}` |",
        f"| Phiên bản hợp đồng lưu trữ | `v{prov.get('storage_contract_version', 'N/A')}` |",
        f"| Trạng thái đối chiếu số liệu | **{reconciled_badge}** |",
        "",
        "#### 2. Chỉ số tiến độ các giai đoạn & Chất lượng M1 (Canonical Stage Metrics)",
        "",
        "| Chỉ số kiểm toán M1 | Số lượng | Tỷ lệ (%) / Mẫu số | Ghi chú |",
        "|---|---:|---:|---|",
        f"| Tổng định danh phân công (assigned_candidates) | {stats['assigned_candidates']:,} | 100.0% | Dải ID cấu hình |",
        f"| Bài báo tồn tại trên arXiv (found_papers) | {stats['found_papers']:,} | {_fmt_rate(stats['found_papers'] / stats['assigned_candidates'] * 100 if stats['assigned_candidates'] > 0 else None)} | Ứng viên thực tế |",
        f"| Bài báo không tồn tại (confirmed_not_found) | {stats['confirmed_not_found']:,} | {_fmt_rate(stats['confirmed_not_found'] / stats['assigned_candidates'] * 100 if stats['assigned_candidates'] > 0 else None)} | Xác nhận âm tính |",
        f"| Bài báo hoàn tất mã nguồn (source_complete) | {stats['source_complete_papers']:,} | {_fmt_rate(stats['source_completion_rate'])} | Trên bài tìm thấy (found) |",
        f"| Bài báo hoàn tất siêu dữ liệu (metadata_complete) | {stats['metadata_complete_papers']:,} | {_fmt_rate(stats['metadata_completion_rate'])} | Trên bài tìm thấy (found) |",
        f"| Bài báo hoàn tất trích dẫn (references_complete) | {stats['complete_reference_papers']:,} | {_fmt_rate(stats['references_coverage_rate'])} | Trên bài tìm thấy (found) |",
        f"| Bài báo hoàn tất toàn diện M1 (m1_complete) | {stats['m1_complete_papers']:,} | {_fmt_rate(stats['m1_completion_rate'])} | Đạt 100% tiêu chí M1 |",
        f"| Bài báo thu thập dở dang (partial_papers) | {stats['partial_papers']:,} | Cần resume | Giai đoạn chưa hoàn tất |",
        f"| Bài báo thất bại (failed_papers) | {stats['failed_papers']:,} | Cần xử lý lỗi | Gặp lỗi terminal |",
        f"| Bài báo bị gián đoạn (interrupted_papers) | {stats['interrupted_papers']:,} | Cần resume | Do timeout / cancel |",
        f"| Bài báo có vi phạm tính toàn vẹn (integrity_failed) | {stats['integrity_failed_papers']:,} | Cần kiểm toán | Sai SHA/tệp rác |",
        "",
        "#### 3. Thống kê bóc tách phiên bản (Version-Level Statistics)",
        "",
        "| Phân loại phiên bản | Số lượng | Tỷ lệ (%) / Mẫu số | Ghi chú |",
        "|---|---:|---:|---|",
        f"| Tổng phiên bản quan sát được (total_discovered_versions) | {stats['total_discovered_versions']:,} | 100.0% | Từ bài tìm thấy |",
        f"| Phiên bản trích xuất TeX thành công (successful_tex) | {stats['successful_tex_versions']:,} | {_fmt_rate(stats['version_extraction_success_rate'])} | Có tệp .tex xác minh |",
        f"| Phiên bản không chứa TeX hợp lệ (no_tex_source) | {stats['no_tex_versions']:,} | {_fmt_rate(stats['no_tex_rate'])} | Terminal hợp lệ |",
        f"| Phiên bản bị rút / huỷ (withdrawn_version) | {stats.get('withdrawn_versions', 0):,} | {_fmt_rate(stats.get('withdrawn_rate'))} | Terminal hợp lệ |",
        f"| Tổng phiên bản kết thúc (terminal_versions) | {stats['terminal_versions']:,} | {_fmt_rate(stats['terminal_versions'] / stats['total_discovered_versions'] * 100 if stats['total_discovered_versions'] > 0 else None)} | success + no_tex + withdrawn |",
        f"| Phiên bản chưa xong (incomplete_versions) | {stats['incomplete_versions']:,} | {_fmt_rate(stats['incomplete_versions'] / stats['total_discovered_versions'] * 100 if stats['total_discovered_versions'] > 0 else None)} | pending / in_progress |",
        f"| Phiên bản bóc tách lỗi (failed_versions) | {stats['failed_versions']:,} | {_fmt_rate(stats['failed_versions'] / stats['total_discovered_versions'] * 100 if stats['total_discovered_versions'] > 0 else None)} | Lỗi nguồn arXiv |",
        "",
        "#### 4. Thống kê quan hệ trích dẫn (References Statistics)",
        "",
        "| Chỉ số trích dẫn | Giá trị | Ghi chú |",
        "|---|---:|---|",
        f"| Bài báo trích dẫn hoàn tất (complete_refs) | {stats['complete_reference_papers']:,} | Đạt coverage.complete |",
        f"| Bài báo trích dẫn dở dang (partial_refs) | {stats['partial_reference_papers']:,} | Cần bổ sung trích dẫn |",
        f"| Bài báo trích dẫn lỗi (failed_refs) | {stats['failed_reference_papers']:,} | Lỗi API S2 |",
        f"| Bài báo chưa thu thập trích dẫn (not_attempted) | {stats['not_attempted_reference_papers']:,} | Chưa cào |",
        f"| Tổng mục references thô trong danh sách hoàn tất | {stats['total_complete_reference_records']:,} | Bao gồm mục thiếu arXiv ID |",
        f"| References thô trung bình / bài có danh sách hoàn tất | {stats['average_references_per_paper'] if stats['average_references_per_paper'] is not None else 'N/A'} | Tổng mục thô / `complete_reference_papers` |",
        f"| Metadata references đầy đủ | {_fmt_rate(stats['reference_metadata_success_rate'])} | {stats['reference_metadata_complete_records']:,}/{stats['total_complete_reference_records']:,}; title, authors, ngày, S2 ID; arXiv ID tùy chọn |",
        f"| Mục thô có arXiv ID | {_fmt_rate(stats['reference_arxiv_id_coverage_rate'])} | {stats['reference_arxiv_id_records']:,}/{stats['total_complete_reference_records']:,}; CSV có thể gộp cạnh trùng |",
        "",
        "#### 5. Bảng kiểm tra đối chiếu số liệu (Reconciliation Summary)",
        "",
        "| Hạng mục đối chiếu | Giá trị tính toán | Kỳ vọng | Kết luận |",
        "|---|---:|---:|:---:|",
        f"| Cân bằng tập định danh phân công | {stats['reconciliation']['paper_population_balance']:,} | {stats['assigned_candidates']:,} | {'KHỚP' if stats['reconciliation']['paper_population_balance'] == stats['assigned_candidates'] else 'LỆCH'} |",
        f"| Cân bằng vòng đời bài tìm thấy | {stats['reconciliation']['found_lifecycle_balance']:,} | {stats['found_papers']:,} | {'KHỚP' if stats['reconciliation']['found_lifecycle_balance'] == stats['found_papers'] else 'LỆCH'} |",
        f"| Cân bằng phân loại phiên bản | {stats['reconciliation']['version_balance']:,} | {stats['total_discovered_versions']:,} | {'KHỚP' if stats['reconciliation']['version_balance'] == stats['total_discovered_versions'] else 'LỆCH'} |",
        f"| Thứ bậc M1 complete (M1 <= Source, Meta, Refs) | {stats['m1_complete_papers']:,} <= {min(stats['source_complete_papers'], stats['metadata_complete_papers'], stats['references_complete_papers']):,} | Hợp lệ | {'HỢP LỆ' if stats['reconciliation']['m1_hierarchy_valid'] else 'VI PHẠM'} |",
    ]
    return "\n".join(lines) + "\n"


def export_report_json(stats: Dict[str, Any], out_path: Path) -> None:
    """Save canonical statistics dictionary as structured, indented JSON."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8")
