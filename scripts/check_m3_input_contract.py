"""Kiểm một gói M2 của một thành viên theo hợp đồng ``m3-input-contract-v1``.

Gói (thư mục) gồm::

    data/{elements,hierarchy,bibtex}/*.parquet
    checksums.json          {đường dẫn tương đối: sha256} cho mọi tệp trong gói
    coverage_by_version.csv arxiv_id,version,status,...
    key_aliases.csv         arxiv_id,version,old_key,new_key,reason
    entry_diff.csv          (tùy chọn) arxiv_id,citation_key,change,fields_changed

Khi có ``--baseline-bibtex`` (bảng bibtex của snapshot dev), công cụ tự tính diff entry;
khi có ``--labels`` (CSV ``arxiv_id,citation_key[,label]``), nó liệt kê nhãn cần chuyển theo
alias và nhãn phải rà lại. Công cụ chỉ đọc; báo cáo ghi ra ``--output`` nếu có.

Bảng M1 (``papers``, ``references``) kiểm bằng ``scripts/verify_m1_group_tables.py`` của
nhánh M1 (runtime ``54e13ad``), không kiểm ở đây.

Ví dụ::

    python scripts/check_m3_input_contract.py --member 24120232 --package /duong/dan/goi_m2 \\
        --baseline-bibtex /duong/dan/snapshot_dev/members/24120232/data/bibtex \\
        --labels labels_manual.csv --output contract_24120232.json
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.id_ranges import iter_assigned_ids  # noqa: E402

CONTRACT = "m3-input-contract-v1"
M2_TABLES = ("elements", "hierarchy", "bibtex")
BIBTEX_FIELDS = ("entry_type", "title", "authors", "year", "doi", "journal", "url")
ALIAS_COLUMNS = ("arxiv_id", "version", "old_key", "new_key", "reason")
DIFF_COLUMNS = ("arxiv_id", "citation_key", "change", "fields_changed")
DIFF_CHANGES = {"added", "removed", "renamed", "merged", "split", "content_changed"}
VERSION_STATUSES = {"success", "parse_error", "empty_no_tex", "source_unavailable", "input_error",
                    "timeout", "checksum_error"}


def canonical_schemas() -> dict[str, pa.Schema]:
    """Schema chuẩn của 5 bảng đầu vào M3 (papers/references theo m1-tables-v3)."""
    string, dictionary = pa.string(), pa.dictionary(pa.int32(), pa.string())
    names = pa.list_(string)
    return {
        "papers": pa.schema([pa.field("arxiv_id", string, False), pa.field("title", string),
                             pa.field("authors", names), pa.field("submission_date", string),
                             pa.field("revised_dates", names), pa.field("venue", string)]),
        "references": pa.schema([pa.field("arxiv_id", string, False), pa.field("ref_arxiv_id", string, False),
                                 pa.field("ref_title", string), pa.field("ref_authors", names),
                                 pa.field("ref_submission_date", string), pa.field("ref_s2_id", string)]),
        "elements": pa.schema([pa.field("element_id", string, False), pa.field("arxiv_id", string, False),
                               pa.field("kind", dictionary, False), pa.field("content", string)]),
        "hierarchy": pa.schema([pa.field("arxiv_id", string, False), pa.field("version", pa.int64(), False),
                                pa.field("element_id", string, False), pa.field("parent_id", string, False)]),
        "bibtex": pa.schema([pa.field("arxiv_id", string, False), pa.field("citation_key", string, False),
                             pa.field("entry_type", dictionary, False), pa.field("title", string),
                             pa.field("authors", names), pa.field("year", pa.int64()), pa.field("doi", string),
                             pa.field("journal", string), pa.field("url", string)]),
    }


def schema_signature(schema: pa.Schema) -> list[tuple[str, str, bool]]:
    """So tên, kiểu, nullable; bỏ khác biệt tên phần tử list (item/element)."""
    return [(f.name, str(f.type).replace("element: ", "item: "), f.nullable) for f in schema]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        return list(reader.fieldnames or []), list(reader)


class Report:
    def __init__(self) -> None:
        self.violations: list[dict] = []
        self.notes: dict = {}

    def fail(self, code: str, detail: str, examples: list | None = None, count: int | None = None) -> None:
        self.violations.append({"code": code, "detail": detail, "count": count,
                                "examples": (examples or [])[:10]})


def _bibtex_records(paths: list[Path]) -> dict[tuple[str, str], dict]:
    records: dict[tuple[str, str], dict] = {}
    for path in paths:
        for row in pq.read_table(path).to_pylist():
            records[(row["arxiv_id"], row["citation_key"])] = {f: row.get(f) for f in BIBTEX_FIELDS}
    return records


def check_package(member: str, package: Path, baseline_bibtex: Path | None = None,
                  labels: Path | None = None) -> dict:
    report = Report()
    assigned = {aid for mid, aid in iter_assigned_ids() if mid == member}
    if not assigned:
        raise ValueError(f"MSSV không có trong cấu hình dải ID: {member}")
    schemas = canonical_schemas()

    # 1. Tệp bắt buộc và checksum.
    for required in ("checksums.json", "coverage_by_version.csv", "key_aliases.csv"):
        if not (package / required).is_file():
            report.fail("missing_file", f"Thiếu {required}")
    shards = {table: sorted((package / "data" / table).glob("*.parquet")) for table in M2_TABLES}
    for table, paths in shards.items():
        if not paths:
            report.fail("missing_table", f"Không có shard data/{table}/*.parquet")
    listed: dict[str, str] = {}
    if (package / "checksums.json").is_file():
        listed = json.loads((package / "checksums.json").read_text(encoding="utf-8"))
        bad = [name for name, digest in sorted(listed.items())
               if not (package / name).is_file() or sha256_file(package / name) != digest]
        if bad:
            report.fail("checksum_mismatch", "Tệp thiếu hoặc lệch SHA-256 so với checksums.json", bad, len(bad))
            # Shard lệch checksum không được đọc tiếp: nội dung không đáng tin và có thể hỏng.
            shards = {table: [p for p in paths if p.relative_to(package).as_posix() not in bad]
                      for table, paths in shards.items()}
        unlisted = sorted(p.relative_to(package).as_posix() for paths in shards.values() for p in paths
                          if p.relative_to(package).as_posix() not in listed)
        if unlisted:
            report.fail("checksum_unlisted", "Shard không có trong checksums.json", unlisted, len(unlisted))

    # 2. Schema và khóa.
    element_ids: dict[str, str] = {}
    duplicate_elements: list[str] = []
    for table, paths in shards.items():
        expected = schema_signature(schemas[table])
        for path in paths:
            got = schema_signature(pq.read_schema(path))
            if got != expected:
                report.fail("schema_mismatch", f"{path.relative_to(package).as_posix()} khác schema chuẩn {table}",
                            [{"got": got, "expected": expected}])
    keyed_rows = 0
    out_of_scope, empty_keys = [], []
    bib_counts: Counter = Counter()
    for table, key_columns in (("elements", ("element_id", "arxiv_id")), ("bibtex", ("arxiv_id", "citation_key")),
                               ("hierarchy", ("arxiv_id", "element_id", "parent_id"))):
        for path in shards[table]:
            data = pq.read_table(path, columns=list(key_columns)).to_pylist()
            keyed_rows += len(data)
            for row in data:
                if any(row[c] in (None, "") for c in key_columns):
                    empty_keys.append({"table": table, **row})
                if row["arxiv_id"] not in assigned:
                    out_of_scope.append({"table": table, "arxiv_id": row["arxiv_id"]})
                if table == "elements":
                    if row["element_id"] in element_ids:
                        duplicate_elements.append(row["element_id"])
                    element_ids[row["element_id"]] = row["arxiv_id"]
                elif table == "bibtex":
                    bib_counts[(row["arxiv_id"], row["citation_key"])] += 1
    if empty_keys:
        report.fail("empty_key", "Khóa null hoặc rỗng", empty_keys, len(empty_keys))
    if out_of_scope:
        report.fail("arxiv_id_out_of_scope", f"arxiv_id ngoài dải của {member}", out_of_scope, len(out_of_scope))
    duplicate_bib = [list(k) for k, n in bib_counts.items() if n > 1]
    if duplicate_bib:
        report.fail("duplicate_bibtex_key", "(arxiv_id, citation_key) xuất hiện nhiều lần", duplicate_bib,
                    len(duplicate_bib))
    if duplicate_elements:
        report.fail("element_id_reused", "element_id dùng cho nhiều dòng/bài", duplicate_elements,
                    len(duplicate_elements))
    dangling = []
    for path in shards["hierarchy"]:
        for row in pq.read_table(path, columns=["arxiv_id", "element_id", "parent_id"]).to_pylist():
            if (element_ids.get(row["element_id"]) != row["arxiv_id"]
                    or element_ids.get(row["parent_id"]) != row["arxiv_id"]):
                dangling.append(row)
    if dangling:
        report.fail("hierarchy_dangling_element", "Nút hoặc cha của cạnh hierarchy không có trong elements cùng bài",
                    dangling, len(dangling))

    # 3. Độ phủ theo phiên bản.
    if (package / "coverage_by_version.csv").is_file():
        columns, rows = _read_csv(package / "coverage_by_version.csv")
        if not {"arxiv_id", "version", "status"} <= set(columns):
            report.fail("coverage_columns", "coverage_by_version.csv thiếu cột arxiv_id/version/status", [columns])
        else:
            unknown = sorted({r["status"] for r in rows} - VERSION_STATUSES)
            if unknown:
                report.fail("coverage_status_unknown", "Trạng thái phiên bản ngoài danh mục", unknown)
            covered = {r["arxiv_id"] for r in rows}
            missing = sorted(assigned - covered)
            if missing:
                report.fail("coverage_missing_ids", "Vị trí được giao không có dòng độ phủ", missing, len(missing))
            report.notes["version_status_counts"] = dict(sorted(Counter(r["status"] for r in rows).items()))

    # 4. Alias.
    aliases: dict[tuple[str, str], set[str]] = defaultdict(set)
    if (package / "key_aliases.csv").is_file():
        columns, rows = _read_csv(package / "key_aliases.csv")
        if tuple(columns) != ALIAS_COLUMNS:
            report.fail("alias_columns", f"key_aliases.csv phải có cột {ALIAS_COLUMNS}", [columns])
        else:
            for row in rows:
                aliases[(row["arxiv_id"], row["old_key"])].add(row["new_key"])
            unknown_target = [list(k) + [v] for k, values in aliases.items() for v in values
                              if (k[0], v) not in bib_counts]
            if unknown_target:
                report.fail("alias_target_missing", "new_key không có trong bibtex của gói", unknown_target,
                            len(unknown_target))
    ambiguous = {k: sorted(v) for k, v in aliases.items() if len(v) > 1}
    report.notes["aliases"] = {"pairs": len(aliases), "ambiguous": len(ambiguous)}

    # 5. Diff so với snapshot dev và nhãn bị ảnh hưởng.
    diff: dict[tuple[str, str], dict] = {}
    if baseline_bibtex is not None:
        before = _bibtex_records(sorted(baseline_bibtex.glob("*.parquet")))
        after = _bibtex_records(shards["bibtex"])
        before = {k: v for k, v in before.items() if k[0] in assigned}
        for key in before.keys() - after.keys():
            targets = aliases.get(key, set())
            diff[key] = {"change": "renamed" if len(targets) == 1 else ("split" if targets else "removed"),
                         "new_keys": sorted(targets)}
        alias_targets = {(k[0], v) for k, values in aliases.items() for v in values}
        for key in after.keys() - before.keys():
            if key not in alias_targets:
                diff.setdefault(key, {"change": "added", "new_keys": []})
        for key in before.keys() & after.keys():
            changed = [f for f in BIBTEX_FIELDS if before[key][f] != after[key][f]]
            if changed:
                diff[key] = {"change": "content_changed", "fields_changed": changed, "new_keys": []}
        report.notes["entry_diff_counts"] = dict(sorted(Counter(d["change"] for d in diff.values()).items()))
    if (package / "entry_diff.csv").is_file():
        columns, rows = _read_csv(package / "entry_diff.csv")
        if tuple(columns[:4]) != DIFF_COLUMNS or any(r["change"] not in DIFF_CHANGES for r in rows):
            report.fail("entry_diff_format", f"entry_diff.csv phải có cột {DIFF_COLUMNS} và change hợp lệ")
    if labels is not None:
        _, label_rows = _read_csv(labels)
        migrate, review = [], []
        for row in label_rows:
            key = (row["arxiv_id"], row["citation_key"])
            change = diff.get(key)
            if key in ambiguous:
                review.append({"arxiv_id": key[0], "citation_key": key[1], "reason": "ambiguous_alias",
                               "candidates": ambiguous[key]})
            elif change is None:
                continue
            elif change["change"] == "renamed":
                migrate.append({"arxiv_id": key[0], "old_key": key[1], "new_key": change["new_keys"][0]})
            else:
                review.append({"arxiv_id": key[0], "citation_key": key[1], "reason": change["change"]})
        report.notes["labels"] = {"checked": len(label_rows), "migrate_by_alias": migrate, "review": review}

    return {"contract": CONTRACT, "member": member, "package": str(package),
            "status": "PASS" if not report.violations else "FAIL",
            "rows_checked": keyed_rows, "violations": report.violations, **report.notes}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--member", required=True)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--baseline-bibtex", type=Path)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    result = check_package(args.member, args.package.resolve(),
                           args.baseline_bibtex.resolve() if args.baseline_bibtex else None,
                           args.labels.resolve() if args.labels else None)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    summary = {k: result[k] for k in ("contract", "member", "status")}
    summary["violations"] = [(v["code"], v["count"]) for v in result["violations"]]
    print(json.dumps(summary, ensure_ascii=False))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
