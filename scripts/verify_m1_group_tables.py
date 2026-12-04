#!/usr/bin/env python3
"""Kiểm bốn bộ bảng M1 chính thức trước khi tách dữ liệu theo thành viên lên HF.

Mỗi thư mục là đầu ra ``official/`` của ``run_m1_official_export_member``
(``manifest.json`` + ``data/{papers,references}/part-*.parquet``). Công cụ chỉ
đọc; nó ghi một báo cáo nhóm khi được yêu cầu.

Kiểm:
1. Đủ bốn MSSV được giao, mỗi manifest ``status == official``.
2. Cùng ``tables_contract``; ``code_commit`` của mỗi thành viên đúng runtime chốt khai báo
   cho chính MSSV đó trong ``config/m1_final_runtimes.json`` (các thành viên có thể khác nhau).
3. Từng shard khớp số dòng, byte, SHA-256; schema giống hệt nhau giữa mọi shard
   và mọi thành viên; khóa ``NOT NULL``.
4. ``arxiv_id`` thuộc đúng dải của thành viên, không trùng trong/giữa thành viên;
   cạnh ``references`` không trùng, bài trích dẫn có trong ``papers``.

Ví dụ::

    python scripts/verify_m1_group_tables.py \\
        --member 24120010=/drive/24120010/official ... --output group_m1_tables.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.id_ranges import iter_assigned_ids  # noqa: E402
from scripts.m1_final_runtimes import FinalRuntimes, load_final_runtimes  # noqa: E402
from src.m1.tables.projection import TABLES_CONTRACT, file_sha256, schema_for, validate_tables

EXPECTED_MEMBERS = ("24120010", "24120035", "24120232", "24120260")
TABLES = ("papers", "references")


def _member_ids(mssv: str) -> set[str]:
    ids = {aid for member, aid in iter_assigned_ids() if member == mssv}
    if not ids:
        raise ValueError(f"Unknown member {mssv}")
    return ids


def _read_member(mssv: str, root: Path) -> tuple[dict, dict, list[str]]:
    import pyarrow.parquet as pq
    problems: list[str] = []
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("status") != "official":
        problems.append(f"{mssv}: manifest status {manifest.get('status')!r}")
    if manifest.get("mssv") != mssv:
        problems.append(f"{mssv}: manifest belongs to {manifest.get('mssv')!r}")
    rows: dict[str, list[dict]] = {}
    for table in TABLES:
        expected_schema = schema_for(table)
        rows[table] = []
        shards = manifest.get("shards", {}).get(table) or []
        if not shards:
            problems.append(f"{mssv}: no {table} shards")
        for shard in shards:
            path = root / shard["path"]
            if not path.is_file():
                problems.append(f"{mssv}: missing {shard['path']}")
                continue
            if path.stat().st_size != shard["bytes"] or file_sha256(path) != shard["sha256"]:
                problems.append(f"{mssv}: checksum/byte mismatch {shard['path']}")
                continue
            schema = pq.read_schema(path)
            if ([(f.name, f.nullable, str(f.type).replace("element", "item")) for f in schema]
                    != [(f.name, f.nullable, str(f.type)) for f in expected_schema]):
                problems.append(f"{mssv}: schema mismatch {shard['path']}")
            data = pq.read_table(path).to_pylist()
            if len(data) != shard["rows"]:
                problems.append(f"{mssv}: row count mismatch {shard['path']}")
            rows[table].extend(data)
    return manifest, rows, problems


def verify(member_roots: dict[str, Path], runtimes: FinalRuntimes | None = None) -> dict:
    """Kiểm bốn bộ official; runtime mỗi thành viên lấy từ config runtime chốt."""
    runtimes = runtimes or load_final_runtimes()
    problems: list[str] = []
    members: dict[str, dict] = {}
    missing = [m for m in EXPECTED_MEMBERS if m not in member_roots]
    if missing:
        problems.append(f"missing members: {missing}")
    seen_papers: dict[str, str] = {}
    for mssv in EXPECTED_MEMBERS:
        if mssv not in member_roots:
            continue
        try:
            manifest, rows, member_problems = _read_member(mssv, member_roots[mssv])
        except (OSError, ValueError, KeyError) as exc:
            problems.append(f"{mssv}: unreadable official output ({type(exc).__name__}: {exc})")
            continue
        problems.extend(member_problems)
        assigned = _member_ids(mssv)
        check = validate_tables(rows["papers"], rows["references"], expected_ids=assigned)
        if not check["is_valid"]:
            problems.append(f"{mssv}: table validation {check['issue_counts']}")
        for row in rows["papers"]:
            owner = seen_papers.setdefault(row["arxiv_id"], mssv)
            if owner != mssv:
                problems.append(f"{row['arxiv_id']} exported by {owner} and {mssv}")
        paper_ids = {row["arxiv_id"] for row in rows["papers"]}
        members[mssv] = {
            "code_commit": manifest.get("code_commit"),
            "tables_contract": manifest.get("tables_contract"),
            "evidence_fingerprint": manifest.get("evidence_fingerprint"),
            "papers": len(rows["papers"]), "references": len(rows["references"]),
            "assigned_ids": len(assigned), "absent_assigned_ids": len(assigned - paper_ids),
            "source_exceptions": len(manifest.get("source_exceptions") or {}),
            "papers_with_venue": sum(row["venue"] is not None for row in rows["papers"]),
        }
    for mssv, info in members.items():
        expected = runtimes.member_runtimes.get(mssv)
        if info["code_commit"] != expected:
            problems.append(f"{mssv}: code_commit {info['code_commit']} differs from final runtime {expected}")
    values = {info["tables_contract"] for info in members.values()}
    if len(values) > 1:
        problems.append(f"members disagree on tables_contract: {sorted(map(str, values))}")
    if any(info["tables_contract"] != TABLES_CONTRACT for info in members.values()):
        problems.append(f"tables_contract differs from {TABLES_CONTRACT}")
    return {"status": "PASS" if not problems and len(members) == len(EXPECTED_MEMBERS) else "FAIL",
            "checked_at": datetime.now(timezone.utc).isoformat(), "members": members,
            "totals": {"papers": sum(i["papers"] for i in members.values()),
                       "references": sum(i["references"] for i in members.values())},
            "problems": problems}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--member", action="append", required=True, metavar="MSSV=DIR",
                        help="Thư mục official/ của một thành viên (lặp lại cho bốn người).")
    parser.add_argument("--output", type=Path, help="Ghi báo cáo JSON vào đây.")
    args = parser.parse_args(argv)
    roots = {}
    for entry in args.member:
        mssv, _, path = entry.partition("=")
        if not path:
            parser.error(f"--member cần dạng MSSV=DIR: {entry!r}")
        roots[mssv.strip()] = Path(path).expanduser().resolve()
    report = verify(roots)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
