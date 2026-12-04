"""Evaluation metrics, slice reports, and error taxonomy for M3 reference matching."""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Iterable, Sequence

from rapidfuzz.fuzz import ratio

from src.m3.data import Publication
from src.m3.text import normalize
from src.m3.types import EntryId, Label, Partition, Status

ERROR_CATEGORIES: tuple[str, ...] = (
    "entry_title_missing",
    "truth_title_dissimilar",
    "confusable_candidate",
    "other",
)


def reciprocal_rank(candidates: Sequence[str | None], truth: str | None) -> float:
    """Reciprocal rank at 5; 0.0 when ``truth`` is None or absent from top 5."""
    if truth is None:
        return 0.0
    top5 = list(candidates[:5])
    if truth not in top5:
        return 0.0
    return 1.0 / (top5.index(truth) + 1)


def _truth_rank(candidates: Sequence[str | None], truth: str | None) -> int | None:
    if truth is None:
        return None
    top5 = list(candidates[:5])
    if truth not in top5:
        return None
    return top5.index(truth) + 1


def mrr(
    rankings: dict[EntryId, list[str | None]] | dict[EntryId, Sequence[str | None]],
    labels: dict[EntryId, Label],
    keys: Iterable[EntryId],
) -> dict:
    """Compute MRR@5 over ``MATCHED`` labels in ``keys`` (decision D1).

    Entries with non-matched statuses (``no_match``, ``heuristic_no_match``,
    ``unresolved``) or missing labels are excluded from the denominator and counted
    under ``excluded``.
    """
    numerator = 0.0
    denominator = 0
    hits = {k: 0 for k in range(1, 6)}
    excluded: Counter[str] = Counter()

    for key in keys:
        label = labels.get(key)
        if label is None:
            excluded["unlabeled"] += 1
            continue
        if label.status is not Status.MATCHED:
            excluded[label.status.value] += 1
            continue
        rank_pos = _truth_rank(rankings.get(key, ()), label.ref_arxiv_id)
        denominator += 1
        if rank_pos is not None:
            numerator += 1.0 / rank_pos
            for k in range(rank_pos, 6):
                hits[k] += 1

    return {
        "mrr_at_5": numerator / denominator if denominator else 0.0,
        "numerator": numerator,
        "denominator": denominator,
        "hits_at": {k: (hits[k] / denominator if denominator else 0.0) for k in range(1, 6)},
        "excluded": dict(sorted(excluded.items())),
    }


def evaluate(
    rankings: dict[EntryId, list[str | None]] | dict[EntryId, Sequence[str | None]],
    labels: dict[EntryId, Label],
    partitions: dict[str, Partition],
    members: dict[str, str],
    partition: Partition,
) -> dict:
    """Evaluate rankings on ``partition`` with official, per-source, and per-member slices."""
    target = Partition(partition)
    keys = sorted(key for key in labels if partitions.get(key[0]) == target)

    by_source_keys: dict[str, list[EntryId]] = defaultdict(list)
    by_member_keys: dict[str, list[EntryId]] = defaultdict(list)
    by_member_source_keys: dict[str, dict[str, list[EntryId]]] = defaultdict(lambda: defaultdict(list))
    entries: list[dict] = []

    for key in keys:
        aid, ckey = key
        label = labels[key]
        member = members.get(aid, "unknown")
        source = label.source.value
        by_source_keys[source].append(key)
        by_member_keys[member].append(key)
        by_member_source_keys[member][source].append(key)

        if label.status is Status.MATCHED:
            rank_pos = _truth_rank(rankings.get(key, ()), label.ref_arxiv_id)
            entries.append(
                {
                    "arxiv_id": aid,
                    "citation_key": ckey,
                    "member": member,
                    "source": source,
                    "truth": label.ref_arxiv_id,
                    "rank": rank_pos,
                    "rr": (1.0 / rank_pos) if rank_pos is not None else 0.0,
                }
            )

    return {
        "partition": target.value,
        "official": mrr(rankings, labels, keys),
        "by_source": {s: mrr(rankings, labels, k) for s, k in sorted(by_source_keys.items())},
        "by_member": {m: mrr(rankings, labels, k) for m, k in sorted(by_member_keys.items())},
        "by_member_source": {
            m: {s: mrr(rankings, labels, k) for s, k in sorted(sources.items())}
            for m, sources in sorted(by_member_source_keys.items())
        },
        "entries": entries,
    }


def _title_ratio(entry_norm: str, ref_norm: str) -> float:
    return ratio(entry_norm, ref_norm) / 100.0 if (entry_norm and ref_norm) else 0.0


def error_analysis(
    report_entries: Sequence[dict],
    publications: dict[str, Publication],
    rankings: dict[EntryId, list[str | None]] | dict[EntryId, Sequence[str | None]],
) -> dict:
    """Classify every sample not at rank 1 into its first matching failure cause."""
    counts = {cat: 0 for cat in ERROR_CATEGORIES}
    examples: dict[str, list[dict]] = {cat: [] for cat in ERROR_CATEGORIES}

    for row in report_entries:
        rank_pos = row.get("rank")
        if rank_pos == 1:
            continue

        aid = row["arxiv_id"]
        ckey = row["citation_key"]
        truth = row["truth"]
        pub = publications[aid]
        entry = pub.entry(ckey)
        ref_by_id = {ref["ref_arxiv_id"]: ref for ref in pub.references}

        e_norm = normalize(entry.get("title"))
        truth_ref = ref_by_id.get(truth)
        t_norm = normalize(truth_ref.get("ref_title")) if truth_ref else ""
        truth_score = _title_ratio(e_norm, t_norm)

        ranked = [c for c in rankings.get((aid, ckey), ()) if c is not None]
        higher_ranked = ranked[: rank_pos - 1] if rank_pos is not None else ranked[:5]

        if not e_norm:
            cause = "entry_title_missing"
        elif truth_score < 0.6:
            cause = "truth_title_dissimilar"
        elif any(
            _title_ratio(e_norm, normalize((ref_by_id.get(cid) or {}).get("ref_title"))) >= truth_score
            for cid in higher_ranked
        ):
            cause = "confusable_candidate"
        else:
            cause = "other"

        counts[cause] += 1
        if len(examples[cause]) < 5:
            top_id = ranked[0] if ranked else None
            top_ref = ref_by_id.get(top_id) if top_id else None
            examples[cause].append(
                {
                    "arxiv_id": aid,
                    "citation_key": ckey,
                    "truth": truth,
                    "rank": rank_pos,
                    "entry_title": entry.get("title") or "",
                    "truth_title": (truth_ref.get("ref_title") or "") if truth_ref else "",
                    "top_candidate": top_id,
                    "top_candidate_title": (top_ref.get("ref_title") or "") if top_ref else "",
                }
            )

    return {
        "total_errors": sum(counts.values()),
        "counts": counts,
        "examples": examples,
    }
