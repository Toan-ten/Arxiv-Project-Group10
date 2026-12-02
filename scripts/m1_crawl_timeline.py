#!/usr/bin/env python3
"""Xuất ngày crawl UTC từ bằng chứng, tách phiên, discovery và checkpoint.

Không dùng mtime bản copy hoặc ngày manifest để suy thời gian thực thi.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.m1_group_benchmark import Evidence, PHASES, timestamp, utc
from src.id_ranges import iter_assigned_ids

FIELDS = ("mssv", "phase", "first_start_utc", "last_end_utc", "sessions", "runtime_commits")


def bounds(values: list[object]) -> tuple[str | None, str | None]:
    """Lấy hai biên UTC đã biết; thiếu múi giờ không được suy đoán."""
    times = [t for v in values if (t := timestamp(v)) is not None]
    return (utc(min(times)), utc(max(times))) if times else (None, None)


def build_timeline(base: Path, benchmark: dict) -> tuple[list[dict], dict]:
    """Giữ riêng mốc truy vấn phiên bản và mốc ghi checkpoint, có nguồn SHA-256."""
    evidence = Evidence(base)
    rows, members = [], {}
    assigned: dict[str, set[str]] = {}
    for member, aid in iter_assigned_ids():
        assigned.setdefault(member, set()).add(aid)
    for member, ids in assigned.items():
        own = [s for s in benchmark["sessions"] if s["mssv"] == member]
        root = base / member / "evidence" / member
        # Ngày kết thúc observation chỉ là biên quan sát, không đóng phiên bị ngắt.
        phase_details = {}
        for phase in (*PHASES, *sorted({s["phase"] for s in own} - set(PHASES))):
            sessions = [s for s in own if s["phase"] == phase]
            starts, ends = [], []
            for session in sessions:
                starts.append(session["started_at_utc"])
                ends.append(session["finished_at_utc"])
                for relative in session["evidence_files"]:
                    if "/stage_observations/" in relative:
                        value = evidence.read(base / relative)
                        if value:
                            starts.append(value.get("started_at"))
                            ends.append(value.get("finished_at"))
            commits = sorted({c for s in sessions for c in (s["runtime_commit"] or "").split(";") if c})
            rows.append(dict(mssv=member, phase=phase, first_start_utc=bounds(starts)[0],
                             last_end_utc=bounds(ends)[1], sessions=len(sessions),
                             runtime_commits=";".join(commits)))
            phase_details[phase] = {
                "session_ids": [s["session_id"] for s in sessions],
                "unclosed_session_ids": [s["session_id"] for s in sessions if s["wall_seconds"] is None],
                "verified_colab_cpu_sessions": sum(s["testbed"] == "COLAB_CPU" for s in sessions),
                "runtime_unknown_session_ids": [s["session_id"] for s in sessions if not s["runtime_commit"]],
            }

        attached = {p: s for s in own for p in s["evidence_files"] if "/logs/" in p}
        events, seen, discovery_sessions, unmatched = {}, set(), {}, set()
        for path in sorted((root / "logs").glob("*/attempts/*.json")):
            value = evidence.read(path)
            if not value:
                continue
            key = value.get("batch_id"), value.get("attempt_id")
            if not all(isinstance(k, str) for k in key) or key in seen:
                continue
            seen.add(key)
            relative = str(path.relative_to(base))
            for paper in value.get("papers") or []:
                if not isinstance(paper, dict) or paper.get("arxiv_id") not in ids:
                    continue
                result = paper.get("result") or {}
                candidates = []
                for field, names in (("discovery", ("query_started_at", "queried_at", "reverified_at")),
                                     ("revision_history", ("retrieved_at",))):
                    data = result.get(field) or {}
                    for name in names:
                        if timestamp(data.get(name)) is not None:
                            candidates.append({"timestamp_utc": utc(timestamp(data[name])),
                                               "field": f"{field}.{name}", "path": relative})
                if not candidates:
                    continue
                events.setdefault(paper["arxiv_id"], []).extend(candidates)
                if relative in attached:
                    session = attached[relative]
                    discovery_sessions[session["session_id"]] = session
                else:
                    unmatched.add(relative)
        all_dates = [e["timestamp_utc"] for items in events.values() for e in items]
        commits = sorted({c for s in discovery_sessions.values()
                          for c in (s["runtime_commit"] or "").split(";") if c})
        rows.append(dict(mssv=member, phase="discovery", first_start_utc=bounds(all_dates)[0],
                         last_end_utc=bounds(all_dates)[1],
                         sessions=None if unmatched else len(discovery_sessions),
                         runtime_commits=";".join(commits)))
        checkpoints = []
        for pattern in ("*/arxiv/cohort_*.json", "*/s2/cohort_*/checkpoint.json"):
            for path in sorted((root / "reports" / "phase_checkpoints").glob(pattern)):
                value = evidence.read(path)
                if value:
                    checkpoints.append({"path": str(path.relative_to(base)), "stage": value.get("stage"),
                                        "cohort": value.get("cohort"), "status": value.get("status"),
                                        "updated_at": value.get("updated_at"), "session_id": value.get("session_id")})
        size = benchmark["members"][member]["output_size"]
        manifest = evidence.read(base / size["official_manifest"]) if size.get("official_manifest") else None
        members[member] = {
            "phases": phase_details,
            "discovery": {
                "expected_id_count": len(ids), "timestamped_id_count": len(events),
                "missing_timestamp_ids": sorted(ids - events.keys()),
                "known_attached_session_count": len(discovery_sessions),
                "unassigned_attempt_files": sorted(unmatched),
                "latest_recorded_per_id": {aid: max(items, key=lambda e: e["timestamp_utc"])
                                           for aid, items in sorted(events.items())},
            },
            "checkpoints": checkpoints,
            "official_created_at": manifest.get("created_at") if manifest else None,
            "official_code_commit": manifest.get("code_commit") if manifest else None,
        }
    return rows, {
        "schema_version": "m1-crawl-timeline-v1", "members": members,
        "definitions": {
            "phase_bounds": "Biên UTC đã ghi trong envelope/observation; last_end không chứng minh phiên cuối đã đóng hoặc pha complete.",
            "sessions": "Số session_id pipeline theo pha, gồm phiên trong index thiếu phép đo; không suy số kernel Colab vật lý.",
            "discovery": "Biên timestamp discovery query/reverification và revision_history.retrieved_at trong attempt log; cached giữ ngày truy xuất gốc. Không phải một cutoff đồng loạt hoặc chứng nhận phiên bản hiện tại.",
            "discovery_sessions": "Chỉ đếm log ghép được với phiên; còn log chưa ghép thì để null. runtime_commits chỉ thuộc các phiên đã ghép.",
            "checkpoint": "updated_at chỉ là mốc ghi checkpoint, không phải ngày discovery hay thời gian chạy.",
            "official": "created_at chứng minh mốc xuất bảng; không tạo ra một phiên export hoặc thời gian chạy.",
        },
        "evidence_files": evidence.files, "errors": evidence.errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-dir", type=Path, required=True)
    parser.add_argument("--benchmark-json", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    base, destination = args.base_dir.resolve(), args.output_dir.resolve()
    if destination == base or base in destination.parents:
        parser.error("Thư mục kết quả phải nằm ngoài bằng chứng chỉ đọc.")
    benchmark = json.loads(args.benchmark_json.read_text(encoding="utf-8"))
    if benchmark.get("base_dir") != str(base):
        parser.error("Benchmark và timeline phải đọc cùng thư mục bằng chứng.")
    rows, details = build_timeline(base, benchmark)
    destination.mkdir(parents=True, exist_ok=True)
    with (destination / "crawl_timeline.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    (destination / "crawl_timeline_evidence.json").write_text(
        json.dumps(details, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(json.dumps({"rows": len(rows), "errors": len(details["errors"])}, ensure_ascii=False))
    return 2 if details["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
