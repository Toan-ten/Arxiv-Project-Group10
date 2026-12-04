"""Label quality: inter-annotator agreement and the automatic rule measured against human labels.

Both reports only *measure*; nothing here creates or changes a label. Measuring the
fixed rule on manually labeled publications does not put those publications through
the automatic labeling pipeline (Q&A 4.1): the rule output is compared and discarded.
"""
from __future__ import annotations

import csv
from collections import Counter
from pathlib import Path
from typing import Iterable

from src.m3.data import Corpus
from src.m3.rules import RULE_VERSION, match_entry
from src.m3.types import EntryId, Label, Source, Status

UNDECIDED = "UNRESOLVED"


def _decision(value: str | None) -> str:
    value = (value or "").strip()
    return value if value else UNDECIDED


def read_decisions(path: str | Path) -> dict[EntryId, str]:
    """Read ``groundtruth_arxiv_id`` decisions of one review sheet keyed by entry."""
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return {((r.get("arxiv_id") or "").strip(), (r.get("citation_key") or "").strip()):
                _decision(r.get("groundtruth_arxiv_id")) for r in csv.DictReader(stream)}


def cohen_kappa(pairs: list[tuple[str, str]]) -> float | None:
    """Cohen's kappa for two raters over nominal categories; None when undefined."""
    if not pairs:
        return None
    n = len(pairs)
    observed = sum(a == b for a, b in pairs) / n
    left, right = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    expected = sum(left[c] * right[c] for c in set(left) | set(right)) / (n * n)
    if expected == 1.0:
        return None
    return (observed - expected) / (1.0 - expected)


def agreement(first: dict[EntryId, str], second: dict[EntryId, str]) -> dict:
    """Agreement of two independent sheets on their common entries.

    ``kappa_reference`` treats every chosen reference, ``NO_MATCH`` and ``UNRESOLVED``
    as categories; ``kappa_matched`` only asks whether the entry has a match at all.
    Entries left undecided by either rater are reported but excluded from kappa.
    """
    common = sorted(set(first) & set(second))
    decided = [(first[k], second[k]) for k in common if UNDECIDED not in (first[k], second[k])]
    matched = [(a != "NO_MATCH", b != "NO_MATCH") for a, b in decided]
    disagreements = [{"arxiv_id": k[0], "citation_key": k[1], "first": first[k], "second": second[k]}
                     for k in common if first[k] != second[k]]
    return {
        "common_entries": len(common),
        "only_in_first": len(set(first) - set(second)),
        "only_in_second": len(set(second) - set(first)),
        "decided_by_both": len(decided),
        "exact_agreement": (sum(a == b for a, b in decided) / len(decided)) if decided else None,
        "kappa_reference": cohen_kappa(decided),
        "kappa_matched": cohen_kappa([(str(a), str(b)) for a, b in matched]),
        "disagreements": disagreements,
    }


def rule_against_manual(labels: dict[EntryId, Label], corpus: Corpus) -> dict:
    """Precision/recall of the fixed automatic rule on human-decided manual entries.

    Precision is over entries where the rule proposes a reference; recall is over
    human ``matched`` entries. ``false_match_on_no_match`` counts rule proposals on
    entries a human confirmed have no reference among the candidates.
    """
    proposed = correct = matched = false_on_no_match = no_match = 0
    by_rule: Counter[str] = Counter()
    correct_by_rule: Counter[str] = Counter()
    errors: list[dict] = []
    for key, label in sorted(labels.items()):
        if label.source is not Source.MANUAL or label.status not in (Status.MATCHED, Status.NO_MATCH):
            continue
        pub = corpus.publications[key[0]]
        result = match_entry(pub.entry(key[1]), pub.references)
        if label.status is Status.MATCHED:
            matched += 1
        else:
            no_match += 1
        if result.ref_arxiv_id is None:
            continue
        proposed += 1
        by_rule[result.rule] += 1
        if result.ref_arxiv_id == label.ref_arxiv_id:
            correct += 1
            correct_by_rule[result.rule] += 1
        else:
            false_on_no_match += label.status is Status.NO_MATCH
            errors.append({"arxiv_id": key[0], "citation_key": key[1], "rule": result.rule,
                           "rule_answer": result.ref_arxiv_id,
                           "human_answer": label.ref_arxiv_id or "NO_MATCH"})
    return {
        "rule_version": RULE_VERSION,
        "manual_matched": matched,
        "manual_no_match": no_match,
        "rule_proposed": proposed,
        "rule_correct": correct,
        "precision": correct / proposed if proposed else None,
        "recall": correct / matched if matched else None,
        "false_match_on_no_match": false_on_no_match,
        "by_rule": {r: {"proposed": by_rule[r], "correct": correct_by_rule[r],
                        "precision": correct_by_rule[r] / by_rule[r]} for r in sorted(by_rule)},
        "errors": errors,
    }


def cross_review_report(pairs: Iterable[tuple[str | Path, str | Path]]) -> dict:
    """Agreement per pair of sheets and pooled over all pairs."""
    per_pair, pooled_first, pooled_second = [], {}, {}
    for first, second in pairs:
        a, b = read_decisions(first), read_decisions(second)
        per_pair.append({"first": str(first), "second": str(second), **agreement(a, b)})
        pooled_first.update(a)
        pooled_second.update(b)
    pooled = agreement(pooled_first, pooled_second)
    pooled.pop("disagreements")
    return {"pairs": per_pair, "pooled": pooled}
