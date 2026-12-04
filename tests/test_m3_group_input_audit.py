"""Offline checks for group range and pinned source verification."""

from __future__ import annotations

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from scripts.audit_m3_group_inputs import assigned_ids, stage_member
from scripts.verify_m3_snapshot import sha256_file


def test_member_range_contains_exactly_five_thousand_ids():
    """The group audit keeps absent publications in its inventory."""
    ids = assigned_ids("2502.08235", "2502.13234")
    assert len(ids) == len(set(ids)) == 5000
    assert ids[0] == "2502.08235"
    assert ids[-1] == "2502.13234"
    with pytest.raises(ValueError):
        assigned_ids("2502.08235", "2502.13233")


def test_stage_member_requires_pinned_lfs_digest(tmp_path):
    """A downloaded shard must match the immutable Hub tree."""
    source = tmp_path / "source"
    source.mkdir()
    path = source / "papers.parquet"
    pq.write_table(pa.table({"arxiv_id": ["2507.16659"]}), path)
    member = {"member_id": "24120035", "source_kind": "huggingface",
              "local_dir": str(source), "file_pattern": "{table}.parquet"}
    remote = {"papers.parquet": {"lfs": {
        "oid": sha256_file(path), "size": path.stat().st_size}}}
    files, missing = stage_member(member, tmp_path / "snapshot", remote)
    assert len(files) == 1
    assert set(missing) == {"references", "elements", "hierarchy", "bibtex"}
    assert files[0]["sha256"] == remote["papers.parquet"]["lfs"]["oid"]

    remote["papers.parquet"]["lfs"]["oid"] = "0" * 64
    with pytest.raises(ValueError, match="LFS mismatch"):
        stage_member(member, tmp_path / "snapshot", remote)
