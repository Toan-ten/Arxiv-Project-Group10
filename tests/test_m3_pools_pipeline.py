"""Pipeline M3 đọc tập bài đã khóa (``--pools``), khóa split và không ghi đè phiếu nhãn."""

import csv
import hashlib
import json
import random

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

pytest.importorskip("sklearn")
pytest.importorskip("rapidfuzz")

from src.m3.supervised import load_pools, read_manual_labels, run  # noqa: E402

MANUAL = [f"2501.{2642 + i:05d}" for i in range(5)]


def _rows(papers=510):
    bib, refs = [], []
    for i in range(papers):
        aid = f"2501.{2642 + i:05d}"
        for j in range(20 if i < 5 else 1):
            title = f"Distinct title for study {i} entry {j}"
            bib.append({"arxiv_id": aid, "citation_key": f"key{j}", "title": title,
                        "authors": ["Ada Smith"], "year": 2020})
            refs.append({"arxiv_id": aid, "ref_arxiv_id": f"2401.{i * 20 + j:05d}", "ref_title": title,
                         "ref_authors": ["Ada Smith"], "ref_submission_date": "2020-01-01"})
        refs.append({"arxiv_id": aid, "ref_arxiv_id": f"2301.{i:05d}",
                     "ref_title": "Unrelated competing reference", "ref_authors": ["Bob Jones"],
                     "ref_submission_date": "1999-01-01"})
    return bib, refs


def _write_shards(directory, rows, shards=3, seed=None):
    directory.mkdir(parents=True)
    rows = list(rows)
    if seed is not None:
        random.Random(seed).shuffle(rows)
    size = -(-len(rows) // shards)
    for index in range(shards):
        pq.write_table(pa.Table.from_pylist(rows[index * size:(index + 1) * size]),
                       directory / f"part-{index:05d}.parquet")
    return directory


def _pools(path, automatic, reserve=(), manual=MANUAL):
    path.write_text(json.dumps({
        "schema": "m3-pools-v1",
        "members": {"24120260": {
            "manual": [{"arxiv_id": a} for a in manual],
            "automatic_required": 500,
            "automatic": list(automatic),
            "automatic_reserve": list(reserve),
        }},
    }), encoding="utf-8")
    return path


@pytest.fixture()
def data(tmp_path):
    bib, refs = _rows()
    others = [f"2501.{2642 + i:05d}" for i in range(5, 510)]
    return {
        "bib": bib, "refs": refs,
        "bib_dir": _write_shards(tmp_path / "bib", bib),
        "ref_dir": _write_shards(tmp_path / "ref", refs),
        "pools": _pools(tmp_path / "pools.json", others[:500], others[500:]),
        "others": others,
    }


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fill(sheet, target, truth_for):
    with sheet.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        row.update(groundtruth_arxiv_id=truth_for(row), reviewer="Anh", evidence="title and authors")
    with target.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return target


def _truth(row):
    i = int(row["arxiv_id"].split(".")[1]) - 2642
    return f"2401.{i * 20 + int(row['citation_key'][3:]):05d}"


def test_pools_fix_publications_and_split_independent_of_shard_order(tmp_path, data):
    first = run(data["ref_dir"], data["bib_dir"], tmp_path / "a", experiment_id="e",
                step="split", pools_path=data["pools"])
    shuffled_bib = _write_shards(tmp_path / "bib2", data["bib"], shards=4, seed=7)
    shuffled_ref = _write_shards(tmp_path / "ref2", data["refs"], shards=2, seed=8)
    second = run(shuffled_ref, shuffled_bib, tmp_path / "b", experiment_id="e",
                 step="split", pools_path=data["pools"])
    # Without manual labels the split holds only the automatic publications.
    assert first["partition_publications"] == {"train": 498, "valid": 1, "test": 1}
    assert second["partition_publications"] == first["partition_publications"]
    a, b = tmp_path / "a" / "e", tmp_path / "b" / "e"
    assert _sha(a / "split.json") == _sha(b / "split.json")
    assert _sha(a / "manual_review" / "labels.csv") == _sha(b / "manual_review" / "labels.csv")
    manifest = json.loads((a / "run_manifest.json").read_text())
    assert manifest["manual_pool"] == MANUAL
    assert manifest["partition"][MANUAL[0]] == "test" and manifest["partition"][MANUAL[1]] == "valid"
    assert manifest["partition"][data["others"][0]] == "test"
    assert manifest["partition"][data["others"][1]] == "valid"


def test_changed_data_or_pools_stop_the_same_experiment(tmp_path, data):
    out = tmp_path / "out"
    run(data["ref_dir"], data["bib_dir"], out, experiment_id="e", step="prepare", pools_path=data["pools"])
    other_pools = _pools(tmp_path / "other.json", data["others"][5:505])
    with pytest.raises(ValueError, match="run_manifest"):
        run(data["ref_dir"], data["bib_dir"], out, experiment_id="e", step="prepare", pools_path=other_pools)
    changed = _write_shards(tmp_path / "bib3", data["bib"][:-1])
    with pytest.raises(ValueError, match="fingerprint"):
        run(data["ref_dir"], changed, out, experiment_id="e", step="prepare", pools_path=data["pools"])


def test_filled_review_sheet_is_never_overwritten(tmp_path, data):
    out = tmp_path / "out"
    run(data["ref_dir"], data["bib_dir"], out, experiment_id="e", step="review", pools_path=data["pools"])
    sheet = out / "e" / "manual_review" / "labels.csv"
    _fill(sheet, sheet, _truth)
    before = _sha(sheet)
    run(data["ref_dir"], data["bib_dir"], out, experiment_id="e", step="review", pools_path=data["pools"])
    assert _sha(sheet) == before


def test_lost_manual_publication_stops_and_lost_automatic_uses_reserve(tmp_path, data):
    bib = [r for r in data["bib"] if r["arxiv_id"] not in {MANUAL[2], data["others"][3]}]
    refs = data["refs"]
    by_bib = {}
    for row in bib:
        by_bib.setdefault(row["arxiv_id"], []).append(row)
    eligible = sorted(set(by_bib) & {r["arxiv_id"] for r in refs})
    with pytest.raises(ValueError, match=MANUAL[2]):
        load_pools(data["pools"], "24120260", eligible, by_bib)
    keep = [r for r in data["bib"] if r["arxiv_id"] != data["others"][3]]
    by_bib = {}
    for row in keep:
        by_bib.setdefault(row["arxiv_id"], []).append(row)
    info = load_pools(data["pools"], "24120260", sorted(by_bib), by_bib)
    assert info["automatic_dropped"] == [data["others"][3]]
    assert info["automatic_replacements"] == [data["others"][500]]
    assert len(info["automatic"]) == 500


def test_manual_labels_need_decisions_and_matching_snapshot(tmp_path, data):
    out = tmp_path / "out"
    run(data["ref_dir"], data["bib_dir"], out, experiment_id="e", step="review", pools_path=data["pools"])
    sheet = out / "e" / "manual_review" / "labels.csv"
    bib, refs = {}, {}
    for row in data["bib"]:
        bib.setdefault(row["arxiv_id"], []).append(row)
    for row in data["refs"]:
        refs.setdefault(row["arxiv_id"], []).append(row)
    pending = _fill(sheet, tmp_path / "pending.csv",
                    lambda r: "UNRESOLVED" if r["citation_key"] == "key3" else _truth(r))
    with pytest.raises(ValueError, match="UNRESOLVED"):
        read_manual_labels(pending, MANUAL, bib, refs)
    done = _fill(sheet, tmp_path / "done.csv", _truth)
    assert len(read_manual_labels(done, MANUAL, bib, refs)) == 100
    # A change in another publication keeps the labels; a change in a labelled one stops them.
    other = data["others"][0]
    bib[other] = [dict(bib[other][0], title="Edited elsewhere")]
    assert len(read_manual_labels(done, MANUAL, bib, refs)) == 100
    bib[MANUAL[0]] = [dict(bib[MANUAL[0]][0], title="Edited")] + bib[MANUAL[0]][1:]
    with pytest.raises(ValueError, match="another snapshot"):
        read_manual_labels(done, MANUAL, bib, refs)


def test_complete_run_with_pools_and_manual_labels(tmp_path, data):
    out = tmp_path / "out"
    run(data["ref_dir"], data["bib_dir"], out, experiment_id="e", step="review", pools_path=data["pools"])
    labels = _fill(out / "e" / "manual_review" / "labels.csv", tmp_path / "labels_filled.csv", _truth)
    summary = run(data["ref_dir"], data["bib_dir"], out, experiment_id="e",
                  pools_path=data["pools"], manual_path=labels, release=True)
    assert summary["status"] == "complete"
    assert summary["manual_entries"] == 100
    assert summary["pools"]["manual"] == MANUAL
    assert summary["partition_publications"] == {"train": 501, "valid": 2, "test": 2}
    rows = pq.read_table(out / "e" / "data" / "predictions").to_pylist()
    assert {r["arxiv_id"] for r in rows} == set(MANUAL) | set(data["others"][:500])
