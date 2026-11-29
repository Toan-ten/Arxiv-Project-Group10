"""Verify an M3 input snapshot against its pinned, per-shard manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import pyarrow.parquet as pq


def sha256_file(path: Path) -> str:
    """Return the SHA-256 digest of a file without loading it into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def schema_fields(path: Path) -> list[dict[str, object]]:
    """Return the ordered Arrow fields, including nullability."""
    return [
        {"name": field.name, "type": str(field.type), "nullable": field.nullable}
        for field in pq.ParquetFile(path).schema_arrow
    ]


def verify_snapshot(snapshot: Path, manifest: dict[str, object]) -> dict[str, object]:
    """Check exact shard inventory, bytes, hashes, rows, and schema."""
    expected = {item["path"]: item for item in manifest["shards"]}
    actual = {
        path.relative_to(snapshot).as_posix()
        for table in ("papers", "references", "elements", "hierarchy", "bibtex")
        for path in (snapshot / "data" / table).glob("*.parquet")
    }
    errors = []
    if actual != set(expected):
        errors.append({"inventory_missing": sorted(set(expected) - actual),
                       "inventory_extra": sorted(actual - set(expected))})
    counters = {"sha256": 0, "bytes": 0, "rows": 0, "schema": 0}
    readable = set()
    for relative, item in expected.items():
        path = snapshot / relative
        if not path.is_file():
            continue
        if path.stat().st_size == item["bytes"]:
            counters["bytes"] += 1
        else:
            errors.append({"path": relative, "check": "bytes"})
        if sha256_file(path) == item["sha256"]:
            counters["sha256"] += 1
        else:
            errors.append({"path": relative, "check": "sha256"})
        try:
            parquet = pq.ParquetFile(path)
            readable.add(item["table"])
            if parquet.metadata.num_rows == item["rows"]:
                counters["rows"] += 1
            else:
                errors.append({"path": relative, "check": "rows"})
            if schema_fields(path) == item["schema"]:
                counters["schema"] += 1
            else:
                errors.append({"path": relative, "check": "schema"})
        except (OSError, ValueError) as exc:
            errors.append({"path": relative, "check": "readable",
                           "error": type(exc).__name__})
    return {"passed": not errors, "shards_expected": len(expected),
            "tables_readable": len(readable), "checks_passed": counters,
            "errors": errors}


def main() -> None:
    """Check a downloaded snapshot from any local path."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    result = verify_snapshot(args.snapshot, manifest)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
