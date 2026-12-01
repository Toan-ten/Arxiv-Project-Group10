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
"""
from __future__ import annotations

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
)

FEATURE_GROUPS: dict[str, tuple[str, ...]] = {
    "title": ("title_exact", "title_jaccard", "title_ratio", "title_token_set"),
    "author": ("author_jaccard", "first_author_match"),
    "year": ("year_exact", "year_near"),
    "missing": ("title_missing", "authors_missing", "year_missing"),
    "identifier": ("arxiv_id_in_entry",),
    "context": ("title_ratio_gap", "title_ratio_rank"),
}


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
    e_authors = author_surnames(entry.get("authors"))
    e_first = first_surname(entry.get("authors"))
    e_year = year_of(entry.get("year"))
    e_arxiv_ids = arxiv_ids_in((entry.get("url"), entry.get("doi"), entry.get("journal")))

    matrix = np.zeros((n_refs, len(FEATURES)), dtype=np.float64)
    ratios: list[float] = []
    for idx, ref in enumerate(references):
        r_title = normalize(ref.get("ref_title"))
        r_tokens = set(r_title.split())
        r_authors = author_surnames(ref.get("ref_authors"))
        r_first = first_surname(ref.get("ref_authors"))
        r_year = year_of(ref.get("ref_submission_date"))
        ref_id = str(ref.get("ref_arxiv_id") or "").strip().lower()

        has_titles = bool(e_title and r_title)
        t_ratio = ratio(e_title, r_title) / 100.0 if has_titles else 0.0
        t_set = token_set_ratio(e_title, r_title) / 100.0 if has_titles else 0.0
        has_years = e_year is not None and r_year is not None
        ratios.append(t_ratio)

        matrix[idx, 0] = float(has_titles and e_title == r_title)
        matrix[idx, 1] = jaccard(e_tokens, r_tokens)
        matrix[idx, 2] = t_ratio
        matrix[idx, 3] = jaccard(e_authors, r_authors)
        matrix[idx, 4] = float(has_years and e_year == r_year)
        matrix[idx, 5] = float(has_years and abs(e_year - r_year) <= 1)
        matrix[idx, 6] = float(not has_titles)
        matrix[idx, 7] = float(not e_authors or not r_authors)
        matrix[idx, 8] = float(not has_years)
        matrix[idx, 9] = float(bool(ref_id) and ref_id in e_arxiv_ids)
        matrix[idx, 10] = t_set
        matrix[idx, 11] = float(e_first is not None and r_first is not None and e_first == r_first)

    sorted_ratios = sorted(ratios, reverse=True)
    rank_of: dict[float, int] = {}
    for pos, val in enumerate(sorted_ratios, start=1):
        rank_of.setdefault(val, pos)

    if n_refs > 1:
        first_max, second_max = sorted_ratios[0], sorted_ratios[1]
        for idx, t_ratio in enumerate(ratios):
            best_other = second_max if (t_ratio == first_max and first_max != second_max) else first_max
            matrix[idx, 12] = t_ratio - best_other
            matrix[idx, 13] = 1.0 / rank_of[t_ratio]
    else:
        matrix[0, 12] = 0.0
        matrix[0, 13] = 1.0

    return matrix
