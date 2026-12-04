"""Small value types shared by every M3 stage."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

EntryId = tuple[str, str]  # (arxiv_id, citation_key)


class Source(str, Enum):
    """Who produced a label."""

    MANUAL = "manual"
    AUTO = "auto"


class Status(str, Enum):
    """Outcome of labelling one BibTeX entry.

    ``MATCHED`` is the only status that yields a ground-truth pair. Following the
    instructor's Q&A (M3 sheet, row 4), entries without a true reference are not valid
    MRR@5 samples; they still give all-negative rows for training when a human
    confirmed them (``NO_MATCH``).
    """

    MATCHED = "matched"  # one reference of the same publication is the answer
    NO_MATCH = "no_match"  # a human checked every candidate and none matches
    HEURISTIC_NO_MATCH = "heuristic_no_match"  # the automatic rule found nothing
    UNRESOLVED = "unresolved"  # undecided / not enough information


class Partition(str, Enum):
    TRAIN = "train"
    VALID = "valid"
    TEST = "test"


@dataclass(frozen=True)
class Label:
    """Label of one BibTeX entry with its provenance."""

    arxiv_id: str
    citation_key: str
    source: Source
    status: Status
    ref_arxiv_id: str | None  # set if and only if status is MATCHED
    provenance: str  # reviewer name (manual) or rule name (auto)
    evidence: str = ""
    rule_version: str | None = None  # automatic rule version; None for manual labels

    def __post_init__(self) -> None:
        if (self.status is Status.MATCHED) != bool(self.ref_arxiv_id):
            raise ValueError(f"{self.key}: ref_arxiv_id must be set exactly for matched labels")

    @property
    def key(self) -> EntryId:
        return (self.arxiv_id, self.citation_key)

    @property
    def is_match(self) -> bool:
        return self.status is Status.MATCHED
