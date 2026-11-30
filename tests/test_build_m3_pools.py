"""Kiểm ``scripts/build_m3_pools.py`` trên snapshot nhỏ tự tạo, ngoại tuyến."""
import json
import subprocess
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build_m3_pools.py"


def _config(path):
    path.write_text(json.dumps({"members": [
        {"mssv": "11111111", "start_month": "2025-01", "start_id": 100,
         "end_month": "2025-01", "end_id": 399},
    ]}), encoding="utf-8")


def _snapshot(root, *, layout="dir"):
    refs, bib = [], []
    for n in range(100, 400):
        aid = f"2501.{n:05d}"
        entries = 20 + n % 15 if n % 3 else 5
        bib += [{"arxiv_id": aid, "citation_key": f"k{i}"} for i in range(entries)]
        refs += [{"arxiv_id": aid, "ref_arxiv_id": f"2401.{i:05d}"} for i in range(5 + n % 10)]
    member = root / "11111111"
    for table, rows in (("references", refs), ("bibtex", bib)):
        if layout == "dir":
            target = member / "data" / table / "part-00000.parquet"
        else:
            target = member / f"{table}.parquet"
        target.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.Table.from_pylist(rows), target)


def _run(tmp_path, *extra, layout="dir"):
    _config(tmp_path / "config.json")
    _snapshot(tmp_path / "members", layout=layout)
    out = tmp_path / "pools.json"
    proc = subprocess.run([sys.executable, str(SCRIPT), "--snapshot", str(tmp_path / "members"),
                           "--config", str(tmp_path / "config.json"), "--output", str(out),
                           "--reserve", "5", *extra], capture_output=True, text=True)
    return proc, out


@pytest.mark.parametrize("layout", ["dir", "file"])
def test_pools_are_disjoint_deterministic_and_meet_quota(tmp_path, layout):
    proc, out = _run(tmp_path, "--previously-viewed", "2501.00101", layout=layout)
    assert proc.returncode == 0, proc.stderr
    member = json.loads(out.read_text())["members"]["11111111"]
    manual = [m["arxiv_id"] for m in member["manual"]]
    assert len(manual) == 5 and all(20 <= m["entries"] <= 30 for m in member["manual"])
    assert "2501.00101" not in manual
    assert member["automatic_required"] == 30  # ceil((300 - 5) * 0.1)
    assert len(member["automatic"]) == 30 and len(member["automatic_reserve"]) == 5
    assert not set(manual) & set(member["automatic"] + member["automatic_reserve"])
    second = tmp_path / "second.json"
    rerun = subprocess.run([sys.executable, str(SCRIPT), "--snapshot", str(tmp_path / "members"),
                            "--config", str(tmp_path / "config.json"), "--output", str(second),
                            "--reserve", "5", "--previously-viewed", "2501.00101"],
                           capture_output=True, text=True)
    assert rerun.returncode == 0
    assert json.loads(second.read_text())["members"] == json.loads(out.read_text())["members"]


def test_refuses_to_overwrite_and_rejects_bad_kept_publication(tmp_path):
    proc, out = _run(tmp_path)
    assert proc.returncode == 0
    again = subprocess.run([sys.executable, str(SCRIPT), "--snapshot", str(tmp_path / "members"),
                            "--config", str(tmp_path / "config.json"), "--output", str(out)],
                           capture_output=True, text=True)
    assert again.returncode != 0 and "không ghi đè" in again.stderr
    bad = subprocess.run([sys.executable, str(SCRIPT), "--snapshot", str(tmp_path / "members"),
                          "--config", str(tmp_path / "config.json"), "--output", str(tmp_path / "x.json"),
                          "--keep-manual", "11111111=2501.00102"], capture_output=True, text=True)
    assert bad.returncode != 0 and "2501.00102" in bad.stderr


def test_excluded_cohort_never_enters_pools(tmp_path):
    proc, out = _run(tmp_path, "--exclude-cohorts", "11111111=1")
    assert proc.returncode == 0, proc.stderr
    member = json.loads(out.read_text())["members"]["11111111"]
    ids = [m["arxiv_id"] for m in member["manual"]] + member["automatic"] + member["automatic_reserve"]
    assert all(int(aid.split(".")[1]) >= 200 for aid in ids)
