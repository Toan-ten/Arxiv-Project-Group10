"""Thống kê ngoại tuyến từ official và validation M1, không sửa dữ liệu nguồn."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.id_ranges import iter_assigned_ids
from scripts.m1_final_runtimes import FinalRuntimes, load_final_runtimes
from src.m1.tables.projection import TABLES_CONTRACT, validate_tables

TABLES = ("papers", "references")


def _json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("JSON phải là object")
    return value


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fingerprint(value: object) -> str | None:
    value = value.get("sha256") if isinstance(value, dict) else value
    return value if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) else None


def _latest(paths: list[Path], field: str) -> Path:
    def key(path: Path) -> tuple[float, str]:
        try:
            stamp = datetime.fromisoformat(_json(path)[field].replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            return stamp.timestamp(), str(path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return path.stat().st_mtime, str(path)
    return max(paths, key=key)


def _integer(value: object) -> bool:
    return type(value) is int and value >= 0


def _inside(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("Đường dẫn shard vượt khỏi official")
    return path


def _read_tables(official: Path, manifest: dict) -> tuple[dict, str]:
    import pyarrow.parquet as pq

    tables = {}
    checksummed = True
    for name in TABLES:
        if "shards" in manifest:
            entries = manifest["shards"].get(name)
            if not isinstance(entries, list) or not entries:
                raise ValueError(f"Thiếu shard {name}")
        else:
            entries = [{"path": f"{name}.parquet"}]
            checksummed = False
        rows, seen = [], set()
        for entry in entries:
            path = _inside(official, entry["path"])
            if path in seen:
                raise ValueError(f"Shard trùng trong {name}")
            seen.add(path)
            if "shards" in manifest:
                if (not _integer(entry.get("bytes")) or not _integer(entry.get("rows"))
                        or path.stat().st_size != entry["bytes"]
                        or _sha(path) != entry.get("sha256")):
                    raise ValueError(f"Checksum/byte shard {name} không khớp")
            data = pq.read_table(path).to_pylist()
            if "rows" in entry and len(data) != entry["rows"]:
                raise ValueError(f"Số dòng shard {name} không khớp")
            rows.extend(data)
        if name in manifest.get("rows", {}) and len(rows) != manifest["rows"][name]:
            raise ValueError(f"Tổng số dòng {name} không khớp manifest")
        tables[name] = rows
    return tables, "VERIFIED" if checksummed else "UNAVAILABLE"


def _load_member(root: Path, mssv: str, assigned: set[str],
                 working: Path | None = None, runtime: str | None = None) -> dict:
    if runtime is None:
        runtime = load_final_runtimes().member_runtime(mssv)
    candidates = (list(working.glob("07_tables/*/working/normalization_report.json"))
                  if working else list((root / mssv / "official").glob("**/official/manifest.json")))
    direct = root / mssv / "official" / "manifest.json"
    if not working and direct.is_file():
        candidates.append(direct)
    if not candidates:
        return {"status": "MISSING", "issues": ["Thiếu official/manifest.json"]}
    path = _latest(candidates, "created_at")
    provenance = {"data_dir": str(path.parent), "manifest_sha256": _sha(path),
                  "runtime": runtime, "is_official": working is None,
                  "provisional": working is not None}
    provenance["working_dir" if working else "official_dir"] = str(path.parent)
    try:
        manifest = _json(path)
        provenance.update(code_commit=manifest.get("code_commit"),
                          evidence_fingerprint=manifest.get("evidence_fingerprint"))
        if ((manifest.get("is_working_data") is not True if working
             else manifest.get("status") != "official") or manifest.get("mssv") != mssv
                or manifest.get("code_commit") != runtime
                or manifest.get("tables_contract") != TABLES_CONTRACT):
            raise ValueError("Official sai trạng thái, MSSV, runtime hoặc tables_contract")
        fingerprint = _fingerprint(manifest.get("evidence_fingerprint"))
        if not fingerprint:
            raise ValueError("Official thiếu evidence_fingerprint hợp lệ")
        reports = []
        for report_path in ((working or root / mssv) / "06_validation").glob("*/validation_report.json"):
            try:
                if _fingerprint(_json(report_path).get("evidence_fingerprint")) == fingerprint:
                    reports.append(report_path)
            except (OSError, ValueError):
                continue
        if not reports:
            raise ValueError("Thiếu validation có evidence_fingerprint khớp official")
        report_path = _latest(reports, "updated_at")
        report = _json(report_path)
        provenance.update(validation_report=str(report_path), validation_sha256=_sha(report_path))
        if (report.get("mssv") != mssv or report.get("code_commit") != runtime
                or report.get("status") != "completed"
                or report.get("rules_version") != "m1-validation-v2"
                or report.get("scope") != "member_full_assignment"
                or report.get("expected_id_count") != len(assigned)
                or set(report.get("papers", {})) != assigned
                or (report.get("issues") and not working)):
            raise ValueError("Validation sai runtime, phạm vi, trạng thái hoặc còn issues")
        if manifest.get("selection_fingerprint") != report.get("selection_fingerprint"):
            raise ValueError("Selection fingerprint không khớp")
        if working:
            shards = {}
            for name in TABLES:
                filename = f"{name}.parquet"
                entry = manifest["files"][filename]
                shards[name] = [{"path": filename, **entry,
                                 "rows": manifest[f"{name}_count"]}]
            table_manifest = {"shards": shards}
        else:
            table_manifest = manifest
        tables, checksum_status = _read_tables(path.parent, table_manifest)
        check = validate_tables(tables["papers"], tables["references"], expected_ids=assigned)
        if not check["is_valid"]:
            raise ValueError("Bảng vi phạm hợp đồng khóa, schema hoặc nội dung")
        integrity = {}
        for cohort in report.get("cohorts", {}).values():
            for aid, paper in cohort.get("integrity", {}).get("papers", {}).items():
                if aid in integrity:
                    raise ValueError("Paper trùng giữa các cohort validation")
                integrity[aid] = paper
        if set(integrity) != assigned:
            raise ValueError("Integrity thiếu ID hoặc có ID ngoài phân công")
        for aid, paper in integrity.items():
            if (paper.get("arxiv_id") != aid or paper.get("mssv") != mssv
                    or paper.get("has_integrity_failure") is not False):
                raise ValueError("Integrity sai định danh hoặc có lỗi toàn vẹn")
            if report["papers"][aid].get("version_count") != len(paper.get("versions", {})):
                raise ValueError("Số phiên bản không khớp integrity")
        expected_papers = {aid for aid, row in integrity.items() if row.get("discovery_status") == "found"}
        if {p["arxiv_id"] for p in tables["papers"]} != expected_papers:
            raise ValueError("Bảng papers không khớp các ID tồn tại trong integrity")
        coverage = {}
        coverage_path = path.parent / "coverage.csv"
        if coverage_path.is_file():
            with coverage_path.open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            coverage = {row["arxiv_id"]: row for row in rows}
            if len(coverage) != len(rows) or set(coverage) != assigned:
                raise ValueError("Coverage sai phạm vi hoặc trùng ID")
            provenance["coverage_sha256"] = _sha(coverage_path)
        if working:
            # Không có archive manifest trong gói tạm: không dùng các byte
            # được chép lại trong validation làm phép đo kích thước đã chốt.
            for paper in integrity.values():
                for version in paper.get("versions", {}).values():
                    for field in ("archive_bytes", "kept_bytes", "extracted_bytes", "removed_files"):
                        version[field] = None
        s2_counts, s2_provenance = _s2_item_counts(working or root / mssv, mssv, assigned)
        provenance.update(s2_provenance)
        return {"status": "PROVISIONAL" if working else "VALID", "s2_item_counts": s2_counts,
                "issues": report.get("issues", []) if working else [], "provenance": provenance,
                "checksum_status": checksum_status, "report": report,
                "tables": tables, "integrity": integrity, "coverage": coverage}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return {"status": "INVALID", "issues": [str(exc)], "provenance": provenance}


def _metric(numerator: int | None, denominator: int, unit: str, base: str) -> dict:
    value = None if numerator is None or denominator == 0 else numerator / denominator
    if unit == "percent" and value is not None:
        value *= 100
    return {"value": value, "numerator": numerator, "denominator": denominator,
            "unit": unit, "base": base}


def _s2_item_counts(member_root: Path, mssv: str, assigned: set[str]) -> tuple[dict[str, int], dict]:
    """Số item S2 thực (``retrieved_count``) từ checkpoint pha S2 của chính thành viên.

    Validation ``m1-validation-v2`` không chép số item; checkpoint S2 ghi nó trong
    ``reference_quality.papers``. Chỉ nhận bài có ``collection_complete`` true. Mỗi cohort
    đúng một checkpoint ``complete`` của đúng MSSV, ID thuộc dải được giao, không trùng.
    """
    paths = sorted(member_root.glob("**/05_checkpoints/*/s2/cohort_*/checkpoint.json"))
    counts: dict[str, int] = {}
    digest = hashlib.sha256()
    cohorts: set[int] = set()
    for path in paths:
        checkpoint = _json(path)
        cohort = checkpoint.get("cohort")
        if (checkpoint.get("stage") != "s2" or checkpoint.get("mssv") != mssv
                or checkpoint.get("status") != "complete" or not _integer(cohort) or cohort in cohorts):
            raise ValueError(f"Checkpoint S2 sai giai đoạn, MSSV, trạng thái hoặc trùng cohort: {path}")
        cohorts.add(cohort)
        digest.update(f"{path.relative_to(member_root).as_posix()}\0{_sha(path)}\n".encode())
        papers = (checkpoint.get("reference_quality") or {}).get("papers") or {}
        for aid, quality in papers.items():
            if aid not in assigned or aid in counts:
                raise ValueError(f"Checkpoint S2 có ID ngoài dải hoặc trùng: {aid}")
            if quality.get("collection_complete") is True and _integer(quality.get("retrieved_count")):
                counts[aid] = quality["retrieved_count"]
    return counts, {"s2_checkpoints": len(paths), "s2_checkpoints_sha256": digest.hexdigest()}


def _raw_count(report: dict, aid: str, row: dict, s2_counts: dict[str, int] | None = None) -> int | None:
    if s2_counts and aid in s2_counts:
        return s2_counts[aid]
    for key in ("reference_item_count", "references_item_count"):
        if _integer(row.get(key)):
            return row[key]
    references = row.get("references")
    if isinstance(references, dict) and isinstance(references.get("items"), list):
        return len(references["items"])
    item_counts = report.get("reference_item_counts")
    value = item_counts.get(aid) if isinstance(item_counts, dict) else None
    return value if _integer(value) else None


def _collect(data: dict) -> tuple[Counter, dict[str, Counter]]:
    report, tables, integrity = data["report"], data["tables"], data["integrity"]
    counts = Counter(assigned=len(report["papers"]), papers=len(tables["papers"]),
                     reference_rows=len(tables["references"]))
    distributions = defaultdict(Counter)
    ref_counts = Counter(row["arxiv_id"] for row in tables["references"])
    for aid, row in report["papers"].items():
        source = integrity[aid]
        existing = source.get("discovery_status") == "found"
        counts["existing"] += existing
        counts["crawl_success"] += (row.get("source_status") == "found_source_complete"
                                    and row.get("metadata_status") == "complete")
        counts["source_incomplete"] += row.get("source_status") == "source_incomplete"
        counts["references_missing"] += row.get("references_status") == "missing"
        for field in ("source_status", "metadata_status", "references_status"):
            distributions[field][row.get(field) or "unknown"] += 1
        if existing:
            counts["references_complete"] += row.get("references_status") == "complete"
            counts["references_not_found"] += row.get("references_status") == "not_found"
            if row.get("references_status") == "complete":
                raw = _raw_count(report, aid, row, data.get("s2_item_counts"))
                if raw is not None:
                    counts["raw_count_papers"] += 1
                    counts["raw_items"] += raw
                    distributions["s2_items_per_complete_paper"][str(raw)] += 1
                else:
                    distributions["s2_items_per_complete_paper"]["unknown"] += 1
            versions = source.get("versions", {})
            distributions["versions_per_paper"][str(len(versions))] += 1
            has_archive = any(_integer(v.get("archive_bytes")) and v["archive_bytes"] > 0
                              for v in versions.values())
            if has_archive:
                counts["papers_with_archive"] += 1
                for field in ("archive_bytes", "kept_bytes"):
                    # Withdrawn 404 có bằng chứng không tải được archive; không phải
                    # một archive thiếu phép đo, cũng không gán kích thước giả cho nó.
                    measured = [v for v in versions.values() if not (
                        v.get("status") == "withdrawn_version" and v.get("http_status") == 404
                        and v.get("archive_bytes") is None)]
                    values = [v.get(field) for v in measured]
                    if all(_integer(v) for v in values):
                        total = sum(values)
                        counts[field] += total
                        counts[f"{field}_papers"] += 1
                        distributions[f"paper_{field}"][str(total)] += 1
                    else:
                        distributions[f"paper_{field}"]["unknown"] += 1
            for version in versions.values():
                counts["versions"] += 1
                distributions["version_status"][version.get("status") or "unknown"] += 1
                distributions["content_type"][version.get("content_type") or "unknown"] += 1
                for field in ("archive_bytes", "kept_bytes", "extracted_bytes", "removed_files"):
                    value = version.get(field)
                    distributions[f"version_{field}"][str(value) if _integer(value) else "unknown"] += 1
    for paper in tables["papers"]:
        aid = paper["arxiv_id"]
        counts["venue_present"] += bool(paper.get("venue"))
        distributions["venue_source"][data["coverage"].get(aid, {}).get("venue_source") or
                                      ("none" if aid in data["coverage"] else "unknown")] += 1
        distributions["venue_coverage"]["present" if paper.get("venue") else "missing"] += 1
        distributions["reference_rows_per_paper"][str(ref_counts[aid])] += 1
    for reference in tables["references"]:
        dated = bool(reference.get("ref_submission_date"))
        legacy = bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9.-]*/\d{7}(?:v\d+)?",
                                   reference["ref_arxiv_id"]))
        counts["ref_dates"] += dated
        counts["legacy_ref_ids"] += legacy
        distributions["ref_submission_date_coverage"]["present" if dated else "missing"] += 1
        distributions["ref_arxiv_id_scheme"]["legacy" if legacy else "modern"] += 1
    return counts, distributions


def _metrics(c: Counter, assigned: int) -> dict:
    raw = c["raw_items"] if c["raw_count_papers"] == c["references_complete"] else None
    before = c["archive_bytes"] if c["archive_bytes_papers"] == c["papers_with_archive"] else None
    after = c["kept_bytes"] if c["kept_bytes_papers"] == c["papers_with_archive"] else None
    definitions = {
        "successful_papers": (c["crawl_success"], 1, "paper", "source found_source_complete và metadata complete"),
        "crawl_success_assigned": (
            c["crawl_success"], assigned, "percent", "mọi vị trí ID được giao"),
        "crawl_success_observed_assignment": (
            c["crawl_success"], c["assigned"], "percent", "vị trí thuộc thành viên đã xác minh"),
        "crawl_success_existing": (
            c["crawl_success"], c["existing"], "percent", "bài tồn tại đã xác minh"),
        "average_archive_bytes": (
            before, c["papers_with_archive"], "byte/paper",
            "bài có archive; tổng bytes tải mọi phiên bản, kể cả no-TeX"),
        "average_kept_bytes": (
            after, c["papers_with_archive"], "byte/paper",
            "cùng tập bài có archive; tổng bytes giữ mọi phiên bản"),
        "average_archive_bytes_available": (
            c["archive_bytes"], c["archive_bytes_papers"], "byte/paper",
            "chỉ bài có archive và đủ phép đo archive_bytes"),
        "average_kept_bytes_available": (
            c["kept_bytes"], c["kept_bytes_papers"], "byte/paper",
            "chỉ bài có archive và đủ phép đo kept_bytes"),
        "archive_bytes_coverage": (
            c["archive_bytes_papers"], c["papers_with_archive"], "percent",
            "bài có archive và đủ archive_bytes mọi phiên bản"),
        "kept_bytes_coverage": (
            c["kept_bytes_papers"], c["papers_with_archive"], "percent",
            "bài có archive và đủ kept_bytes mọi phiên bản"),
        "average_s2_items": (
            raw, c["references_complete"], "item/paper",
            "bài tồn tại có references complete; số item thực, không dùng referenceCount"),
        "s2_item_count_coverage": (
            c["raw_count_papers"], c["references_complete"], "percent",
            "bài có references complete và checkpoint S2 (hoặc report) ghi số item thực"),
        "average_reference_rows": (
            c["reference_rows"], c["papers"], "row/paper",
            "mọi bài trong papers, gồm bài có 0 dòng references"),
        "references_complete_rate": (
            c["references_complete"], c["existing"], "percent", "bài tồn tại đã xác minh"),
        "references_not_found_rate": (
            c["references_not_found"], c["existing"], "percent",
            "bài tồn tại đã xác minh; không coi not_found là complete"),
        "venue_coverage": (c["venue_present"], c["papers"], "percent", "mọi dòng papers"),
        "ref_submission_date_coverage": (
            c["ref_dates"], c["reference_rows"], "percent", "mọi dòng references công bố"),
        "legacy_ref_arxiv_id_rate": (
            c["legacy_ref_ids"], c["reference_rows"], "percent",
            "mọi dòng references công bố; đếm cạnh, không phải ID duy nhất"),
    }
    return {name: _metric(*args) for name, args in definitions.items()}


def _distribution_rows(mssv: str, distributions: dict[str, Counter]) -> list[dict]:
    rows = []
    for metric, buckets in sorted(distributions.items()):
        unit = ("version" if metric.startswith("version_") or metric == "content_type"
                else "row" if metric in {"ref_submission_date_coverage", "ref_arxiv_id_scheme"}
                else "paper")
        if unit == "version":
            base = "mọi phiên bản của bài tồn tại trong validation"
        elif unit == "row":
            base = "mọi dòng bảng references công bố"
        elif metric.startswith("paper_"):
            base = "bài có ít nhất một archive; unknown khi thiếu phép đo"
        elif metric == "s2_items_per_complete_paper":
            base = "bài tồn tại có references complete; unknown khi report thiếu số item"
        elif metric in {"source_status", "metadata_status", "references_status"}:
            base = "mọi vị trí ID trong validation"
        elif metric == "versions_per_paper":
            base = "bài tồn tại trong validation"
        else:
            base = "mọi dòng bảng papers công bố"
        for value, count in sorted(buckets.items()):
            rows.append({"mssv": mssv, "metric": metric, "bucket": value, "value": value,
                         "count": count, "numerator": count, "denominator": sum(buckets.values()),
                         "unit": unit, "base": base})
    return rows


def _drop_ids(data: dict, drop: set[str]) -> None:
    """Loại các ID đã khai báo khỏi mọi nguồn của một thành viên trước khi đếm."""
    data["tables"] = {name: [row for row in rows if row.get("arxiv_id") not in drop]
                      for name, rows in data["tables"].items()}
    data["integrity"] = {aid: row for aid, row in data["integrity"].items() if aid not in drop}
    data["coverage"] = {aid: row for aid, row in data["coverage"].items() if aid not in drop}
    report = dict(data["report"])
    report["papers"] = {aid: row for aid, row in report.get("papers", {}).items() if aid not in drop}
    data["report"] = report
    if data.get("s2_item_counts") is not None:
        data["s2_item_counts"] = {aid: n for aid, n in data["s2_item_counts"].items() if aid not in drop}


def build_statistics(root: Path, working_members: dict[str, tuple[Path, str]] | None = None,
                     runtimes: FinalRuntimes | None = None,
                     excluded: dict[str, dict[str, str]] | None = None) -> tuple[dict, list[dict]]:
    """Đối chiếu từng thành viên rồi tính lại chỉ số nhóm từ số đếm hợp lệ.

    Official của mỗi thành viên phải đúng runtime khai báo trong
    ``config/m1_final_runtimes.json``; working dùng runtime truyền tường minh.
    ``excluded`` loại các ID có lý do khai báo khỏi mẫu số của thành viên.
    """
    runtimes = runtimes or load_final_runtimes()
    assigned = defaultdict(set)
    for mssv, aid in iter_assigned_ids():
        assigned[mssv].add(aid)
    members, group_counts, group_dist, long_rows = {}, Counter(), defaultdict(Counter), []
    missing, invalid, provisional = [], [], []
    provisional_counts, provisional_dist = Counter(), defaultdict(Counter)
    working_members = working_members or {}
    excluded = excluded or {}
    if set(working_members) - set(assigned):
        raise ValueError("Thành viên working ngoài phân công")
    for mssv, ids in sorted(assigned.items()):
        working, runtime = working_members.get(mssv, (None, runtimes.member_runtime(mssv)))
        data = _load_member(root, mssv, ids, working, runtime)
        info = {k: v for k, v in data.items()
                if k not in {"report", "tables", "integrity", "coverage", "s2_item_counts"}}
        info["assigned_positions"] = len(ids)
        drop = excluded.get(mssv, {})
        if set(drop) - ids:
            raise ValueError("ID loại trừ nằm ngoài phân công của thành viên")
        info.update(counts=None, metrics=None)
        info.update(is_official=data["status"] == "VALID", provisional=data["status"] == "PROVISIONAL")
        if data["status"] in {"VALID", "PROVISIONAL"}:
            if drop:
                _drop_ids(data, set(drop))
                info.update(excluded_ids=dict(sorted(drop.items())),
                            evaluated_positions=len(ids) - len(drop))
            counts, distributions = _collect(data)
            info.update(counts=dict(counts), metrics=_metrics(counts, len(ids) - len(drop)))
            if data["status"] == "PROVISIONAL":
                provisional.append(mssv)
                info["unavailable_metrics"] = {}
                for name, metric in info["metrics"].items():
                    if any(key in name for key in ("archive_bytes", "kept_bytes")):
                        reason = "Thiếu archive manifest; không xác minh được kích thước trước/sau lọc ảnh"
                        metric.update(value=None, numerator=None, denominator=None, reason=reason)
                        info["unavailable_metrics"][name] = reason
            else:
                group_counts.update(counts)
            provisional_counts.update(counts)
            for metric, buckets in distributions.items():
                if data["status"] == "VALID":
                    group_dist[metric].update(buckets)
                provisional_dist[metric].update(buckets)
            long_rows.extend(_distribution_rows(mssv, distributions))
        elif data["status"] == "MISSING":
            missing.append(mssv)
        else:
            invalid.append(mssv)
        members[mssv] = info
    long_rows.extend(_distribution_rows("GROUP", group_dist))
    complete = not missing and not invalid and not provisional and len(members) == 4
    total = sum(map(len, assigned.values()))
    metrics = _metrics(group_counts, total)
    metrics["crawl_success_assigned"]["interpretation"] = (
        "full_assignment" if complete else "observed_lower_bound; missing/invalid members unknown")
    summary = {
        "schema_version": 1, "status": "COMPLETE" if complete else "INCOMPLETE",
        "is_placeholder": bool(missing or invalid), "provisional": bool(provisional),
        "provisional_members": provisional, "missing_members": missing, "invalid_members": invalid,
        "unavailable_members": sorted(missing + invalid),
        "provenance": {"generated_at": datetime.now(timezone.utc).isoformat(),
                       "root": str(root.resolve()), "runtimes": runtimes.provenance(),
                       "statistics_script_sha256": _sha(Path(__file__)),
                       "python_version": sys.version.split()[0],
                       "assignment_source": "config/group10_id_ranges.json",
                       "metric_definition": "m1-group-statistics-v1"},
        "members": members,
        "group": {"assigned_positions": total, "valid_members": sum(
            m["status"] == "VALID" for m in members.values()),
            "counts": dict(group_counts), "metrics": metrics},
        "notes": [
            "Nhóm chỉ tổng hợp thành viên hợp lệ; phần thiếu chưa được đo, không nội suy.",
            "Archive bytes là bytes tải về; kept bytes là bytes corpus sau lọc, không cùng mức nén.",
            "PDF-only/no-TeX có archive vào mẫu số kích thước; chỉ dùng kept_bytes=0 khi report ghi 0.",
            "Withdrawn HTTP 404 không có archive bị loại khỏi tổng bytes, không bị coi là phép đo thiếu.",
            "Thiếu phép đo ở archive thực: trung bình toàn tập là null; *_available dùng tập đủ phép đo riêng.",
            "Thiếu số item S2 thực trong report thì average_s2_items=null; không dùng số cạnh arXiv thay thế.",
            "Phân phối kích thước là giá trị byte chính xác, cộng mọi phiên bản cho mỗi bài.",
        ],
    }
    summary["group"]["label"] = f"{summary['group']['valid_members']} thành viên chốt"
    if working_members:
        summary["group"]["assigned_positions"] = group_counts["assigned"]
        summary["group"]["metrics"] = _metrics(group_counts, group_counts["assigned"])
        all_present = not missing and not invalid
        temporary_metrics = _metrics(provisional_counts, total)
        if provisional or not all_present:
            for name, metric in temporary_metrics.items():
                if not all_present or any(key in name for key in ("archive_bytes", "kept_bytes")):
                    metric.update(value=None, numerator=None, denominator=None,
                                  reason="Chưa đủ bằng chứng của cả 4 thành viên; xem tổng thành viên chốt")
        summary["group_provisional"] = {
            "label": "4 thành viên (tạm)", "status": "PROVISIONAL" if all_present else "INCOMPLETE",
            "assigned_positions": total, "provisional": True,
            "counts": dict(provisional_counts) if all_present else None,
            "metrics": temporary_metrics, "members_with_data": 4 - len(missing) - len(invalid)}
        if provisional and all_present:
            for name in list(summary["group_provisional"]["counts"]):
                if any(key in name for key in ("archive", "kept_bytes")):
                    summary["group_provisional"]["counts"][name] = None
            summary["group_provisional"]["counts"]["size_unmeasured_members"] = len(provisional)
        temporary_distributions = {
            name: buckets for name, buckets in provisional_dist.items()
            if not provisional or not any(key in name for key in (
                "archive_bytes", "kept_bytes", "extracted_bytes", "removed_files"))}
        long_rows.extend(_distribution_rows("GROUP_PROVISIONAL", temporary_distributions))
        summary["notes"].append(
            "group chỉ gồm thành viên official runtime chốt; group_provisional cộng đủ 4 khi có dữ liệu. "
            "Thành viên working dùng runtime truyền tường minh, giữ issues; kích thước thiếu archive manifest là null. "
            "INCOMPLETE chỉ việc chưa chốt official; is_placeholder chỉ việc thiếu dữ liệu thành viên.")
    return summary, long_rows


def write_outputs(summary: dict, distributions: list[dict], out_dir: Path) -> None:
    """Ghi JSON và hai CSV chỉ vào thư mục đầu ra đã chọn."""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "m1_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    with (out_dir / "m1_distributions.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, lineterminator="\n", fieldnames=["mssv", "metric", "bucket", "value", "count",
                                                   "numerator", "denominator", "unit", "base"])
        writer.writeheader()
        writer.writerows(distributions)
    metric_names = list(summary["group"]["metrics"])
    fields = ["mssv", "status", "assigned_positions", "is_official", "provisional", "runtime", "issues"] + [
        f"{name}_{part}" for name in metric_names
        for part in ("value", "numerator", "denominator", "unit", "base")]
    rows = []
    entries = list(summary["members"].items()) + [("GROUP", {
        **summary["group"], "status": summary["status"]})]
    if "group_provisional" in summary:
        entries.append(("GROUP_PROVISIONAL", summary["group_provisional"]))
    for mssv, member in entries:
        row = {"mssv": mssv, "status": member["status"],
               "assigned_positions": member["assigned_positions"],
               "is_official": member.get("is_official", False),
               "provisional": member.get("provisional", False),
               "runtime": member.get("provenance", {}).get("runtime", ""),
               "issues": json.dumps(member.get("issues", []), ensure_ascii=False)}
        for name, metric in (member.get("metrics") or {}).items():
            for part in ("value", "numerator", "denominator", "unit", "base"):
                row[f"{name}_{part}"] = metric[part]
        rows.append(row)
    with (out_dir / "m1_member_table.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    """Chạy thống kê; trả 1 nếu nhóm còn thiếu thành viên/bằng chứng hợp lệ."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--working-member", nargs=3, action="append", default=[],
                        metavar=("MSSV", "DIRECTORY", "RUNTIME"),
                        help="Đọc working + validation tạm, runtime SHA đầy đủ, giữ provenance và issues")
    parser.add_argument("--exclude-id", nargs=3, action="append", default=[],
                        metavar=("MSSV", "ARXIV_ID", "REASON"),
                        help="Loại một ID khỏi thống kê (ghi rõ lý do trong kết quả)")
    args = parser.parse_args(argv)
    if not args.root.is_dir():
        parser.error("--root phải là thư mục dữ liệu đã có")
    # Không để đầu ra ghi đè một tệp bằng chứng trong thư mục thành viên.
    for mssv in {member for member, _ in iter_assigned_ids()}:
        if args.out_dir.resolve().is_relative_to((args.root / mssv).resolve()):
            parser.error("--out-dir phải nằm ngoài các thư mục thành viên")
    working_members = {}
    for mssv, directory, runtime in args.working_member:
        if mssv in working_members or not re.fullmatch(r"[0-9a-f]{40}", runtime):
            parser.error("Working member trùng hoặc runtime không phải SHA đầy đủ")
        working = Path(directory).resolve()
        if not working.is_dir() or args.out_dir.resolve().is_relative_to(working):
            parser.error("Working directory không tồn tại hoặc đầu ra nằm trong dữ liệu nguồn")
        working_members[mssv] = (working, runtime)
    excluded: dict[str, dict[str, str]] = {}
    for mssv, aid, reason in args.exclude_id:
        if not reason.strip() or aid in excluded.get(mssv, {}):
            parser.error("--exclude-id cần lý do và không trùng")
        excluded.setdefault(mssv, {})[aid] = reason
    summary, distributions = build_statistics(args.root, working_members, excluded=excluded)
    write_outputs(summary, distributions, args.out_dir)
    print(json.dumps({"status": summary["status"], "missing_members": summary["missing_members"],
                      "invalid_members": summary["invalid_members"], "out_dir": str(args.out_dir)}))
    return 0 if summary["status"] == "COMPLETE" else 1


if __name__ == "__main__":
    sys.exit(main())
