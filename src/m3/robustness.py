"""Supplementary evaluations reported next to, never instead of, the official test MRR@5.

- ``bootstrap_ci``: uncertainty of an MRR@5 over few publications, resampling whole
  publications because entries of one publication are not independent.
- ``leave_one_publication_out``: each manually labeled TRAIN/VALID publication is scored
  by a model fitted without it; widens the manual evidence beyond the 4 VALID papers.
- ``mask_identifiers``: removes arXiv identifiers written in the entry so the model must
  match by title/authors/year (Q&A 7 side experiment).
- ``open_set``: a no-match threshold chosen on VALID, reported as end-to-end decisions.
"""
from __future__ import annotations

import random
import re
from dataclasses import replace
from typing import Iterable, Sequence

import numpy as np

from src.m3 import model
from src.m3.data import Publication
from src.m3.evaluate import mrr
from src.m3.types import EntryId, Label, Partition, Source, Status

_ARXIV = re.compile(r"(arxiv[:/.\s]*|abs/|pdf/)?\b(\d{4}\.\d{4,5}|[a-z\-]+(\.[A-Z]{2})?/\d{7})(v\d+)?", re.I)


def bootstrap_ci(entries: Sequence[dict], *, n_boot: int = 2000, seed: int = 0,
                 level: float = 0.95) -> dict:
    """Percentile CI of MRR@5 resampling publications (``entries`` from ``evaluate``)."""
    by_pub: dict[str, list[float]] = {}
    for row in entries:
        by_pub.setdefault(row["arxiv_id"], []).append(float(row["rr"]))
    pubs = sorted(by_pub)
    if not pubs:
        return {"publications": 0, "entries": 0, "mrr_at_5": None, "low": None, "high": None}
    total = sum(map(sum, by_pub.values())) / sum(map(len, by_pub.values()))
    rng = random.Random(seed)
    stats = []
    for _ in range(n_boot):
        sample = [by_pub[rng.choice(pubs)] for _ in pubs]
        stats.append(sum(map(sum, sample)) / sum(map(len, sample)))
    stats.sort()
    alpha = (1.0 - level) / 2
    pick = lambda q: stats[min(len(stats) - 1, max(0, int(round(q * (len(stats) - 1)))))]
    return {"publications": len(pubs), "entries": sum(map(len, by_pub.values())), "mrr_at_5": total,
            "low": pick(alpha), "high": pick(1 - alpha), "level": level, "n_boot": n_boot, "seed": seed,
            "resampling_unit": "publication"}


def leave_one_publication_out(publications: dict[str, Publication], partitions: dict[str, Partition],
                              labels: dict[EntryId, Label], spec: model.ModelSpec, seed: int) -> dict:
    """Score each manual TRAIN/VALID publication with a model fitted on TRAIN without it.

    TEST publications are never read. A held-out VALID publication is scored by a model
    fitted on all of TRAIN (it was never in TRAIN); a held-out TRAIN publication by a
    model fitted on TRAIN minus that publication.
    """
    train = {aid for aid, part in partitions.items() if part is Partition.TRAIN}
    manual = sorted({k[0] for k, v in labels.items() if v.source is Source.MANUAL
                     and partitions.get(k[0]) in (Partition.TRAIN, Partition.VALID)})
    visible = {k: v for k, v in labels.items() if partitions.get(k[0]) in (Partition.TRAIN, Partition.VALID)}
    per_pub = {a: model.training_rows_with_groups([publications[a]], visible) for a in sorted(train)}
    width = len(model.FEATURES)
    rows, cache = [], {}
    for aid in manual:
        fit_ids = tuple(sorted(train - {aid}))
        if fit_ids not in cache:
            parts = [per_pub[a] for a in fit_ids if len(per_pub[a][1])]
            x = np.vstack([p[0] for p in parts]) if parts else np.empty((0, width))
            y = np.concatenate([p[1] for p in parts]) if parts else np.empty(0)
            offsets = np.cumsum([0] + [int(p[2].max()) + 1 for p in parts[:-1]])
            groups = (np.concatenate([p[2] + o for p, o in zip(parts, offsets)])
                      if parts else np.empty(0, dtype=np.int64))
            cache = {fit_ids: model.Ranker(spec, seed).fit(x, y, groups)}  # one fitted model in memory
        ranker = cache[fit_ids]
        keys = [k for k in visible if k[0] == aid]
        report = mrr(model.predict(ranker, [publications[aid]]), visible, keys)
        rows.append({"arxiv_id": aid, "member": publications[aid].member, "partition": partitions[aid].value,
                     "mrr_at_5": report["mrr_at_5"], "numerator": report["numerator"],
                     "denominator": report["denominator"]})
    numerator = sum(r["numerator"] for r in rows)
    denominator = sum(r["denominator"] for r in rows)
    return {"model": spec.name, "publications": rows, "pooled": {
        "mrr_at_5": numerator / denominator if denominator else None,
        "numerator": numerator, "denominator": denominator}}


def mask_entry(entry: dict) -> dict:
    """Copy of ``entry`` without arXiv identifiers in url/doi/journal (title/authors/year kept)."""
    masked = dict(entry)
    for field in ("url", "doi"):
        if masked.get(field) and _ARXIV.search(str(masked[field])):
            masked[field] = None
    if masked.get("journal"):
        masked["journal"] = _ARXIV.sub("", str(masked["journal"])).strip(" ,;:") or None
    return masked


def mask_identifiers(publications: Iterable[Publication]) -> dict[str, Publication]:
    """Masked copies of ``publications`` keyed by arXiv ID."""
    return {p.arxiv_id: replace(p, entries=tuple(mask_entry(e) for e in p.entries)) for p in publications}


def top_scores(ranker: model.Ranker, publications: Iterable[Publication]) -> dict[EntryId, tuple[str | None, float]]:
    """Best candidate and its score for every entry (None, -inf without candidates)."""
    block = model.feature_block(publications)
    out: dict[EntryId, tuple[str | None, float]] = {k: (None, float("-inf")) for k in block.empty}
    scores = ranker.scores(block.X) if block.spans else np.empty(0)
    for key, ref_ids, start, stop in block.spans:
        part = scores[start:stop]
        best = min(range(len(ref_ids)), key=lambda i: (-float(part[i]), ref_ids[i]))
        out[key] = (ref_ids[best], float(part[best]))
    return out


def _decisions(tops: dict, labels: dict[EntryId, Label], keys: Iterable[EntryId], threshold: float) -> dict:
    tp = fp = fn = correct = total = 0
    for key in keys:
        label = labels.get(key)
        if label is None or label.status not in (Status.MATCHED, Status.NO_MATCH):
            continue
        guess, score = tops.get(key, (None, float("-inf")))
        predicted = guess if score >= threshold else None
        truth = label.ref_arxiv_id if label.status is Status.MATCHED else None
        total += 1
        correct += predicted == truth
        if predicted is not None and predicted == truth:
            tp += 1
        elif predicted is not None:
            fp += 1
        if truth is not None and predicted != truth:
            fn += 1
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = (2 * precision * recall / (precision + recall)) if precision and recall else None
    return {"threshold": threshold, "entries": total, "e2e_accuracy": correct / total if total else None,
            "precision": precision, "recall": recall, "f1": f1}


def open_set(ranker: model.Ranker, valid: list[Publication], labels: dict[EntryId, Label],
             evaluate_on: list[Publication] | None = None) -> dict:
    """Pick the no-match threshold maximising VALID end-to-end accuracy; optionally apply it.

    Decided labels only: ``matched`` and human ``no_match``; heuristic abstentions are
    not ground truth for "no reference exists" and are skipped.
    """
    tops = top_scores(ranker, valid)
    keys = sorted(k for k in tops if k[0] in {p.arxiv_id for p in valid})
    candidates = sorted({s for _, s in tops.values() if s != float("-inf")}) or [0.0]
    # thresholds ascend, so max() keeps the lowest threshold reaching the best accuracy
    best = max((_decisions(tops, labels, keys, t) for t in [float("-inf"), *candidates]),
               key=lambda r: r["e2e_accuracy"] or 0.0)
    report = {"valid": best}
    if evaluate_on is not None:
        other = top_scores(ranker, evaluate_on)
        report["applied"] = _decisions(other, labels, sorted(other), best["threshold"])
    return report
