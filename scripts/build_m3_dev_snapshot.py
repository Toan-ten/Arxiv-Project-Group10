"""Khóa snapshot dev nhóm cho M3 (M3-V2-01) từ kết quả kiểm toán đã có.

Công cụ chỉ đọc snapshot và báo cáo kiểm toán; mọi đầu ra ghi vào một thư mục mới:

- ``input_manifest.json``: nguồn, revision, commit, dải ID, SHA các bằng chứng.
- ``input_quality.json`` (bản sao) và ``input_quality_summary.md``.
- ``known_issues.json``: lỗi đã biết, ảnh hưởng tới M3 và thẻ xử lý.
- ``articles_by_member/<MSSV>.csv`` và ``eligibility_summary.json``.
- ``m2_version_status.json``: trạng thái parse M2 theo phiên bản, khi có.
- ``README.md`` và ``checksums.sha256``.

Snapshot dev là provisional; nó không chứng nhận dữ liệu cuối.

Ví dụ::

    python scripts/build_m3_dev_snapshot.py \\
        --sources local_runs/m3_group/sources.json \\
        --snapshot local_runs/m3_group/group_snapshot_m2temp \\
        --audit-dir local_runs/m3_group/audit_m2temp \\
        --verification local_runs/m3_group/m3v2_01_dev_snapshot/verification_2026-11-30.json \\
        --output local_runs/m3_group/m3v2_01_dev_snapshot
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import shutil
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

SNAPSHOT_ID = "m3-dev-2026-11-30"
ASSIGNED_PER_MEMBER = 5000
AUDIT_FILES = ("group_input_manifest.json", "group_input_quality.json", "group_input_articles.csv")
ARTICLE_COLUMNS = ("arxiv_id", "has_paper", "coverage_group", "structurally_eligible",
                   "reference_count", "bibtex_count", "element_count", "hierarchy_edge_count",
                   "m1_references_status", "m1_metadata_status", "m1_ready_for_m3", "missing_reason")
MISSING_REASON = {
    "both": "",
    "references_only": "no_bibtex_rows",
    "bibtex_only": "no_reference_rows_with_arxiv_id",
    "neither": "no_bibtex_and_no_reference_rows",
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _git_head(repo: Path) -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _member_articles(rows: list[dict[str, str]], member_id: str) -> list[dict[str, str]]:
    selected = sorted((row for row in rows if row["member_id"] == member_id), key=lambda r: r["arxiv_id"])
    out = []
    for row in selected:
        item = {column: row.get(column, "") for column in ARTICLE_COLUMNS if column != "missing_reason"}
        reason = MISSING_REASON[row["coverage_group"]]
        if row["has_paper"] != "True":
            reason = ";".join(filter(None, ["no_papers_row", reason]))
        item["missing_reason"] = reason
        out.append(item)
    return out


def _version_status(path: Path) -> dict:
    counts: Counter[str] = Counter()
    papers: dict[str, set[str]] = {}
    errors: Counter[str] = Counter()
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            counts[row["status"]] += 1
            papers.setdefault(row["arxiv_id"], set()).add(row["status"])
            if row["status"] != "success" and row.get("error"):
                errors[row["error"].split(":")[0]] += 1
    all_success = sorted(aid for aid, statuses in papers.items() if statuses == {"success"})
    return {"source": str(path), "source_sha256": sha256_file(path), "versions": sum(counts.values()),
            "status_counts": dict(sorted(counts.items())), "papers": len(papers),
            "papers_all_versions_success": len(all_success), "all_versions_success_ids": all_success,
            "top_error_kinds": dict(errors.most_common(15))}


def known_issues(quality: dict, articles: list[dict[str, str]]) -> list[dict]:
    """Liệt kê lỗi đã biết; số liệu lấy trực tiếp từ báo cáo kiểm toán."""
    issues: list[dict] = []

    def add(code, members, table, count, examples, impact, card, status="accepted_for_dev"):
        issues.append({"code": code, "members": members, "table": table, "count": count,
                       "examples": examples, "m3_impact": impact, "handled_by": card, "status": status})

    missing: dict[str, list[str]] = {}
    for row in articles:
        if row["has_paper"] != "True":
            missing.setdefault(row["member_id"], []).append(row["arxiv_id"])
    for member, ids in sorted(missing.items()):
        add("papers_row_missing", [member], "papers", len(ids), sorted(ids),
            "Bài không có metadata trong papers; không chọn làm bài thủ công/valid/test ở giai đoạn dev.",
            "M1 chạy lại (source-extract-v2) → M3-V2-12")
    for report in quality["member_reports"]:
        member = report["member_id"]
        for code, count in sorted(report.get("integrity_errors", {}).items()):
            examples = [e.get("key") for e in report.get("integrity_examples", {}).get(code, [])]
            impact = ("Entry không có khóa ổn định; loại khỏi nhãn cho tới khi M2 sửa." if code == "bibtex_empty_key"
                      else "Bảng M2 có bài không có hàng papers; loại khỏi pool cho tới khi M1/M2 thống nhất.")
            add(code, [member], code.split("_")[0], count, examples, impact, "M3-V2-02 (yêu cầu M2) → M3-V2-12")
        fields = report.get("field_quality", {})
        venue = fields.get("papers", {}).get("venue", {})
        if venue.get("null") == venue.get("rows") and venue.get("rows"):
            add("venue_all_null", [member], "papers", venue["null"], [],
                "Không dùng venue làm đặc trưng trên dữ liệu dev.", "M1 chạy lại (m1-tables-v2)")
        for table, column in (("references", "ref_title"), ("elements", "content")):
            count = fields.get(table, {}).get(column, {}).get("control_character")
            if count:
                add("control_character", [member], f"{table}.{column}", count, [],
                    "Chuẩn hóa văn bản trước khi tính đặc trưng tiêu đề.",
                    "M1 chạy lại (references) / M2 cuối (elements); M3-V2-07")
        ready = report.get("m1_ready_for_m3_count")
        add("m1_validation_not_ready" if ready == 0 else "m1_validation_absent", [member], "m1_validation",
            ready, [], "Bảng M1 của snapshot dev chưa được chứng nhận; kết quả trên đó là provisional.",
            "M1 chạy lại → verify_m1_group_tables → M3-V2-12")
    differences = sorted({m for members in quality.get("schema_differences", {}).values() for m in members})
    if differences:
        add("schema_differs_across_members", differences, ",".join(
            t for t, m in quality["schema_differences"].items() if m), len(differences),
            quality.get("dictionary_type_differences", []),
            "Loader M3 phải ép về schema chung; bản cuối phải theo hợp đồng M3-V2-02.", "M3-V2-02 → M2 cuối")
    nullable = quality.get("required_fields_declared_nullable", [])
    if nullable:
        add("required_key_declared_nullable", sorted({x.split(".")[0] for x in nullable}), "*",
            len(nullable), nullable,
            "Giá trị hiện không null nhưng schema chưa khai báo NOT NULL; hợp đồng cuối yêu cầu nullable=False.",
            "M1 chạy lại (m1-tables-v2) / M3-V2-02")
    refs = Counter((row["member_id"], row["m1_references_status"]) for row in articles)
    for (member, status), count in sorted(refs.items()):
        if status in {"missing", "not_found"}:
            add(f"m1_references_{status}", [member], "references", count, [],
                "Bài thiếu bằng chứng references S2; không suy diễn là không có tham chiếu.",
                "M1 chạy lại (pha S2) → M3-V2-12")
    return issues


def eligibility(articles_by_member: dict[str, list[dict[str, str]]], manual_count: int = 5) -> dict:
    out = {}
    for member, rows in articles_by_member.items():
        groups = Counter(row["coverage_group"] for row in rows)
        eligible = sum(row["structurally_eligible"] == "True" for row in rows)
        quota = math.ceil((ASSIGNED_PER_MEMBER - manual_count) * 0.10)
        out[member] = {"assigned_positions": len(rows), "papers_rows": sum(r["has_paper"] == "True" for r in rows),
                       "coverage_groups": dict(sorted(groups.items())), "structurally_eligible": eligible,
                       "automatic_quota_with_5_manual": quota,
                       "eligible_minus_quota": eligible - quota,
                       "denominator_note": "Mẫu số quota là 5.000 vị trí được giao, không phải số bài đủ dữ liệu."}
    return out


def build(sources_path: Path, snapshot: Path, audit_dir: Path, verification_path: Path,
          output: Path, version_coverage: dict[str, Path], repo: Path) -> dict:
    verification = _read_json(verification_path)
    if not verification.get("passed"):
        raise SystemExit("Verification chưa đạt; dừng, không khóa snapshot.")
    existing = {p.name for p in output.iterdir()} if output.exists() else set()
    if existing - {verification_path.name}:
        raise SystemExit(f"{output} đã có tệp khác ngoài {verification_path.name}; chọn thư mục mới.")
    output.mkdir(parents=True, exist_ok=True)
    sources = _read_json(sources_path)
    quality = _read_json(audit_dir / "group_input_quality.json")
    manifest = _read_json(audit_dir / "group_input_manifest.json")
    with (audit_dir / "group_input_articles.csv").open(encoding="utf-8", newline="") as stream:
        articles = list(csv.DictReader(stream))
    members = [m["member_id"] for m in sources["members"]]
    if len(articles) != ASSIGNED_PER_MEMBER * len(members):
        raise SystemExit(f"group_input_articles.csv có {len(articles)} dòng, cần {ASSIGNED_PER_MEMBER * len(members)}.")

    by_member = {m: _member_articles(articles, m) for m in members}
    (output / "articles_by_member").mkdir()
    for member, rows in by_member.items():
        if len(rows) != ASSIGNED_PER_MEMBER:
            raise SystemExit(f"{member} có {len(rows)} vị trí, cần {ASSIGNED_PER_MEMBER}.")
        with (output / "articles_by_member" / f"{member}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=ARTICLE_COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
    _write_json(output / "eligibility_summary.json", eligibility(by_member))
    issues = known_issues(quality, articles)
    _write_json(output / "known_issues.json", {"snapshot_id": SNAPSHOT_ID, "issues": issues})
    shutil.copyfile(audit_dir / "group_input_quality.json", output / "input_quality.json")

    status = {}
    for member in members:
        if member in version_coverage:
            status[member] = _version_status(version_coverage[member])
        else:
            status[member] = {"version_status": "unknown",
                              "note": "Chưa có coverage_by_version; yêu cầu bổ sung qua hợp đồng M3-V2-02."}
    _write_json(output / "m2_version_status.json", status)

    member_entries = []
    report_by_member = {r["member_id"]: r for r in quality["member_reports"]}
    for source in sources["members"]:
        mid = source["member_id"]
        entry = {k: source.get(k) for k in ("member_id", "name", "first_arxiv_id", "last_arxiv_id", "source_kind",
                                            "repo", "revision", "source_fingerprint", "source_folder",
                                            "m2_status", "m2_parser_commit") if source.get(k) is not None}
        entry["table_rows"] = report_by_member[mid]["table_rows"]
        entry["snapshot_dir"] = f"members/{mid}"
        entry["shards"] = sum(1 for shard in manifest["shards"] if shard["member_id"] == mid)
        member_entries.append(entry)
    evidence = {name: sha256_file(audit_dir / name) for name in AUDIT_FILES}
    evidence["sources.json"] = sha256_file(sources_path)
    evidence[verification_path.name] = sha256_file(verification_path)
    input_manifest = {
        "snapshot_id": SNAPSHOT_ID, "provisional": True,
        "purpose": "Snapshot phát triển M3 cho cả nhóm; không phải dữ liệu cuối, không công bố HF.",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "snapshot_path": str(snapshot), "audit_dir": str(audit_dir),
        "assigned_positions": ASSIGNED_PER_MEMBER * len(members), "members": member_entries,
        "shards": len(manifest["shards"]), "verification": verification,
        "code": {"repo_commit": _git_head(repo), "builder_sha256": sha256_file(Path(__file__)),
                 "audit_code": manifest.get("code")},
        "evidence_sha256": evidence,
        "final_data_gate": "2026-12-02T08:00:00+07:00 (M3-V2-12)",
    }
    _write_json(output / "input_manifest.json", input_manifest)

    lines = [f"# Chất lượng đầu vào — {SNAPSHOT_ID}", "",
             "| MSSV | papers | references | elements | hierarchy | bibtex | shard | đủ điều kiện ghép |",
             "|---|---:|---:|---:|---:|---:|---:|---:|"]
    elig = eligibility(by_member)
    for entry in member_entries:
        rows = entry["table_rows"]
        lines.append(f"| {entry['member_id']} | " + " | ".join(f"{rows[t]:,}".replace(",", ".") for t in
                     ("papers", "references", "elements", "hierarchy", "bibtex"))
                     + f" | {entry['shards']} | {elig[entry['member_id']]['structurally_eligible']:,} |".replace(",", "."))
    lines += ["", f"Kiểm cấu trúc: {verification['checks_passed']} trên {verification['shards_expected']} shard; "
              "đây không phải xác nhận nội dung khoa học.", "",
              f"Lỗi đã biết: {len(issues)} mục trong `known_issues.json`."]
    (output / "input_quality_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    readme = [f"# Snapshot dev M3 — {SNAPSHOT_ID}", "",
              "**Provisional.** Snapshot phát triển M3 của cả nhóm (M1 cũ + M2 tạm). Không phải dữ liệu cuối, "
              "không công bố Hugging Face. Dữ liệu cuối vào M3 qua cổng 02/12/2026 08:00 (thẻ M3-V2-12).", "",
              "## Nội dung", "",
              "- `input_manifest.json`: nguồn, revision, commit, dải ID, SHA bằng chứng.",
              "- `verification_2026-11-30.json`: kiểm lại 225 shard theo manifest 29/11.",
              "- `input_quality.json`, `input_quality_summary.md`: số dòng và chất lượng trường.",
              "- `known_issues.json`: lỗi đã biết, ảnh hưởng M3, thẻ xử lý.",
              "- `articles_by_member/<MSSV>.csv`: đủ 5.000 vị trí mỗi người, kèm lý do thiếu dữ liệu.",
              "- `eligibility_summary.json`: số bài đủ điều kiện ghép và quota tự động (mẫu số 5.000).",
              "- `m2_version_status.json`: trạng thái parse M2 theo phiên bản, khi có.", "",
              "## Kiểm lại", "", "```bash",
              f"python scripts/verify_m3_snapshot.py {snapshot} {audit_dir / 'group_input_manifest.json'}",
              f"cd {output} && sha256sum -c checksums.sha256", "```", "",
              "Đường dẫn trên là của máy tạo snapshot; trên máy khác thay bằng nơi giải nén."]
    (output / "README.md").write_text("\n".join(readme) + "\n", encoding="utf-8")

    files = sorted(p for p in output.rglob("*") if p.is_file() and p.name != "checksums.sha256")
    (output / "checksums.sha256").write_text(
        "".join(f"{sha256_file(p)}  {p.relative_to(output).as_posix()}\n" for p in files), encoding="utf-8")
    return input_manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--audit-dir", type=Path, required=True)
    parser.add_argument("--verification", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--version-coverage", action="append", default=[], metavar="MSSV=CSV",
                        help="coverage_by_version.csv của một thành viên (lặp lại).")
    args = parser.parse_args(argv)
    coverage = {}
    for item in args.version_coverage:
        member, _, path = item.partition("=")
        if not path:
            parser.error(f"--version-coverage cần dạng MSSV=CSV: {item!r}")
        coverage[member] = Path(path)
    result = build(args.sources.resolve(), args.snapshot.resolve(), args.audit_dir.resolve(),
                   args.verification.resolve(), args.output.resolve(), coverage,
                   Path(__file__).resolve().parents[1])
    print(json.dumps({"snapshot_id": result["snapshot_id"], "members": len(result["members"]),
                      "shards": result["shards"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
