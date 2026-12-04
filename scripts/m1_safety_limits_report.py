"""E5: thống kê giới hạn an toàn từ validation, hoàn toàn ngoại tuyến.

Chỉ đọc đầu vào; không giải nén archive, gọi API hoặc nhập mô-đun runtime.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any


REPO = Path(__file__).resolve().parents[1]
# Đọc thẳng JSON để giữ cam kết không nhập mô-đun runtime; cùng nguồn với
# src/m1/runtime/final_runtimes.py.
FINAL_RUNTIMES = json.loads((REPO / "config" / "m1_final_runtimes.json").read_text(encoding="utf-8"))


def member_runtime(member: str) -> str:
    """Runtime official khai báo cho thành viên; thiếu khai báo là lỗi."""
    try:
        return FINAL_RUNTIMES["member_runtimes"][str(member)]
    except KeyError as exc:
        raise ValueError(f"Chưa khai báo runtime chốt cho {member}") from exc
LIMITS = {"archive_bytes": 100 * 1024**2, "extracted_bytes": 1024**3,
          "archive_members": 10000, "response_bytes": 10_000_000}
METRICS = ("archive_bytes", "extracted_bytes", "kept_bytes", "kept_files",
           "removed_files", "source_files_lower_bound", "archive_members")
RESPONSE_KEYS = {"response_bytes", "response_size_bytes", "http_response_bytes"}


def _number(value: Any) -> bool:
    return type(value) is int and value >= 0


def distribution(values: list[int], population: int) -> dict:
    """Phân vị nội suy tuyến tính tại (n−1)p; tập rỗng trả null."""
    ordered = sorted(values)

    def quantile(p: float) -> float | None:
        if not ordered:
            return None
        position = (len(ordered) - 1) * p
        lo, hi = math.floor(position), math.ceil(position)
        return ordered[lo] + (ordered[hi] - ordered[lo]) * (position - lo)

    return {"n": len(values), "population": population,
            "missing": population - len(values), "sum": sum(values),
            **{name: quantile(p) for name, p in
               (("p50", .5), ("p90", .9), ("p99", .99), ("p99.9", .999))},
            "max": max(values) if values else None}


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _containers(value: Any, label: str) -> list[tuple[str, dict]]:
    if not isinstance(value, dict) or any(not isinstance(x, dict) for x in value.values()):
        raise ValueError(f"{label}: cần object có các giá trị object")
    return list(value.items())


def version_rows(report: dict, member: str) -> list[dict]:
    """Mỗi khóa (MSSV, arxiv_id, version) xuất hiện đúng một lần."""
    rows, seen = [], set()
    for cohort, data in _containers(report.get("cohorts"), "cohorts"):
        papers = data.get("integrity", {}).get("papers")
        for aid, paper in _containers(papers, "integrity.papers"):
            if paper.get("arxiv_id") != aid or str(paper.get("mssv")) != member:
                raise ValueError("Identity paper không khớp validation")
            for version, record in _containers(paper.get("versions"), "versions"):
                key = (member, aid, version)
                if key in seen or record.get("versioned_id") != aid + version:
                    raise ValueError("Phiên bản trùng hoặc sai identity")
                seen.add(key)
                row = {"mssv": member, "cohort": cohort, "arxiv_id": aid,
                       "versioned_id": aid + version,
                       "status": record.get("status"),
                       "content_type": record.get("content_type"),
                       "error": record.get("error")}
                for name in ("archive_bytes", "extracted_bytes", "kept_bytes", "removed_files"):
                    value = record.get(name)
                    if value is not None and not _number(value):
                        raise ValueError(f"{aid + version}: {name} không hợp lệ")
                    row[name] = value
                files = record.get("files")
                row["kept_files"] = len(files) if isinstance(files, list) else None
                # removed_files chỉ đếm tệp phụ bị lọc trước chính sách BBL.
                policy = record.get("bbl_policy") or {}
                bbl_removed = sum(item.get("status") in {
                    "removed_bib_present", "removed_bibitem_in_tex", "converted_and_removed",
                } for item in policy.get("items", []))
                row["source_files_lower_bound"] = (
                    row["kept_files"] + row["removed_files"] + bbl_removed
                    if row["kept_files"] is not None and row["removed_files"] is not None else None
                )
                # Không thay số member (có cả directory) bằng số file sau lọc.
                members = record.get("archive_members")
                if members is not None and not _number(members):
                    raise ValueError("archive_members không hợp lệ")
                row["archive_members"] = members
                rows.append(row)
    return rows


def summarize(rows: list[dict]) -> dict:
    """Tính lại từ số đo gốc cho từng thành viên và toàn nhóm."""
    metrics = {}
    for metric in METRICS:
        measured = [row for row in rows if row.get(metric) is not None]
        stats = distribution([row[metric] for row in measured], len(rows))
        stats["max_ids"] = [row["versioned_id"] for row in measured
                            if row[metric] == stats["max"]]
        stats["unit"] = "byte/phiên bản" if metric.endswith("bytes") else "tệp/phiên bản"
        if metric == "archive_members":
            stats["unit"] = "member/phiên bản"
        limit = LIMITS.get(metric)
        if metric == "source_files_lower_bound":
            limit = LIMITS["archive_members"]
        stats["limit"] = limit
        if limit is not None:
            equal = [row["versioned_id"] for row in measured if row[metric] == limit]
            over = [row["versioned_id"] for row in measured if row[metric] > limit]
            stats.update(equal_count=len(equal), equal_ids=equal,
                         over_count=len(over), over_ids=over,
                         over_rate={"numerator": len(over), "denominator": len(measured),
                                    "value": len(over) / len(measured) if measured else None,
                                    "unit": "phiên bản/phiên bản có phép đo"},
                         max_to_limit={"numerator": stats["max"], "denominator": limit,
                                       "value": stats["max"] / limit if measured else None,
                                       "unit": "tỷ phần giới hạn"})
        metrics[metric] = stats
    exceptions = [row for row in rows if row["status"] not in {
        "success", "no_tex_source", "withdrawn_version",
    }]
    return {"versions": len(rows), "status_counts": dict(sorted(Counter(
        row["status"] for row in rows).items())), "metrics": metrics,
        "exceptions": exceptions}


def s2_measurements(root: Path) -> dict:
    """Chỉ nhận trường đo HTTP rõ nghĩa trong checkpoint/manifest S2.

    Kích thước JSON trên đĩa hoặc max_response_bytes không phải kích thước HTTP.
    Không ghi body/header/key hay nội dung checkpoint vào báo cáo.
    """
    sources, readings, unmeasured = [], [], 0
    for path in sorted(root.rglob("*.json")):
        parts = [p.lower() for p in path.relative_to(root).parts]
        if not any("s2" in part for part in parts):
            continue
        if "checkpoint" not in path.name.lower() and "manifest" not in path.name.lower():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        sources.append({"path": str(path), "sha256": _sha(path)})
        found = []

        def visit(value: Any) -> None:
            if isinstance(value, dict):
                for key, child in value.items():
                    if key in RESPONSE_KEYS and _number(child):
                        found.append(child)
                    elif isinstance(child, (dict, list)):
                        visit(child)
            elif isinstance(value, list):
                for child in value:
                    visit(child)

        visit(data)
        unmeasured += not bool(found)
        readings.extend(found)
    return {"evidence_status": "có phép đo" if readings else "chưa có bằng chứng",
            "sources": sources, "checkpoints_without_measurements": unmeasured,
            "distribution": distribution(readings, len(readings)),
            "unit": "byte/trường đo phản hồi trong checkpoint (không khử trùng request)",
            "limit": LIMITS["response_bytes"],
            "equal_count": sum(x == LIMITS["response_bytes"] for x in readings),
            "over_count": sum(x > LIMITS["response_bytes"] for x in readings)}


def build_report(root: Path, config: Path = REPO / "config/group10_id_ranges.json") -> dict:
    """Chọn validation cập nhật mới nhất; thiếu/sai runtime không dùng bản cũ bù."""
    root = root.resolve(strict=True)
    expected = [str(x["mssv"]) for x in json.loads(config.read_text())["members"]]
    members, all_rows, inputs, issues, missing = {}, [], [], [], []
    for member in expected:
        candidates = sorted((root / member / "06_validation").glob("*/validation_report.json"))
        if not candidates:
            missing.append(member)
            members[member] = {"status": "MISSING", **summarize([])}
            continue
        loaded = [(json.loads(p.read_text(encoding="utf-8")), p) for p in candidates]
        report, path = max(loaded, key=lambda item: (item[0].get("updated_at") or "", str(item[1])))
        inputs.append({"mssv": member, "path": str(path), "sha256": _sha(path),
                       "updated_at": report.get("updated_at"),
                       "code_commit": report.get("code_commit"),
                       "selection_fingerprint": report.get("selection_fingerprint"),
                       "evidence_fingerprint": report.get("evidence_fingerprint", {}).get("sha256"),
                       "other_reports_not_combined": [str(p) for p in candidates if p != path]})
        if (str(report.get("mssv")) != member or report.get("code_commit") != member_runtime(member)
                or report.get("status") != "completed"
                or report.get("scope") != "member_full_assignment"):
            issues.append({"mssv": member, "issue": "validation_identity_runtime_scope_status"})
            members[member] = {"status": "INVALID", **summarize([])}
            continue
        rows = version_rows(report, member)
        members[member] = {"status": "OBSERVED", **summarize(rows)}
        all_rows.extend(rows)
    return {"schema_version": 1, "experiment": "E5", "status": "INCOMPLETE" if missing or issues else "COMPLETE",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "runtimes": FINAL_RUNTIMES["member_runtimes"], "script_sha256": _sha(Path(__file__)),
            "root": str(root), "config_sha256": _sha(config),
            "expected_members": expected, "missing_members": missing, "issues": issues,
            "inputs": inputs, "selection_policy": "latest updated_at then filename; no fallback; no combining reports",
            "quantile_method": "linear interpolation at (n-1)*p; observed values only",
            "limitations": [
                "Phép đo thiếu giữ null; không nội suy thành viên chưa có validation.",
                "source_files_lower_bound = len(files) + removed_files + BBL đã đưa ra artifact; không đếm directory.",
                "MAX_MEMBERS đếm cả directory; số member chính xác chưa có thì không chứng minh ngưỡng 10000.",
                "extracted_bytes là tổng file payload; giới hạn gzip còn áp lên tar có header/padding.",
                "Lỗi extraction có thể mất metrics; không suy không vượt giới hạn từ số đếm 0 lỗi size_limit.",
                "Validation ghi runtime kiểm định; run_id/completed_at có thể thuộc phiên thu thập trước đó.",
                "E5 mô tả dữ liệu quan sát; không chứng minh giới hạn tối ưu hoặc bao phủ corpus tương lai.",
            ], "limits": LIMITS, "members": members, "group": summarize(all_rows),
            "s2": s2_measurements(root)}


def write_outputs(report: dict, prefix: Path) -> None:
    """Ghi JSON chi tiết và CSV phân phối/ngoại lệ, ngoài cây dữ liệu đầu vào."""
    prefix = prefix.resolve()
    root = Path(report["root"]).resolve()
    if prefix.is_relative_to(root):
        raise ValueError("Output phải nằm ngoài cây dữ liệu nguồn")
    prefix.parent.mkdir(parents=True, exist_ok=True)
    prefix.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=2,
                                                      allow_nan=False) + "\n", encoding="utf-8")
    columns = ["scope", "kind", "metric", "unit", "n", "population", "missing", "sum",
               "p50", "p90", "p99", "p99.9", "max", "limit", "equal_count", "over_count",
               "equal_ids", "over_ids", "versioned_id", "status", "content_type", "error"]
    with prefix.with_suffix(".csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for scope, summary in [("group", report["group"]), *report["members"].items()]:
            for metric, stats in summary["metrics"].items():
                writer.writerow({"scope": scope, "kind": "distribution", "metric": metric,
                                 **{key: json.dumps(value, ensure_ascii=False) if isinstance(value, list)
                                    else value for key, value in stats.items()}})
            for row in summary["exceptions"]:
                writer.writerow({"scope": scope, "kind": "exception", **row,
                                 "error": json.dumps(row["error"], ensure_ascii=False)})
        s2 = report["s2"]
        writer.writerow({"scope": "s2", "kind": "distribution", "metric": "response_bytes",
                         **s2["distribution"], "unit": s2["unit"], "limit": s2["limit"],
                         "equal_count": s2["equal_count"], "over_count": s2["over_count"],
                         "status": s2["evidence_status"]})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out-prefix", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = build_report(args.root)
        write_outputs(report, args.out_prefix)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.exit(2, f"E5: không tạo được báo cáo ({type(exc).__name__}).\n")
    print(f"E5 {report['status']}: {report['group']['versions']} phiên bản; "
          f"thiếu {','.join(report['missing_members']) or 'không'}")
    return 0 if report["status"] == "COMPLETE" else 1


if __name__ == "__main__":
    raise SystemExit(main())
