"""Rank and lock group publication pools, retaining ordered automatic reserves."""
from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from src.m3.data import Corpus
from src.m3.labels import auto_labels
from src.m3.rules import RULE_VERSION, THRESHOLDS

POOLS_SCHEMA = "m3-pools-v2"


def automatic_quota(assigned_positions: int, n_manual: int) -> int:
    """Ten percent of assigned positions outside manual, rounded upward."""
    if not 0 <= n_manual <= assigned_positions:
        raise ValueError("Require 0 <= n_manual <= assigned_positions")
    return (assigned_positions - n_manual + 9) // 10


def rank_automatic(corpus: Corpus, member: str, exclude: set[str]) -> list[dict]:
    """Run the rule on all eligible non-excluded papers; rank ratio, count, ID."""
    ranked = []
    for pub in corpus.of_member(member, eligible_only=True):
        if pub.arxiv_id in exclude:
            continue
        matched = sum(label.is_match for label in auto_labels(pub).values())
        ranked.append({"arxiv_id": pub.arxiv_id, "entries": len(pub.entries),
                       "matched": matched, "ratio": matched / len(pub.entries)})
    return sorted(ranked, key=lambda row: (-row["ratio"], -row["matched"], row["arxiv_id"]))


def suggest_manual(corpus: Corpus, member: str, exclude: set[str], k: int,
                   seed: int, *, min_matched: int = 25,
                   max_entries: int = 45) -> list[dict]:
    """Sample likely human-review candidates; rule counts are only a selection prior."""
    candidates = sorted(
        (row for row in rank_automatic(corpus, member, exclude)
         if row["matched"] >= min_matched and row["entries"] <= max_entries),
        key=lambda row: row["arxiv_id"],
    )
    if k < 0 or k > len(candidates):
        raise ValueError(f"{member}: requested {k} manual suggestions "
                         f"from {len(candidates)} candidates")
    return random.Random(f"{seed}:{member}:manual").sample(candidates, k)


def _manual_problems(corpus: Corpus, manual: Mapping[str, Sequence[str]]) -> list[str]:
    """List duplicate or ineligible manual IDs without moving human labels."""
    problems = []
    for member, ids in sorted(manual.items()):
        eligible = {p.arxiv_id for p in corpus.of_member(member, eligible_only=True)}
        if len(ids) != len(set(ids)):
            problems.append(f"{member}: duplicate manual publication")
        lost = sorted(set(ids) - eligible)
        if lost:
            problems.append(f"{member}: manual publications no longer eligible: {lost}")
    return problems


def build_pools(corpus: Corpus, manual: dict[str, list[str]], *,
                snapshot: str, reserve: int = 50) -> dict:
    """Lock manual IDs and the highest rule-match-ratio automatic publications."""
    if set(manual) != set(corpus.members):
        raise ValueError("Manual members must equal corpus members")
    if reserve < 0:
        raise ValueError("reserve must be non-negative")
    problems = _manual_problems(corpus, manual)
    if problems:
        raise ValueError("\n".join(problems))
    members = {}
    for member, inputs in sorted(corpus.members.items()):
        ids = sorted(manual[member])
        ranked = rank_automatic(corpus, member, set(ids))
        required = automatic_quota(inputs.assigned_positions, len(ids))
        if len(ranked) < required:
            raise ValueError(f"{member}: only {len(ranked)} automatic candidates "
                             f"for {required} required")
        members[member] = {
            "manual": ids, "automatic": ranked[:required],
            "automatic_required": required, "eligible": len(ranked) + len(ids),
            "reserve": ranked[required:required + reserve],
        }
    return {
        "schema": POOLS_SCHEMA, "created_at": datetime.now(timezone.utc).isoformat(),
        "snapshot": snapshot, "rule_version": RULE_VERSION,
        "criteria": {
            "automatic_fraction": 0.1, "automatic_reserve": reserve,
            "automatic_quota": "ceil(0.10 * (assigned_positions - n_manual))",
            "eligibility": "same-member publication with entries and arXiv references",
            "ranking": ["ratio desc", "matched desc", "arxiv_id asc"],
            "thresholds": dict(THRESHOLDS),
        },
        "members": members,
    }


@dataclass(frozen=True)
class Pools:
    """Effective locked pools and an audit of replacements on the current corpus."""

    manual: dict[str, tuple[str, ...]]
    automatic: dict[str, tuple[str, ...]]
    sha256: str
    replacements: dict[str, list]


def load_pools(path: str | Path, corpus: Corpus) -> Pools:
    """Read v2 pools, failing on lost manual papers and replacing lost automatic IDs."""
    payload = Path(path).read_bytes()
    doc = json.loads(payload)
    if doc.get("schema") != POOLS_SCHEMA:
        raise ValueError(f"Unsupported pools schema {doc.get('schema')!r}")
    specs = doc.get("members", {})
    if set(specs) != set(corpus.members):
        raise ValueError("Pool members must equal corpus members")
    manual = {member: tuple(spec["manual"]) for member, spec in sorted(specs.items())}
    problems = _manual_problems(corpus, manual)
    automatic: dict[str, tuple[str, ...]] = {}
    replacements: dict[str, list] = {}
    for member, spec in sorted(specs.items()):
        selected = [row["arxiv_id"] for row in spec["automatic"]]
        required = spec["automatic_required"]
        eligible = {p.arxiv_id for p in corpus.of_member(member, eligible_only=True)}
        if not isinstance(required, int) or required < 0 or len(selected) != required:
            problems.append(f"{member}: wrong automatic count for automatic_required")
        if len(selected) != len(set(selected)):
            problems.append(f"{member}: duplicate automatic publication")
        overlap = set(selected) & set(manual[member])
        if overlap:
            problems.append(f"{member}: manual/automatic overlap: {sorted(overlap)}")
        used = set(manual[member]) | set(selected)
        reserves = iter(row["arxiv_id"] for row in spec.get("reserve", []))
        effective = []
        replacements[member] = []
        for aid in selected:
            if aid in eligible:
                effective.append(aid)
                continue
            replacement = next((r for r in reserves if r in eligible and r not in used), None)
            if replacement is None:
                problems.append(f"{member}: automatic publication {aid} lost; reserve exhausted")
                continue
            used.add(replacement)
            effective.append(replacement)
            replacements[member].append({"dropped": aid, "replacement": replacement})
        automatic[member] = tuple(effective)
    if problems:
        raise ValueError("\n".join(problems))
    return Pools(manual, automatic, hashlib.sha256(payload).hexdigest(), replacements)


def write_json(path: str | Path, doc: dict) -> None:
    """Write a JSON document once; refuse to overwrite an existing artifact."""
    payload = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(payload)
