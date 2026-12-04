"""Text cleaning shared by the automatic rule and the features.

The functions are deliberately small and deterministic: Unicode NFKD folding, removal of
bounded TeX control words, lower-casing and tokenisation on letters/digits. They are the
single place where cleaning is defined, so the rule, the features and the analysis all
see the same normalised text.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable

ARXIV_ID = r"(\d{4}\.\d{4,5}|[a-z][a-z.-]+/\d{7})"
_ARXIV_IN_TEXT = re.compile(r"(?:arxiv\.org/(?:abs|pdf)/|arxiv:\s*)" + ARXIV_ID, re.IGNORECASE)
_ARXIV_DOI = re.compile(r"10\.48550/arxiv\." + ARXIV_ID, re.IGNORECASE)


def normalize(value: Any) -> str:
    """Fold accents, drop TeX control words and punctuation, lower-case, collapse spaces."""
    text = unicodedata.normalize("NFKD", str(value or "")).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"\\[a-zA-Z]+", " ", text)
    return " ".join(re.findall(r"[^\W_]+", text, flags=re.UNICODE))


def tokens(value: Any) -> set[str]:
    """Set of normalised word tokens."""
    return set(normalize(value).split())


def author_surnames(value: Any) -> set[str]:
    """Surname (last normalised token) of every author.

    Accepts a list of names or a BibTeX ``A and B`` / ``A; B`` string.
    """
    if not value:
        return set()
    if isinstance(value, str):
        value = re.split(r"\s+and\s+|;", value)
    names = (normalize(name) for name in value)
    return {name.split()[-1] for name in names if name}


def first_surname(value: Any) -> str | None:
    """Surname of the first author, or ``None``."""
    if not value:
        return None
    if isinstance(value, str):
        value = re.split(r"\s+and\s+|;", value)
    for name in value:
        norm = normalize(name)
        if norm:
            return norm.split()[-1]
    return None


def year_of(value: Any) -> int | None:
    """Year from an integer or an ISO-like date string (``2021``, ``2021-05-03``)."""
    match = re.match(r"^(\d{4})(?:\D|$)", str(value or "").strip())
    return int(match[1]) if match else None


def jaccard(left: set, right: set) -> float:
    """Jaccard similarity; 0 when either side is empty."""
    return len(left & right) / len(left | right) if left and right else 0.0


def arxiv_ids_in(values: Iterable[Any]) -> set[str]:
    """arXiv identifiers written as an arxiv.org URL, ``arXiv:`` prefix or arXiv DOI."""
    found: set[str] = set()
    for value in values:
        text = str(value or "")
        found.update(m.lower() for m in _ARXIV_IN_TEXT.findall(text))
        found.update(m.lower() for m in _ARXIV_DOI.findall(text))
    return found
