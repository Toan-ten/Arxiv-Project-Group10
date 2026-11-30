"""Kiểm quota nhãn thủ công M3 theo thành viên và cho cả nhóm.

Đọc ``labels.csv`` đã điền của từng thành viên cùng ``run_manifest.json`` của lượt chạy
đã sinh phiếu, rồi báo theo đề (``request/matching.md``): ít nhất 5 bài, mỗi bài ít nhất
20 entry có nhãn, ít nhất 100 entry mỗi thành viên; nhóm ít nhất 20 bài và 400 entry.
Mỗi tỷ lệ có tử số và mẫu số. Entry ``UNRESOLVED`` hoặc thiếu reviewer/evidence không
được tính là có nhãn.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path

MIN_PUBLICATIONS, MIN_ENTRIES_PER_PUBLICATION, MIN_ENTRIES = 5, 20, 100


def _pair(value: str) -> tuple[str, Path]:
    key, _, path = value.partition("=")
    if not path:
        raise SystemExit(f"Expected MSSV=PATH, got {value!r}")
    return key, Path(path)


def check_member(labels: Path, manifest: Path) -> dict:
    expected = json.loads(manifest.read_text(encoding="utf-8"))["manual_pool"]
    with labels.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    per_pub: dict = defaultdict(Counter)
    reviewers: dict = defaultdict(set)
    problems = []
    for row in rows:
        aid, truth = row["arxiv_id"], (row.get("groundtruth_arxiv_id") or "").strip()
        counts = per_pub[aid]
        counts["rows"] += 1
        if aid not in expected:
            problems.append(f"{aid}/{row['citation_key']}: not in the manual pool")
            continue
        if not truth:
            counts["blank"] += 1
        elif truth == "UNRESOLVED":
            counts["unresolved"] += 1
        elif not (row.get("reviewer") or "").strip() or not (row.get("evidence") or "").strip():
            counts["missing_provenance"] += 1
        else:
            counts["labelled"] += 1
            counts["no_match" if truth == "NO_MATCH" else "matched"] += 1
            reviewers[aid].add(row["reviewer"].strip())
    publications = []
    for aid in expected:
        counts = per_pub.get(aid, Counter())
        publications.append({
            "arxiv_id": aid, "entries": counts["rows"], "labelled": counts["labelled"],
            "matched": counts["matched"], "no_match": counts["no_match"],
            "unresolved": counts["unresolved"], "blank": counts["blank"],
            "missing_provenance": counts["missing_provenance"],
            "complete": counts["rows"] > 0 and counts["labelled"] == counts["rows"],
            "reviewers": sorted(reviewers.get(aid, ())),
        })
    qualifying = [p for p in publications if p["complete"] and p["labelled"] >= MIN_ENTRIES_PER_PUBLICATION]
    labelled = sum(p["labelled"] for p in publications)
    total = sum(p["entries"] for p in publications)
    return {
        "labels": str(labels),
        "publications": publications,
        "qualifying_publications": len(qualifying),
        "labelled_entries": {"numerator": labelled, "denominator": total},
        "no_match_share": {"numerator": sum(p["no_match"] for p in publications), "denominator": labelled},
        "problems": problems,
        "passed": not problems and len(qualifying) >= MIN_PUBLICATIONS and
        sum(p["labelled"] for p in qualifying) >= MIN_ENTRIES,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--member", action="append", required=True, type=_pair,
                        help="MSSV=labels.csv (lặp cho từng thành viên)")
    parser.add_argument("--manifest", action="append", required=True, type=_pair,
                        help="MSSV=run_manifest.json của lượt chạy sinh phiếu")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=Path(__file__).resolve().parents[1] / "config" / "group10_id_ranges.json",
                        help="Danh sách thành viên; quy tắc nhóm tính trên toàn bộ thành viên này")
    args = parser.parse_args()
    group = [m["mssv"] for m in json.loads(args.config.read_text(encoding="utf-8"))["members"]]
    manifests = dict(args.manifest)
    members = {m: check_member(path, manifests[m]) for m, path in args.member}
    group_pubs = sum(r["qualifying_publications"] for r in members.values())
    group_entries = sum(
        p["labelled"] for r in members.values() for p in r["publications"]
        if p["complete"] and p["labelled"] >= MIN_ENTRIES_PER_PUBLICATION
    )
    report = {
        "rule": {"publications_per_member": MIN_PUBLICATIONS, "entries_per_publication": MIN_ENTRIES_PER_PUBLICATION,
                 "entries_per_member": MIN_ENTRIES, "group_members": group,
                 "group_publications": MIN_PUBLICATIONS * len(group), "group_entries": MIN_ENTRIES * len(group)},
        "members": members,
        "group": {"qualifying_publications": group_pubs, "qualifying_entries": group_entries,
                  "missing_members": [m for m in group if m not in members],
                  "passed": set(group) <= set(members) and all(r["passed"] for r in members.values())
                  and group_pubs >= MIN_PUBLICATIONS * len(group)
                  and group_entries >= MIN_ENTRIES * len(group)},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for mssv, r in members.items():
        e = r["labelled_entries"]
        print(f"{mssv}: {r['qualifying_publications']}/5 bài đạt, {e['numerator']}/{e['denominator']} entry có nhãn,"
              f" {'PASS' if r['passed'] else 'FAIL'}")
    print(f"Nhóm: {group_pubs} bài, {group_entries} entry, {'PASS' if report['group']['passed'] else 'FAIL'}")


if __name__ == "__main__":
    main()
