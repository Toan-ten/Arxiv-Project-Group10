"""Pairwise and listwise features for M3 reference matching.

Feature rationale (one line per feature):
- title_exact: exact normalised title equality is a high-precision match signal.
- title_jaccard: word-set overlap tolerates minor word-order shifts or subtitle drops.
- title_ratio: normalised character edit similarity captures small OCR/TeX differences.
- author_jaccard: surname overlap verifies co-author agreement beyond title similarity.
- year_exact: matching BibTeX year and arXiv submission year disambiguates sequels.
- year_near: +-1 year tolerance handles arXiv submission vs. conference publication lag.
- title_missing: flags absent titles so models separate missing metadata from mismatch.
- authors_missing: flags absent author lists to prevent false penalties on sparse BibTeX.
- year_missing: flags absent years so missing dates are not treated as year conflicts.
- arxiv_id_in_entry: explicit arXiv URL, prefix, or DOI in entry fields identifies the target.
- title_token_set: token-set fuzzy ratio handles truncated or reordered BibTeX titles.
- first_author_match: matching lead-author surnames anchors attribution when lists are partial.
- title_ratio_gap: margin over the strongest competing candidate highlights unique matches.
- title_ratio_rank: reciprocal rank within the publication matrix normalises relative strength.
- title_containment: |intersection| / min(|A|, |B|) avoids Jaccard's heavy penalty on truncated .bbl titles.
- title_char_ngram: cosine on pure TF character 3-4-gram counts (no fitted IDF so features stay pure, stateless, and leak-free); resilient to merged words, missing spaces, and leftover LaTeX.
- part_mismatch: flags conflicting part/volume numbers (Part I/II/1/2, Vol./Volume N) to separate multi-part series papers.
- author_jaccard_gap: margin over the strongest competing candidate on author_jaccard highlights unique author matches.
- author_jaccard_rank: reciprocal rank of author_jaccard within the publication's candidates normalises relative author strength.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Sequence

import numpy as np
from rapidfuzz.fuzz import ratio, token_set_ratio

from src.m3.text import arxiv_ids_in, author_surnames, first_surname, jaccard, normalize, year_of

FEATURES: tuple[str, ...] = (
    "title_exact",
    "title_jaccard",
    "title_ratio",
    "author_jaccard",
    "year_exact",
    "year_near",
    "title_missing",
    "authors_missing",
    "year_missing",
    "arxiv_id_in_entry",
    "title_token_set",
    "first_author_match",
    "title_ratio_gap",
    "title_ratio_rank",
    "title_containment",
    "title_char_ngram",
    "part_mismatch",
    "author_jaccard_gap",
    "author_jaccard_rank",
)

FEATURE_GROUPS: dict[str, tuple[str, ...]] = {
    "title": (
        "title_exact",
        "title_jaccard",
        "title_ratio",
        "title_token_set",
        "title_containment",
        "title_char_ngram",
    ),
    "author": ("author_jaccard", "first_author_match"),
    "year": ("year_exact", "year_near"),
    "missing": ("title_missing", "authors_missing", "year_missing"),
    "identifier": ("arxiv_id_in_entry",),
    "context": (
        "title_ratio_gap",
        "title_ratio_rank",
        "author_jaccard_gap",
        "author_jaccard_rank",
    ),
    "part": ("part_mismatch",),
}

_PART_RE = re.compile(r"\b(part|pt|volume|vol)\s+(\d+|[ivxlcdm]+)\b")
_ROMAN_CANONICAL_RE = re.compile(
    r"^m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})$"
)
_ROMAN_VALUES = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}


def _roman_to_int(token: str) -> int | None:
    """Parse a canonical lowercase Roman numeral into a positive integer, or None."""
    if not token or not _ROMAN_CANONICAL_RE.match(token):
        return None
    total = 0
    prev = 0
    for ch in reversed(token):
        val = _ROMAN_VALUES[ch]
        total += -val if val < prev else val
        prev = val
    return total if total > 0 else None


def _extract_parts(norm_title: str) -> dict[str, int]:
    """Extract first-seen part/volume numbers from a normalised title."""
    if not norm_title:
        return {}
    found: dict[str, int] = {}
    for label, raw_num in _PART_RE.findall(norm_title):
        num = int(raw_num) if raw_num.isdigit() else _roman_to_int(raw_num)
        if num is None or num <= 0:
            continue
        kind = "part" if label in ("part", "pt") else "volume"
        found.setdefault(kind, num)
    return found


def _part_mismatch(e_parts: dict[str, int], r_parts: dict[str, int]) -> float:
    """Return 1.0 when both titles specify a part/volume number and disagree, else 0.0."""
    if not e_parts or not r_parts:
        return 0.0
    shared = e_parts.keys() & r_parts.keys()
    if shared:
        return float(any(e_parts[k] != r_parts[k] for k in shared))
    return float(next(iter(e_parts.values())) != next(iter(r_parts.values())))


def _char_ngrams(text: str) -> tuple[Counter[str], float]:
    """Build pure-TF character 3-4-gram counts and L2 norm for a normalised string."""
    n = len(text)
    if n < 3:
        return Counter(), 0.0
    counts: Counter[str] = Counter()
    for size in (3, 4):
        if n >= size:
            counts.update(text[i : i + size] for i in range(n - size + 1))
    norm = math.sqrt(sum(v * v for v in counts.values()))
    return counts, norm


def _cosine(
    left: Counter[str], left_norm: float, right: Counter[str], right_norm: float
) -> float:
    """Cosine similarity between two pure-TF count vectors; 0.0 when either is empty."""
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    if len(left) > len(right):
        left, right = right, left
    dot = sum(v * right[k] for k, v in left.items() if k in right)
    if dot == 0:
        return 0.0
    return min(1.0, max(0.0, dot / (left_norm * right_norm)))


def _containment(left: set[str], right: set[str]) -> float:
    """Token containment |left & right| / min(|left|, |right|); 0.0 when either is empty."""
    if not left or not right:
        return 0.0
    return len(left & right) / min(len(left), len(right))


def _gap_and_rank(values: Sequence[float]) -> tuple[list[float], list[float]]:
    """Compute listwise margin over strongest competitor and reciprocal rank in O(n log n)."""
    n = len(values)
    if n == 0:
        return [], []
    if n == 1:
        return [0.0], [1.0]
    sorted_vals = sorted(values, reverse=True)
    rank_of: dict[float, int] = {}
    for pos, val in enumerate(sorted_vals, start=1):
        rank_of.setdefault(val, pos)
    first_max, second_max = sorted_vals[0], sorted_vals[1]
    gaps = [
        val - (second_max if (val == first_max and first_max != second_max) else first_max)
        for val in values
    ]
    ranks = [1.0 / rank_of[val] for val in values]
    return gaps, ranks


def entry_features(entry: dict, references: Sequence[dict]) -> np.ndarray:
    """Compute feature matrix of shape ``(len(references), len(FEATURES))`` for one entry.

    Rows follow the order of ``references``. Never reads ``citation_key``, ``arxiv_id``,
    or any label field.
    """
    n_refs = len(references)
    if n_refs == 0:
        return np.empty((0, len(FEATURES)), dtype=np.float64)

    e_title = normalize(entry.get("title"))
    e_tokens = set(e_title.split())
    e_ngrams, e_ngram_norm = _char_ngrams(e_title)
    e_parts = _extract_parts(e_title)
    e_authors = author_surnames(entry.get("authors"))
    e_first = first_surname(entry.get("authors"))
    e_year = year_of(entry.get("year"))
    e_arxiv_ids = arxiv_ids_in((entry.get("url"), entry.get("doi"), entry.get("journal")))

    matrix = np.zeros((n_refs, len(FEATURES)), dtype=np.float64)
    ratios: list[float] = []
    author_jaccards: list[float] = []
    for idx, ref in enumerate(references):
        r_title = normalize(ref.get("ref_title"))
        r_tokens = set(r_title.split())
        r_ngrams, r_ngram_norm = _char_ngrams(r_title)
        r_parts = _extract_parts(r_title)
        r_authors = author_surnames(ref.get("ref_authors"))
        r_first = first_surname(ref.get("ref_authors"))
        r_year = year_of(ref.get("ref_submission_date"))
        ref_id = str(ref.get("ref_arxiv_id") or "").strip().lower()

        has_titles = bool(e_title and r_title)
        t_ratio = ratio(e_title, r_title) / 100.0 if has_titles else 0.0
        t_set = token_set_ratio(e_title, r_title) / 100.0 if has_titles else 0.0
        a_jaccard = jaccard(e_authors, r_authors)
        has_years = e_year is not None and r_year is not None
        ratios.append(t_ratio)
        author_jaccards.append(a_jaccard)

        matrix[idx, 0] = float(has_titles and e_title == r_title)
        matrix[idx, 1] = jaccard(e_tokens, r_tokens)
        matrix[idx, 2] = t_ratio
        matrix[idx, 3] = a_jaccard
        matrix[idx, 4] = float(has_years and e_year == r_year)
        matrix[idx, 5] = float(has_years and abs(e_year - r_year) <= 1)
        matrix[idx, 6] = float(not has_titles)
        matrix[idx, 7] = float(not e_authors or not r_authors)
        matrix[idx, 8] = float(not has_years)
        matrix[idx, 9] = float(bool(ref_id) and ref_id in e_arxiv_ids)
        matrix[idx, 10] = t_set
        matrix[idx, 11] = float(e_first is not None and r_first is not None and e_first == r_first)
        matrix[idx, 14] = _containment(e_tokens, r_tokens)
        matrix[idx, 15] = _cosine(e_ngrams, e_ngram_norm, r_ngrams, r_ngram_norm) if has_titles else 0.0
        matrix[idx, 16] = _part_mismatch(e_parts, r_parts)

    title_gaps, title_ranks = _gap_and_rank(ratios)
    author_gaps, author_ranks = _gap_and_rank(author_jaccards)
    matrix[:, 12] = title_gaps
    matrix[:, 13] = title_ranks
    matrix[:, 17] = author_gaps
    matrix[:, 18] = author_ranks

    return matrix
