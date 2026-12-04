"""Phân tích M2 bằng tiếng Việt từ gói đầu vào ngoại tuyến trích gọn đã xác minh."""
from collections import Counter
from functools import lru_cache
import hashlib
from html import escape
import json
import os
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
from IPython.display import HTML, display

DEFAULT_INPUTS = Path(__file__).resolve().parents[1] / "data/m2_final"
STATES = ["strict_success", "partial_success", "failed", "diagnostic_only"]
COLORS = ["#0e7490", "#d97706", "#be123c", "#64748b"]


@lru_cache(maxsize=1)
def load():
    folder = Path(os.environ.get("M2_REPORT_INPUTS", DEFAULT_INPUTS))
    receipt = json.loads((folder / "receipt.json").read_text(encoding="utf-8"))
    for name, expected in receipt["outputs_sha256"].items():
        if Path(name).name != name or hashlib.sha256((folder / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Đầu vào M2 không toàn vẹn: {name}; chạy lại prepare_m2_final.py")
    return dict(receipt=receipt, merge=json.loads((folder / "merge.json").read_text(encoding="utf-8")),
                benchmark=json.loads((folder / "benchmark.json").read_text(encoding="utf-8")),
                versions=pd.read_csv(folder / "versions.csv.gz"), members=pd.read_csv(folder / "members.csv"),
                cohorts=pd.read_csv(folder / "cohorts.csv"), kinds=pd.read_csv(folder / "element_kinds.csv"))


def fmt(value):
    if value is None or (not isinstance(value, (str, list, dict)) and pd.isna(value)):
        return "Chưa đo"
    if isinstance(value, (int, float)):
        text = f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}"
        return text.translate(str.maketrans({",": ".", ".": ","}))
    return str(value)


def table(caption, headers, rows):
    row = lambda values, tag: "".join(f"<{tag}>{escape(fmt(v))}</{tag}>" for v in values)
    display(HTML('<div class="m2-report-table-wrap"><table class="m2-report-table">'
                 f'<caption>{escape(caption)}</caption><thead><tr>{row(headers, "th")}</tr></thead><tbody>'
                 + "".join(f'<tr>{row(values, "td")}</tr>' for values in rows) + '</tbody></table></div>'))


def note(text):
    display(HTML(f'<div class="m2-report-notice" role="note">{escape(text)}</div>'))


def show(fig, title, x, y, **layout):
    options = dict(template="plotly_white", title=title, xaxis_title=x, yaxis_title=y,
                   separators=",.", height=430, font=dict(family="Arial, sans-serif", size=13),
                   margin=dict(l=70, r=25, t=75, b=100))
    options.update(layout)
    fig.update_layout(**options)
    fig.show(renderer="plotly_mimetype", config={"responsive": True, "displaylogo": False})


def paper_coverage(versions):
    frame = versions.assign(strict=versions.status.eq("strict_success"), body=versions.status.isin(STATES[:2]))
    papers = frame.groupby("arxiv_id").agg(versions=("version", "size"), strict=("strict", "sum"), body=("body", "sum"),
                                           max_version=("version", "max"), min_version=("version", "min"))
    return papers


MEMBER_LABELS = {"Khoi": "Khôi", "Dat": "Đạt", "Toan": "Toàn", "TuanAnh": "Tuấn Anh"}


def heading(text):
    display(HTML(f'<h2>{escape(text)}</h2>'))


def kpis(items):
    display(HTML('<div class="m2-kpis">' + ''.join(
        f'<div class="m2-kpi"><strong>{escape(str(value))}</strong><span>{escape(label)}</span></div>'
        for label, value in items) + '</div>'))


def extraction_by_member(versions, names):
    return [(name, int(((versions.member == name) & versions.status.isin(STATES[:2])).sum()),
             int((versions.member == name).sum())) for name in names]


def m2_results():
    d = load()
    v, cohorts, kinds, merge = d["versions"], d["cohorts"], d["kinds"], d["merge"]
    n, papers = len(v), paper_coverage(v)
    counts = v.status.value_counts().reindex(STATES, fill_value=0)
    body = int(counts.iloc[:2].sum())
    heading("Kết quả tổng quan")
    kpis([("Tỷ lệ trích xuất nội dung", fmt(100 * body / n) + "%"),
          ("Bài báo", fmt(len(papers))), ("Phiên bản", fmt(n)),
          ("Elements", fmt(merge["tables"]["elements"])),
          ("Hierarchy", fmt(merge["tables"]["hierarchy"])),
          ("BibTeX", fmt(merge["tables"]["bibtex"])),
          ("Thời gian trung bình", fmt(d["cohorts"].wall_seconds.sum() / len(papers)) + " giây/bài"),
          ("RSS đỉnh quan sát", fmt(d["cohorts"].peak_tree_rss_bytes.max() / 2**20) + " MiB")])
    names = list(d["members"].name)
    rates = extraction_by_member(v, names)
    values = [100 * accepted / total for _, accepted, total in rates]
    fig = go.Figure(go.Bar(x=[MEMBER_LABELS[name] for name in names], y=values,
                          text=[fmt(x) + "%" for x in values], textposition="outside",
                          marker_color=COLORS[0], customdata=[[a, t] for _, a, t in rates],
                          hovertemplate="%{x}<br>Tỷ lệ trích xuất nội dung: %{y:.2f}%<br>%{customdata[0]:,} / %{customdata[1]:,} phiên bản<extra></extra>"))
    show(fig, "Tỷ lệ trích xuất nội dung", "Thành viên", "Tỷ lệ trích xuất nội dung (%)", yaxis=dict(range=[0, 100]))
    note("Tỷ lệ được tính từ số phiên bản có nội dung được trích xuất trên tổng số phiên bản xử lý.")
    note(f"Tỷ lệ trích xuất nội dung của toàn nhóm đạt {fmt(100 * body / n)}% trên tập dữ liệu gồm {fmt(n)} phiên bản bài báo.")
    table("Tỷ lệ trích xuất nội dung theo thành viên", ["Thành viên", "Phiên bản có nội dung", "Tổng phiên bản", "Tỷ lệ trích xuất nội dung (%)"],
          [[MEMBER_LABELS[name], accepted, total, 100 * accepted / total] for name, accepted, total in rates])
    table("Phạm vi xử lý", ["Đại lượng", "Số lượng"],
          [["Thành viên", len(names)], ["Cohort (lô)", cohorts.cohort.nunique()], ["Bài báo", len(papers)], ["Phiên bản", n]])

    heading("Cấu trúc dữ liệu đầu ra")
    labels = {"elements": "Elements", "hierarchy": "Hierarchy", "bibtex": "BibTeX"}
    tables = list(merge["tables"])
    show(go.Figure(go.Bar(x=[labels[x] for x in tables], y=[merge["tables"][x] for x in tables], marker_color=COLORS[0])),
         "Số lượng bản ghi đầu ra", "Bảng dữ liệu", "Số bản ghi")
    note("Hierarchy lưu quan hệ phân cấp theo phiên bản; Elements lưu phần tử nội dung có thể dùng chung. Vì vậy, số bản ghi của hai bảng có ý nghĩa khác nhau.")
    table("Số dòng Elements, Hierarchy và BibTeX", ["Định danh", "Bảng", "Số dòng"],
          [[name, labels[name], rows] for name, rows in merge["tables"].items()])
    if not kinds.empty:
        total = int(kinds["count"].sum())
        if total != merge["tables"]["elements"]:
            raise ValueError("Số đếm theo loại phần tử không khớp bảng phần tử đã xác minh")
        order = kinds.sort_values("count")
        show(go.Figure(go.Bar(x=order["count"], y=order.kind, orientation="h", marker_color=COLORS[0])),
             "Phân bố loại phần tử trong Elements", "Số bản ghi Elements", "Loại phần tử", height=520)
        sentences = int(kinds.loc[kinds.kind == "sentence", "count"].sum())
        note(f"Câu văn (sentence) chiếm phần lớn với {fmt(sentences)} phần tử. Công thức, tiêu đề và hình/bảng được giữ thành các loại riêng để phục vụ phân tích cấu trúc; khối hình và bảng cùng dùng loại figure.")
        table("Chi tiết loại phần tử trong Elements", ["Loại phần tử", "Số bản ghi Elements", "Tỷ trọng (%)"],
              [[r.kind, int(r.count), 100 * r.count / total] for r in kinds.itertuples(index=False)])
    histogram = papers.versions.value_counts().sort_index()
    show(go.Figure(go.Bar(x=histogram.index, y=histogram.values, marker_color=COLORS[0])),
         "Số phiên bản trên mỗi bài báo", "Số phiên bản", "Số bài báo")
    note(f"Có {fmt(int(histogram.get(1, 0)))} bài báo chỉ có một phiên bản trong tập dữ liệu. Các bài có nhiều phiên bản tạo nhu cầu hợp nhất nội dung nhưng vẫn phải giữ hierarchy riêng cho từng phiên bản.")

    heading("Đánh giá chi tiết")
    table("Kết quả theo trạng thái — mẫu số là toàn bộ phiên bản xử lý", ["Trạng thái", "Số phiên bản", "Tỷ lệ (%)"],
          [[state, int(counts[state]), 100 * counts[state] / n] for state in STATES])
    table("Độ bao phủ bài báo trong tập phiên bản đã thu thập", ["Điều kiện", "Số bài báo"],
          [["Mọi phiên bản đạt strict", int((papers.strict == papers.versions).sum())],
           ["Ít nhất một phiên bản đạt strict", int((papers.strict > 0).sum())],
           ["Mọi phiên bản có nội dung", int((papers.body == papers.versions).sum())],
           ["Ít nhất một phiên bản có nội dung", int((papers.body > 0).sum())]])
    cross = pd.crosstab(v.status, v.original_status).reindex(STATES, fill_value=0)
    table("Đối chiếu kết quả cuối với trạng thái nguồn", ["Kết quả cuối", *list(cross.columns)],
          [[state, *[int(x) for x in cross.loc[state]]] for state in STATES])
    note("Kết quả failed có thể bao gồm trường hợp không có TeX hoặc không có nguồn. Partial success có nội dung phục hồi hữu ích nhưng không được đổi nhãn thành strict success.")
    quality = v.quality.value_counts(dropna=False)
    table("Nhãn chất lượng từ nguồn", ["Nhãn", "Số phiên bản"], [[str(k), int(x)] for k, x in quality.items()])
    table("Số đếm phục vụ đánh giá deduplication", ["Bảng", "Trước hợp nhất", "Sau hợp nhất", "Mức giảm"],
          [[labels[name], None, rows, "Chưa đo"] for name, rows in merge["tables"].items() if name in {"elements", "bibtex"}])


def m2_benchmark():
    d = load()
    members, cohorts, merge = d["members"], d["cohorts"], d["merge"]
    wall, active = cohorts.wall_seconds.sum(), cohorts.active_parsing_seconds.sum()
    rss = int(cohorts.peak_tree_rss_bytes.max())
    publications = int(cohorts.publications.sum())
    member_bytes = int(members.final_output_storage_bytes.sum())
    names = [MEMBER_LABELS[name] for name in members.name]
    kpis([("Thời gian trung bình", fmt(wall / publications) + " giây/bài"),
          ("RSS đỉnh quan sát", fmt(rss / 2**20) + " MiB"),
          ("Dung lượng hợp nhất", fmt(merge["consolidated_parquet_bytes"] / 2**20) + " MiB")])
    table("Tổng hợp hiệu năng", ["Đại lượng", "Giá trị", "Đơn vị / phạm vi"],
          [["Tổng wall time các cohort", wall, "giây; thời gian cộng dồn"],
           ["Thời gian trung bình", wall / publications, "giây/bài"],
           ["Thời gian phân tích chủ động", active, "giây; thành phần được đo riêng"],
           ["RSS đỉnh quan sát", rss / 2**20, "MiB; lớn nhất trên cây tiến trình"],
           ["Tổng đầu ra bốn thành viên", member_bytes, "bytes; 12 tệp Parquet"],
           ["Đầu ra hợp nhất toàn nhóm", merge["consolidated_parquet_bytes"], "bytes; 3 tệp Parquet"]])
    show(go.Figure(go.Bar(x=names, y=members.total_cohort_wall_seconds / members.publications, marker_color=COLORS[0],
                         hovertemplate="%{x}<br>%{y:.2f} giây/bài<extra></extra>")),
         "Thời gian xử lý trung bình theo thành viên", "Thành viên", "Thời gian (giây/bài)")
    fastest, slowest = members.total_cohort_wall_seconds.div(members.publications).min(), members.total_cohort_wall_seconds.div(members.publications).max()
    note(f"Thời gian xử lý trung bình của toàn nhóm là {fmt(wall / publications)} giây/bài, tính từ tổng wall time của các cohort.")
    show(go.Figure(go.Bar(x=names, y=members.peak_observed_process_tree_rss_bytes / 2**20, marker_color=COLORS[1])),
         "Bộ nhớ RSS đỉnh theo thành viên", "Thành viên", "RSS (MiB)")
    note(f"RSS đỉnh lớn nhất quan sát được là {fmt(rss / 2**20)} MiB. Giá trị nhóm lấy đỉnh lớn nhất giữa các lượt đo, không cộng đỉnh bộ nhớ của bốn thành viên.")
    show(go.Figure(go.Bar(x=names, y=members.final_output_storage_bytes / 2**20, marker_color=COLORS[0])),
         "Dung lượng đầu ra theo thành viên", "Thành viên", "Dung lượng (MiB)")
    note(f"Tổng đầu ra của bốn thành viên là {fmt(member_bytes / 2**20)} MiB; ba tệp hợp nhất chiếm {fmt(merge['consolidated_parquet_bytes'] / 2**20)} MiB. Đây là hai tập tệp khác nhau, không dùng chênh lệch dung lượng để suy ra tỷ lệ deduplication.")
    fig = go.Figure()
    for name in members.name:
        rows = cohorts[cohorts.member == name]
        fig.add_scatter(name=MEMBER_LABELS[name], x=rows.cohort, y=rows.wall_seconds, mode="markers", customdata=rows.versions,
                        hovertemplate="Cohort %{x}<br>%{y:.2f} giây<br>%{customdata:,} phiên bản<extra>" + MEMBER_LABELS[name] + "</extra>")
    show(fig, "Biến thiên thời gian theo cohort", "Mã cohort", "Wall time (giây)", legend=dict(orientation="h", y=-.2))
    note(f"Thời gian giữa các cohort biến thiên từ {fmt(cohorts.wall_seconds.min())} đến {fmt(cohorts.wall_seconds.max())} giây. Biểu đồ cho thấy chi phí xử lý không đồng đều; cần xét số phiên bản, cấu trúc tài liệu và nhánh phục hồi khi phân tích nguyên nhân.")
    records = list(members.itertuples(index=False))
    table("Khối lượng công việc theo thành viên", ["Thành viên", "Số cohort", "Số bài báo", "Số phiên bản"],
          [[MEMBER_LABELS[r.name], int(r.cohorts), int(r.publications), int(r.versions)] for r in records])
    table("Chi tiết thời gian", ["Thành viên", "Wall time (giây)", "Giây/bài", "Phân tích chủ động (giây)"],
          [[MEMBER_LABELS[r.name], r.total_cohort_wall_seconds, r.total_cohort_wall_seconds / r.publications, r.active_parsing_wall_seconds_summed] for r in records])
    table("Chi tiết tài nguyên", ["Thành viên", "RSS đỉnh (MiB)", "Đầu ra (MiB)"],
          [[MEMBER_LABELS[r.name], r.peak_observed_process_tree_rss_bytes / 2**20, r.final_output_storage_bytes / 2**20] for r in records])
