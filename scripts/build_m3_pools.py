"""Khóa tập bài gán nhãn thủ công và tự động của M3 thành ``pools.json``.

Tập bài được chọn một lần trên snapshot dev rồi giữ nguyên theo ``arxiv_id`` khi
M1/M2 cuối về (thẻ M3-V2-04/06), thay vì tính lại ở mỗi lần chạy pipeline.

Quy tắc (ghi vào ``criteria`` của tệp ra):

* Bài đủ điều kiện ghép: thuộc dải của thành viên, có ít nhất một entry BibTeX
  và một reference có arXiv ID trong snapshot.
* Ứng viên thủ công: đủ điều kiện ghép; ``min_entries <= m <= max_entries`` entry;
  ``min_refs <= n <= max_refs`` reference; không thuộc cohort bị loại; mọi phiên
  bản M2 ``success`` khi có sổ độ phủ; tập reference không đổi so với M1 cuối
  khi có M1 cuối; không nằm trong danh sách đã xem điểm.
* Thủ công: giữ danh sách ``--keep-manual`` nếu từng bài đạt điều kiện, còn lại
  rút ngẫu nhiên có seed (seed = MSSV) cho đủ ``manual_count`` bài.
* Tự động: bài đủ điều kiện ngoài tập thủ công và cohort bị loại, xáo trộn bằng
  cùng seed; lấy ``ceil((assigned - manual_count) * 0.1)`` bài và một danh sách
  dự phòng theo đúng thứ tự xáo trộn.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import math
import random
from datetime import datetime, timezone
from pathlib import Path

import pyarrow.dataset as ds

SCHEMA = "m3-pools-v1"


def _parse_pairs(values):
    out = {}
    for value in values or []:
        key, _, rest = value.partition("=")
        if not rest:
            raise SystemExit(f"Expected MSSV=VALUE, got {value!r}")
        out[key] = rest
    return out


def _members(config_path):
    data = json.loads(Path(config_path).read_text(encoding="utf-8"))
    members = {}
    for index, member in enumerate(data["members"]):
        prefix = member["start_month"][2:4] + member["start_month"][5:7]
        members[member["mssv"]] = {
            "prefix": prefix, "start": int(member["start_id"]), "end": int(member["end_id"]),
            "first_cohort": index * 50 + 1,
        }
    return members


def _number(member, arxiv_id):
    head, _, tail = arxiv_id.partition(".")
    if head != member["prefix"] or not tail.isdigit():
        return None
    value = int(tail)
    return value if member["start"] <= value <= member["end"] else None


def _cohort(member, arxiv_id):
    return member["first_cohort"] + (_number(member, arxiv_id) - member["start"]) // 100


def _files(directory):
    paths = sorted(Path(directory).rglob("*.parquet"))
    if not paths:
        raise SystemExit(f"No Parquet files under {directory}")
    return paths


def _table(member_root, table):
    """Shard của một bảng: ``data/<bảng>/*.parquet`` hoặc ``<bảng>.parquet``."""
    for candidate in (member_root / "data" / table, member_root / table):
        if candidate.is_dir():
            return _files(candidate)
    single = member_root / f"{table}.parquet"
    if single.is_file():
        return [single]
    raise SystemExit(f"No {table} table under {member_root}")


def _fingerprint(paths, root):
    digest = hashlib.sha256()
    for path in paths:
        digest.update(str(path.relative_to(root)).encode())
        digest.update(hashlib.sha256(path.read_bytes()).hexdigest().encode())
    return digest.hexdigest()


def _counts(paths, column="arxiv_id"):
    return collections.Counter(ds.dataset([str(p) for p in paths]).to_table(columns=[column]).column(0).to_pylist())


def _ref_sets(paths):
    table = ds.dataset([str(p) for p in paths]).to_table(columns=["arxiv_id", "ref_arxiv_id"])
    sets = collections.defaultdict(set)
    for aid, ref in zip(table.column(0).to_pylist(), table.column(1).to_pylist()):
        sets[aid].add(ref)
    return sets


def build(args):
    members = _members(args.config)
    keep = {k: [x for x in v.split(",") if x] for k, v in _parse_pairs(args.keep_manual).items()}
    coverage = _parse_pairs(args.coverage)
    final_refs = _parse_pairs(args.final_references)
    excluded = {k: {int(x) for x in v.split(",") if x} for k, v in _parse_pairs(args.exclude_cohorts).items()}
    viewed = set(args.previously_viewed or [])
    snapshot = Path(args.snapshot)
    result = {
        "schema": SCHEMA,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "snapshot": {"label": args.snapshot_label, "root": str(snapshot)},
        "criteria": {
            "manual_count": args.manual_count,
            "entries": [args.min_entries, args.max_entries],
            "references": [args.min_refs, args.max_refs],
            "automatic_fraction": 0.1,
            "automatic_reserve": args.reserve,
            "seed": "int(MSSV)",
            "excluded_cohorts": {k: sorted(v) for k, v in excluded.items()},
            "previously_viewed": sorted(viewed),
            "m2_all_versions_success": "checked only where coverage_by_version.csv is given",
            "references_unchanged_in_final_m1": "checked only where final references are given",
        },
        "members": {},
    }
    for mssv, member in members.items():
        root = snapshot / mssv
        ref_paths, bib_paths = _table(root, "references"), _table(root, "bibtex")
        refs, bib = _counts(ref_paths), _counts(bib_paths)
        in_scope = lambda aid: _number(member, aid) is not None  # noqa: E731
        eligible = sorted(a for a in bib if a in refs and in_scope(a))
        skip = excluded.get(mssv, set())
        status = None
        if mssv in coverage:
            status = collections.defaultdict(set)
            for row in csv.DictReader(open(coverage[mssv], encoding="utf-8")):
                status[row["arxiv_id"]].add(row["status"])
        stable = None
        if mssv in final_refs:
            dev_sets, final_sets = _ref_sets(ref_paths), _ref_sets(_files(final_refs[mssv]))
            stable = {a for a in eligible if dev_sets[a] == final_sets.get(a, set())}

        def reasons(aid):
            out = []
            if not args.min_entries <= bib[aid] <= args.max_entries:
                out.append("entries")
            if not args.min_refs <= refs[aid] <= args.max_refs:
                out.append("references")
            if _cohort(member, aid) in skip:
                out.append("excluded_cohort")
            if status is not None and status.get(aid) != {"success"}:
                out.append("m2_not_all_success")
            if stable is not None and aid not in stable:
                out.append("references_changed_in_final")
            if aid in viewed:
                out.append("previously_viewed")
            return out

        candidates = [a for a in eligible if not reasons(a)]
        rng = random.Random(int(mssv))
        manual = []
        for aid in keep.get(mssv, []):
            if aid not in eligible or reasons(aid) not in ([], ["entries"]) or bib[aid] < args.min_entries:
                raise SystemExit(f"{mssv}: kept manual publication {aid} fails {reasons(aid) or ['not_eligible']}")
            manual.append(aid)
        pool = [a for a in candidates if a not in manual]
        rng.shuffle(pool)
        manual += pool[:args.manual_count - len(manual)]
        if len(manual) != args.manual_count:
            raise SystemExit(f"{mssv}: only {len(manual)} manual candidates")
        minimum_auto = math.ceil((member["end"] - member["start"] + 1 - args.manual_count) * 0.1)
        automatic_pool = [a for a in eligible if a not in manual and _cohort(member, a) not in skip]
        random.Random(int(mssv)).shuffle(automatic_pool)
        if len(automatic_pool) < minimum_auto:
            raise SystemExit(f"{mssv}: only {len(automatic_pool)} automatic candidates for {minimum_auto}")
        result["members"][mssv] = {
            "input_fingerprint": {
                "references": _fingerprint(ref_paths, root), "bibtex": _fingerprint(bib_paths, root),
            },
            "eligible_publications": len(eligible),
            "manual_candidates": len(candidates),
            "checks": {"m2_coverage": mssv in coverage, "final_m1_references": mssv in final_refs},
            "manual": [{"arxiv_id": a, "cohort": _cohort(member, a), "entries": bib[a],
                        "references": refs[a], "kept_from_previous_run": a in keep.get(mssv, [])}
                       for a in manual],
            "manual_entries": sum(bib[a] for a in manual),
            "automatic_required": minimum_auto,
            "automatic": automatic_pool[:minimum_auto],
            "automatic_reserve": automatic_pool[minimum_auto:minimum_auto + args.reserve],
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--snapshot", required=True, help="Thư mục members/ của snapshot dev")
    parser.add_argument("--snapshot-label", default="m3-dev-2026-11-30")
    parser.add_argument("--config", default="config/group10_id_ranges.json")
    parser.add_argument("--output", required=True)
    parser.add_argument("--manual-count", type=int, default=5)
    parser.add_argument("--min-entries", type=int, default=20)
    parser.add_argument("--max-entries", type=int, default=30)
    parser.add_argument("--min-refs", type=int, default=5)
    parser.add_argument("--max-refs", type=int, default=80)
    parser.add_argument("--reserve", type=int, default=50)
    parser.add_argument("--keep-manual", action="append", help="MSSV=id1,id2,...")
    parser.add_argument("--coverage", action="append", help="MSSV=coverage_by_version.csv")
    parser.add_argument("--final-references", action="append", help="MSSV=thư mục references M1 cuối")
    parser.add_argument("--exclude-cohorts", action="append", help="MSSV=51,70,97")
    parser.add_argument("--previously-viewed", nargs="*", help="arxiv_id đã bị xem điểm valid/test")
    args = parser.parse_args()
    result = build(args)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        raise SystemExit(f"{out} đã tồn tại; không ghi đè tập bài đã khóa")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for mssv, member in result["members"].items():
        print(mssv, "manual", [m["arxiv_id"] for m in member["manual"]], "entries", member["manual_entries"],
              "| automatic", len(member["automatic"]), "+ reserve", len(member["automatic_reserve"]),
              "| candidates", member["manual_candidates"], "/", member["eligible_publications"])


if __name__ == "__main__":
    main()
