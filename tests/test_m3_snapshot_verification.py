"""Offline integrity checks for the M3 input handoff."""

from __future__ import annotations

import pyarrow as pa
import pyarrow.parquet as pq

from scripts.verify_m3_snapshot import schema_fields, sha256_file, verify_snapshot


def test_verifier_detects_changed_bytes_and_extra_shard(tmp_path):
    """A receiver must reject bytes that differ from the pinned manifest."""
    path = tmp_path / "data" / "papers" / "part-00000.parquet"
    path.parent.mkdir(parents=True)
    table = pa.table({"arxiv_id": pa.array(["2501.02642"], type=pa.string())})
    pq.write_table(table, path)
    item = {"table": "papers", "path": "data/papers/part-00000.parquet",
            "bytes": path.stat().st_size, "sha256": sha256_file(path),
            "rows": 1, "schema": schema_fields(path)}
    manifest = {"shards": [item]}
    result = verify_snapshot(tmp_path, manifest)
    assert result["passed"]
    assert result["checks_passed"] == {"sha256": 1, "bytes": 1, "rows": 1, "schema": 1}

    path.write_bytes(path.read_bytes() + b"changed")
    result = verify_snapshot(tmp_path, manifest)
    assert not result["passed"]
    assert {error["check"] for error in result["errors"]} >= {"sha256", "bytes"}

    extra = path.with_name("part-00001.parquet")
    extra.write_bytes(path.read_bytes())
    result = verify_snapshot(tmp_path, manifest)
    assert not result["passed"]
    assert result["errors"][0]["inventory_extra"] == ["data/papers/part-00001.parquet"]


def test_schema_records_nullability(tmp_path):
    """Declared nullability is preserved separately from observed values."""
    path = tmp_path / "sample.parquet"
    schema = pa.schema([pa.field("arxiv_id", pa.string(), nullable=False)])
    pq.write_table(pa.Table.from_arrays([pa.array(["2501.02642"])], schema=schema), path)
    assert schema_fields(path) == [
        {"name": "arxiv_id", "type": "string", "nullable": False}
    ]
