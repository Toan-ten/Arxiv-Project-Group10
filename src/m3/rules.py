"""Conservative automatic labels, independent of the trained ranker."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from rapidfuzz.fuzz import ratio

from src.m3.text import arxiv_ids_in, author_surnames, jaccard, normalize

RULE_VERSION = "auto-v2"
THRESHOLDS = {"title_ratio": 0.96, "title_margin": 0.08, "author_jaccard": 0.5}


@dataclass(frozen=True)
class RuleMatch:
    """Reference selected by a fixed rule, or the reason for abstaining."""

    ref_arxiv_id: str | None
    rule: str


def match_entry(entry: dict, references: Sequence[dict]) -> RuleMatch:
    """Apply the rule fixed before modelling (Q&A row 4.4).

    auto-v2 is auto-v1 of supervised.py plus arXiv DOI/journal identifiers.
    """
    identifiers = arxiv_ids_in(entry.get(k) for k in ("url", "doi", "journal"))
    found = identifiers.intersection(r["ref_arxiv_id"] for r in references)
    if len(found) == 1:
        return RuleMatch(next(iter(found)), "arxiv_id_in_entry")
    title = normalize(entry.get("title"))
    if not title:
        return RuleMatch(None, "no_title")
    exact = [r["ref_arxiv_id"] for r in references
             if normalize(r.get("ref_title")) == title]
    if len(exact) == 1:
        return RuleMatch(exact[0], "unique_title_exact")
    scored = sorted(
        ((ratio(title, normalize(r.get("ref_title"))) / 100, r)
         for r in references),
        key=lambda item: (-item[0], item[1]["ref_arxiv_id"]),
    )
    if scored:
        best, reference = scored[0]
        second = scored[1][0] if len(scored) > 1 else 0.0
        authors = jaccard(author_surnames(entry.get("authors")),
                          author_surnames(reference.get("ref_authors")))
        if (best >= THRESHOLDS["title_ratio"]
                and best - second >= THRESHOLDS["title_margin"]
                and authors >= THRESHOLDS["author_jaccard"]):
            return RuleMatch(reference["ref_arxiv_id"], "title_author_rule")
    return RuleMatch(None, "no_rule_match")
