"""Deterministic group splits using publication labels, never model scores."""
from __future__ import annotations

import hashlib
import json
import random
from collections import Counter, defaultdict
from dataclasses import dataclass

from src.m3.pools import Pools
from src.m3.types import EntryId, Label, Partition, Source


@dataclass(frozen=True)
class Split:
    """Publication partitions and the held-out choices made for each member."""

    partitions: dict[str, Partition]
    picks: dict[str, dict]
    seed: int
    criteria: dict


def assign_partitions(pools: Pools, labels: dict[EntryId, Label], *, seed: int,
                      test_history: set[str] = frozenset(),
                      min_auto_matched: int = 10, min_manual_pairs: int = 20) -> Split:
    """Pick one qualifying paper of each source per member for valid and test.

    Previously viewed test publications cannot enter either held-out partition.
    Every remaining pool publication is training data.
    """
    if set(pools.manual) != set(pools.automatic):
        raise ValueError("Manual and automatic pools must have the same members")
    counts: dict[tuple[str, Source], int] = Counter(
        (label.arxiv_id, label.source) for label in labels.values() if label.is_match
    )
    all_ids = [aid for pool in (pools.manual, pools.automatic)
               for ids in pool.values() for aid in ids]
    if len(all_ids) != len(set(all_ids)):
        raise ValueError("Duplicate or overlapping publications in pools")
    partitions = {aid: Partition.TRAIN for aid in sorted(all_ids)}
    picks = {}
    for member in sorted(pools.manual):
        picks[member] = {}
        for kind, pool, minimum, source in (
            ("manual", pools.manual, min_manual_pairs, Source.MANUAL),
            ("auto", pools.automatic, min_auto_matched, Source.AUTO),
        ):
            candidates = sorted(aid for aid in pool[member]
                                if aid not in test_history and counts[aid, source] >= minimum)
            if len(candidates) < 2:
                raise ValueError(f"{member}: too few eligible {kind} picks "
                                 f"({len(candidates)}; need 2 with >= {minimum} matched pairs)")
            valid, test = random.Random(f"{seed}:{member}:{kind}").sample(candidates, 2)
            picks[member][f"valid_{kind}"] = valid
            picks[member][f"test_{kind}"] = test
            partitions[valid], partitions[test] = Partition.VALID, Partition.TEST
    criteria = {
        "min_auto_matched": min_auto_matched, "min_manual_pairs": min_manual_pairs,
        "test_history": sorted(test_history),
        "draw": "sample 2 sorted qualifying IDs with Random(f'{seed}:{member}:{kind}')",
        "held_out_per_member": {"valid_manual": 1, "valid_auto": 1,
                                "test_manual": 1, "test_auto": 1},
    }
    return Split(partitions, picks, seed, criteria)


def split_summary(split: Split, labels: dict[EntryId, Label],
                  members: dict[str, str]) -> list[dict]:
    """Return partition × source × member counts, including empty combinations."""
    groups: dict[tuple, list[Label]] = defaultdict(list)
    for label in labels.values():
        if label.arxiv_id in split.partitions:
            groups[split.partitions[label.arxiv_id], label.source,
                   members[label.arxiv_id]].append(label)
    rows = []
    for partition in Partition:
        for source in Source:
            for member in sorted(set(members.values()) | set(split.picks)):
                group = groups[partition, source, member]
                rows.append({"partition": partition.value, "source": source.value,
                             "member": member,
                             "publications": len({label.arxiv_id for label in group}),
                             "entries": len(group),
                             "matched": sum(label.is_match for label in group)})
    return rows


def check_split(split: Split, pools: Pools) -> list[str]:
    """Collect overlap, membership and per-member held-out count problems."""
    problems = []
    if set(pools.manual) != set(pools.automatic):
        problems.append("Manual and automatic pool member sets differ")
    owners: dict[str, tuple[str, str]] = {}
    for kind, pool in (("manual", pools.manual), ("auto", pools.automatic)):
        for member, ids in sorted(pool.items()):
            for aid in ids:
                if aid in owners:
                    problems.append(f"Publication overlap in pools: {aid}")
                owners[aid] = (member, kind)
    outside = set(split.partitions) - set(owners)
    missing = set(owners) - set(split.partitions)
    if outside:
        problems.append(f"Publications outside pools: {sorted(outside)}")
    if missing:
        problems.append(f"Pool publications missing partitions: {sorted(missing)}")
    expected_members = set(pools.manual) | set(pools.automatic)
    if set(split.picks) != expected_members:
        problems.append("Split picks have wrong member counts")
    seen_picks: set[str] = set()
    expected_keys = {f"{partition}_{kind}" for partition in ("valid", "test")
                     for kind in ("manual", "auto")}
    for member in sorted(expected_members):
        picks = split.picks.get(member, {})
        if set(picks) != expected_keys:
            problems.append(f"{member}: wrong pick counts")
        for key in sorted(expected_keys):
            aid = picks.get(key)
            partition, kind = key.split("_")
            if aid in seen_picks:
                problems.append(f"Held-out publication overlap: {aid}")
            if aid is not None:
                seen_picks.add(aid)
            if (owners.get(aid) != (member, kind)
                    or split.partitions.get(aid) != Partition(partition)):
                problems.append(f"{member}: invalid {key} pick {aid}")
        for kind in ("manual", "auto"):
            for partition in (Partition.VALID, Partition.TEST):
                count = sum(owner == (member, kind) and split.partitions.get(aid) == partition
                            for aid, owner in owners.items())
                if count != 1:
                    problems.append(f"{member}: wrong {partition.value}/{kind} count: {count}")
    for aid, partition in sorted(split.partitions.items()):
        if partition not in tuple(Partition):
            problems.append(f"{aid}: invalid partition {partition!r}")
    return problems


def split_manifest(split: Split, pools: Pools, labels: dict[EntryId, Label],
                   members: dict[str, str]) -> dict:
    """Serialize the split with pool/label fingerprints and validation findings."""
    label_rows = [(key, label.source.value, label.status.value, label.ref_arxiv_id,
                   label.provenance, label.evidence, label.rule_version)
                  for key, label in sorted(labels.items())]
    digest = hashlib.sha256(json.dumps(label_rows, ensure_ascii=False).encode()).hexdigest()
    return {
        "schema": "m3-split-v1", "seed": split.seed, "criteria": split.criteria,
        "pools_sha256": pools.sha256, "pool_replacements": pools.replacements,
        "labels_sha256": digest, "picks": split.picks,
        "partitions": {aid: partition.value
                       for aid, partition in sorted(split.partitions.items())},
        "summary": split_summary(split, labels, members),
        "problems": check_split(split, pools),
    }
