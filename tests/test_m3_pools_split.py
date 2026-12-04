"""Synthetic publication pools and group split regression tests."""
import hashlib
import json
import random
from dataclasses import replace

import pytest

from src.m3.data import Corpus, MemberInputs, Publication
from src.m3.labels import auto_labels
from src.m3.pools import (
    POOLS_SCHEMA, Pools, automatic_quota, build_pools, load_pools,
    rank_automatic, suggest_manual, write_json,
)
from src.m3.split import (
    Split, assign_partitions, check_split, split_manifest, split_summary,
)
from src.m3.types import Label, Partition, Source, Status


def publication(aid, matched=25, total=30, member="one"):
    entries = tuple({"arxiv_id": aid, "citation_key": f"k{i:03}",
                     "title": "exact" if i < matched else "unrelated"}
                    for i in range(total))
    refs = ({"arxiv_id": aid, "ref_arxiv_id": "2001.00001", "ref_title": "exact"},)
    return Publication(aid, member, entries, refs)


def corpus_of(*pubs, assigned=40, members=("one",)):
    inputs = {m: MemberInputs(m, assigned, "files", "content", {}, {}) for m in members}
    return Corpus({p.arxiv_id: p for p in pubs}, inputs)


def pool_fixture():
    pubs = [publication(f"2501.{i:05}") for i in range(10)]
    corpus = corpus_of(*pubs)
    doc = build_pools(corpus, {"one": [pubs[0].arxiv_id]}, snapshot="synthetic", reserve=3)
    return corpus, doc


def test_quota_and_ranking_order():
    assert automatic_quota(5000, 5) == 500
    assert automatic_quota(5000, 0) == 500
    assert automatic_quota(21, 1) == 2
    assert automatic_quota(10, 10) == 0
    with pytest.raises(ValueError):
        automatic_quota(5, 6)
    pubs = [publication("a", 2, 2), publication("b", 3, 3), publication("c", 1, 2),
            publication("d", 2, 2), publication("empty", 0, 0),
            replace(publication("no-refs"), references=()),
            publication("foreign", member="other")]
    ranked = rank_automatic(corpus_of(*pubs), "one", {"b"})
    assert [r["arxiv_id"] for r in ranked] == ["a", "d", "c"]
    assert ranked[-1] == {"arxiv_id": "c", "entries": 2, "matched": 1, "ratio": 0.5}
    all_ranked = rank_automatic(corpus_of(*pubs), "one", set())
    assert [r["arxiv_id"] for r in all_ranked][:3] == ["b", "a", "d"]


def test_manual_suggestions_are_seeded_and_filtered():
    pubs = [publication(str(i)) for i in range(10)]
    pubs += [publication("low", matched=24), publication("long", total=46)]
    corpus = corpus_of(*reversed(pubs))
    got = suggest_manual(corpus, "one", {"0"}, 5, 123)
    expected = random.Random("123:one:manual").sample([str(i) for i in range(1, 10)], 5)
    assert [row["arxiv_id"] for row in got] == expected
    assert got == suggest_manual(corpus, "one", {"0"}, 5, 123)
    assert got != suggest_manual(corpus, "one", {"0"}, 5, 124)
    with pytest.raises(ValueError, match="candidates"):
        suggest_manual(corpus, "one", set(), 99, 123)


def test_build_load_and_no_overwrite(tmp_path):
    corpus, doc = pool_fixture()
    member = doc["members"]["one"]
    assert doc["schema"] == POOLS_SCHEMA and doc["rule_version"] == "auto-v2"
    assert member["automatic_required"] == 4 and member["eligible"] == 10
    assert len(member["reserve"]) == 3
    assert member["manual"] == ["2501.00000"]
    assert [r["arxiv_id"] for r in member["automatic"]] == [f"2501.{i:05}" for i in range(1, 5)]
    assert doc["created_at"].endswith("+00:00")
    path = tmp_path / "pools.json"
    write_json(path, doc)
    pools = load_pools(path, corpus)
    assert pools.manual == {"one": ("2501.00000",)}
    assert len(pools.automatic["one"]) == 4
    assert pools.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    original = path.read_bytes()
    with pytest.raises(FileExistsError):
        write_json(path, {"different": True})
    assert path.read_bytes() == original
    with pytest.raises(ValueError, match="automatic candidates"):
        build_pools(corpus_of(*list(corpus.publications.values())[:2]),
                    {"one": ["2501.00000"]}, snapshot="small")
    with pytest.raises(ValueError, match="manual publications"):
        build_pools(corpus, {"one": ["missing"]}, snapshot="bad")


def test_load_replaces_lost_auto_in_reserve_order(tmp_path):
    corpus, doc = pool_fixture()
    path = tmp_path / "pools.json"
    write_json(path, doc)
    remaining = {k: p for k, p in corpus.publications.items()
                 if k not in {"2501.00001", "2501.00005"}}
    pools = load_pools(path, replace(corpus, publications=remaining))
    assert pools.automatic["one"] == (
        "2501.00006", "2501.00002", "2501.00003", "2501.00004")
    assert pools.replacements == {"one": [{"dropped": "2501.00001", "replacement": "2501.00006"}]}


@pytest.mark.parametrize("problem", [
    "manual", "overlap", "duplicate", "schema", "reserve", "count", "members",
])
def test_load_pool_errors(tmp_path, problem):
    corpus, doc = pool_fixture()
    spec = doc["members"]["one"]
    if problem == "manual":
        spec["manual"] = ["missing-1", "missing-2"]
    elif problem == "overlap":
        spec["automatic"][0]["arxiv_id"] = spec["manual"][0]
    elif problem == "duplicate":
        spec["automatic"][1] = dict(spec["automatic"][0])
    elif problem == "schema":
        doc["schema"] = "m3-pools-v1"
    elif problem == "reserve":
        spec["automatic"][0]["arxiv_id"] = "missing"
        spec["reserve"] = []
    elif problem == "count":
        spec["automatic_required"] = 99
    elif problem == "members":
        doc["members"]["unexpected"] = spec
    path = tmp_path / "bad.json"
    write_json(path, doc)
    with pytest.raises(ValueError) as caught:
        load_pools(path, corpus)
    if problem == "manual":
        assert "missing-1" in str(caught.value) and "missing-2" in str(caught.value)


def split_fixture():
    manual, automatic, labels, members = {}, {}, {}, {}
    for member in ("one", "two"):
        manual[member] = tuple(f"{member}-manual-{i}" for i in range(6))
        automatic[member] = tuple(f"{member}-auto-{i}" for i in range(5))
        for kind, ids in (("manual", manual[member]), ("auto", automatic[member])):
            for index, aid in enumerate(ids):
                members[aid] = member
                minimum = 20 if kind == "manual" else 10
                matches = minimum - 1 if index == 0 else minimum
                for i in range(30):
                    status = Status.MATCHED if i < matches else Status.UNRESOLVED
                    source = Source.MANUAL if kind == "manual" else Source.AUTO
                    label = Label(aid, str(i), source, status,
                                  "2001.00001" if status is Status.MATCHED else None, kind)
                    labels[label.key] = label
    return Pools(manual, automatic, "poolhash", {}), labels, members


def test_split_determinism_counts_qualification_and_manifest():
    pools, labels, members = split_fixture()
    split = assign_partitions(pools, labels, seed=123)
    reversed_labels = dict(reversed(list(labels.items())))
    assert split == assign_partitions(pools, reversed_labels, seed=123)
    assert check_split(split, pools) == []
    assert len(split.partitions) == 22
    held_out = [aid for aid, partition in split.partitions.items() if partition is not Partition.TRAIN]
    assert len(held_out) == len(set(held_out)) == 8
    for member, picks in split.picks.items():
        assert set(picks) == {"valid_manual", "valid_auto", "test_manual", "test_auto"}
        for key, aid in picks.items():
            assert members[aid] == member and not aid.endswith("-0")
            assert split.partitions[aid] == Partition(key.split("_")[0])
            minimum = 20 if key.endswith("manual") else 10
            matched = sum(label.is_match for label in labels.values() if label.arxiv_id == aid)
            assert matched >= minimum
    rows = split_summary(split, labels, members)
    assert len(rows) == 12
    assert all(row["publications"] == 1 for row in rows if row["partition"] != "train")
    assert sum(row["entries"] for row in rows) == 22 * 30
    assert {row["publications"] for row in rows if row["partition"] == "train"} == {3, 4}
    manifest = split_manifest(split, pools, labels, members)
    assert manifest["pools_sha256"] == "poolhash" and manifest["problems"] == []
    assert len(manifest["labels_sha256"]) == 64
    json.dumps(manifest)


def test_history_exclusion_and_insufficient_candidates():
    pools, labels, _ = split_fixture()
    prior = assign_partitions(pools, labels, seed=123)
    history = {picks["test_manual"] for picks in prior.picks.values()}
    history |= {picks["test_auto"] for picks in prior.picks.values()}
    split = assign_partitions(pools, labels, seed=123, test_history=history)
    assert all(split.partitions[aid] is Partition.TRAIN for aid in history)
    for member in pools.manual:
        history.update(pools.manual[member][1:-1])
    with pytest.raises(ValueError, match="too few eligible manual"):
        assign_partitions(pools, labels, seed=123, test_history=history)
    with pytest.raises(ValueError, match="too few eligible auto"):
        assign_partitions(pools, labels, seed=123, min_auto_matched=11)


def test_check_split_collects_overlap_wrong_counts_and_outside_papers():
    pools, labels, _ = split_fixture()
    split = assign_partitions(pools, labels, seed=123)
    partitions = dict(split.partitions, outside=Partition.TEST)
    first = split.picks["one"]["valid_manual"]
    partitions[first] = Partition.TRAIN
    picks = {m: dict(p) for m, p in split.picks.items()}
    picks["one"]["test_manual"] = first
    broken = Split(partitions, picks, split.seed, split.criteria)
    problems = "\n".join(check_split(broken, pools))
    assert "outside pools" in problems and "overlap" in problems and "count" in problems
    overlap = replace(pools, automatic={**pools.automatic,
                                      "one": pools.automatic["one"] + (first,)})
    with pytest.raises(ValueError, match="overlapping"):
        assign_partitions(overlap, labels, seed=123)
    assert any("overlap" in problem for problem in check_split(split, overlap))
