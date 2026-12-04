"""Group corpus: the BibTeX entries and arXiv-keyed references of every publication.

``load_corpus`` reads the ``references`` and ``bibtex`` tables of each configured member,
checks that every row belongs to that member's assigned ID range and that identities are
unique, and groups the rows per publication. Rows stay plain dictionaries with the
published column names, so the fingerprints below match the label sheets written by the
earlier per-member runner.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import pyarrow.parquet as pq

from src.id_ranges import iter_assigned_ids, load_config
from src.m3.config import ASSIGNED_POSITIONS, RunConfig

ENTRY_KEY = "citation_key"
REFERENCE_KEY = "ref_arxiv_id"


@dataclass(frozen=True)
class Publication:
    """One citing publication: its BibTeX entries (rows) and arXiv-keyed references (columns)."""

    arxiv_id: str
    member: str
    entries: tuple[dict, ...]
    references: tuple[dict, ...]

    @property
    def eligible(self) -> bool:
        """A publication can be matched only when it has entries and arXiv references."""
        return bool(self.entries) and bool(self.references)

    @property
    def reference_ids(self) -> tuple[str, ...]:
        return tuple(r[REFERENCE_KEY] for r in self.references)

    def entry(self, citation_key: str) -> dict:
        for row in self.entries:
            if row[ENTRY_KEY] == citation_key:
                return row
        raise KeyError((self.arxiv_id, citation_key))

    def fingerprint(self) -> str:
        """Order-independent hash of this publication's rows.

        A manual label stays valid while this value is unchanged; it equals
        ``publication_fingerprint`` of the former per-member runner.
        """
        digest = hashlib.sha256()
        for name, rows in (("references", self.references), ("bibtex", self.entries)):
            digest.update(name.encode())
            for line in sorted(json.dumps(row, sort_keys=True, ensure_ascii=False, default=str)
                               for row in rows):
                digest.update(line.encode())
                digest.update(b"\n")
        return digest.hexdigest()

    def label_fingerprint(self) -> str:
        """Hash of what a manual label decides over: every BibTeX row and the reference IDs.

        Reference metadata (title, authors, dates) comes from Semantic Scholar and drifts
        between crawls, e.g. author names re-spelled, without changing which arXiv
        paper a reference is. A label names a reference by ``ref_arxiv_id`` only, so it
        stays valid while the entries and the set of candidate IDs are unchanged.
        """
        digest = hashlib.sha256(b"label-v2\n")
        for line in sorted(json.dumps(row, sort_keys=True, ensure_ascii=False, default=str)
                           for row in self.entries):
            digest.update(line.encode())
            digest.update(b"\n")
        digest.update(b"references\n")
        for ref_id in sorted(self.reference_ids):
            digest.update(ref_id.encode())
            digest.update(b"\n")
        return digest.hexdigest()

    def accepts_stamp(self, stamp: str) -> bool:
        """True when a sheet stamp matches the current label or full-row fingerprint."""
        return stamp in (self.label_fingerprint(), self.fingerprint())


@dataclass(frozen=True)
class MemberInputs:
    """Provenance of one member's input tables."""

    member: str
    assigned_positions: int
    files_sha256: str  # hash over the parquet files (layout dependent)
    content_sha256: str  # hash over grouped rows (layout independent)
    rows: dict[str, int]
    skipped: dict[str, int]  # rows that cannot take part in matching (e.g. empty citation_key)


@dataclass(frozen=True)
class Corpus:
    """All publications of the configured members, keyed by arXiv ID."""

    publications: dict[str, Publication]
    members: dict[str, MemberInputs]

    def of_member(self, member: str, *, eligible_only: bool = False) -> list[Publication]:
        pubs = [p for p in self.publications.values() if p.member == member]
        if eligible_only:
            pubs = [p for p in pubs if p.eligible]
        return sorted(pubs, key=lambda p: p.arxiv_id)

    def fingerprint(self) -> str:
        """Hash of every member's content hash; identifies the snapshot logically."""
        digest = hashlib.sha256()
        for member in sorted(self.members):
            digest.update(f"{member}:{self.members[member].content_sha256}\n".encode())
        return digest.hexdigest()


def parquet_files(path: Path) -> list[Path]:
    """Shards of a table given as one file or a directory (recursively)."""
    path = Path(path)
    if path.is_file():
        return [path]
    files = sorted(path.rglob("*.parquet"))
    if not files:
        raise FileNotFoundError(f"No parquet shards under {path}")
    return files


def read_rows(path: Path, columns: Iterable[str] | None = None) -> list[dict]:
    """All rows of a table as dictionaries (shards in sorted path order)."""
    rows: list[dict] = []
    for file in parquet_files(path):
        rows.extend(pq.read_table(file, columns=list(columns) if columns else None).to_pylist())
    return rows


def files_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    base = Path(path)
    for file in parquet_files(base):
        name = file.name if base.is_file() else file.relative_to(base).as_posix()
        digest.update(name.encode())
        digest.update(hashlib.sha256(file.read_bytes()).hexdigest().encode())
    return digest.hexdigest()


def member_scopes(id_ranges: Path | None = None) -> dict[str, set[str]]:
    """Assigned arXiv IDs per member from ``config/group10_id_ranges.json``."""
    config = load_config(id_ranges) if id_ranges else load_config()
    scopes: dict[str, set[str]] = {}
    for member, arxiv_id in iter_assigned_ids(config):
        scopes.setdefault(member, set()).add(arxiv_id)
    return scopes


def _group(rows: list[dict], key: str, scope: set[str], table: str,
           skipped: dict[str, int]) -> dict[str, list[dict]]:
    """Group rows per publication; rows without ``key`` cannot be matched and are counted."""
    groups: dict[str, list[dict]] = {}
    seen: set[tuple[str, str]] = set()
    for row in rows:
        aid, value = row["arxiv_id"], row.get(key)
        if aid not in scope:
            raise ValueError(f"{table}: publication {aid} is outside the member's assigned range")
        if value in (None, ""):
            skipped[f"{table}_without_{key}"] = skipped.get(f"{table}_without_{key}", 0) + 1
            continue
        if (aid, value) in seen:
            raise ValueError(f"{table}: duplicate identity {(aid, value)}")
        seen.add((aid, value))
        groups.setdefault(aid, []).append(row)
    for group in groups.values():
        group.sort(key=lambda r: r[key])
    return groups


def load_corpus(config: RunConfig, id_ranges: Path | None = None) -> Corpus:
    """Read every member's ``references`` and ``bibtex`` tables into one corpus."""
    scopes = member_scopes(id_ranges)
    publications: dict[str, Publication] = {}
    members: dict[str, MemberInputs] = {}
    for member, source in sorted(config.members.items()):
        if member not in scopes:
            raise ValueError(f"Unknown member {member}")
        skipped: dict[str, int] = {}
        refs = _group(read_rows(source.references), REFERENCE_KEY, scopes[member], "references", skipped)
        bib = _group(read_rows(source.bibtex), ENTRY_KEY, scopes[member], "bibtex", skipped)
        content = hashlib.sha256()
        for aid in sorted(set(refs) | set(bib)):
            pub = Publication(aid, member, tuple(bib.get(aid, ())), tuple(refs.get(aid, ())))
            publications[aid] = pub
            content.update(aid.encode())
            content.update(pub.fingerprint().encode())
        members[member] = MemberInputs(
            member=member,
            assigned_positions=len(scopes[member]) or ASSIGNED_POSITIONS,
            files_sha256=hashlib.sha256(
                (files_sha256(source.references) + files_sha256(source.bibtex)).encode()
            ).hexdigest(),
            content_sha256=content.hexdigest(),
            rows={"references": sum(map(len, refs.values())), "bibtex": sum(map(len, bib.values()))},
            skipped=skipped,
        )
    return Corpus(publications, members)
