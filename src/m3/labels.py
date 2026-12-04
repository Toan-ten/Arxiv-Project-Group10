"""Human review sheets, automatic labels and matched-pair quota reports."""
from __future__ import annotations

import csv
import warnings
from collections import Counter
from pathlib import Path
from typing import Iterable

from src.m3.data import Corpus, Publication
from src.m3.rules import RULE_VERSION, match_entry
from src.m3.types import EntryId, Label, Source, Status

MANUAL_FIELDS = ("arxiv_id", "citation_key", "groundtruth_arxiv_id", "reviewer",
                 "evidence", "input_fingerprint")


class ManualLabelError(ValueError):
    """All problems found while validating human review sheets."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = list(problems)
        super().__init__("Invalid manual labels:\n" + "\n".join(self.problems))


def read_manual_sheet(path: str | Path, corpus: Corpus, *,
                      allow_stale: bool = False) -> dict[EntryId, Label]:
    """Validate a complete CSV sheet; warn about explicitly allowed stale rows."""
    problems: list[str] = []
    stale: list[str] = []
    labels: dict[EntryId, Label] = {}
    seen: set[EntryId] = set()
    present: set[str] = set()
    stamps: dict[tuple[str, str], bool] = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        missing = set(MANUAL_FIELDS) - set(reader.fieldnames or ())
        if missing:
            problems.append(f"{path}: missing columns {sorted(missing)}")
        for line, row in enumerate(reader, start=2):
            aid, key = ((row.get(k) or "").strip()
                        for k in ("arxiv_id", "citation_key"))
            identity = (aid, key)
            context = f"{path}:{line} {identity}"
            if identity in seen:
                problems.append(f"{context}: duplicate row")
            seen.add(identity)
            present.add(aid)
            if None in row:
                problems.append(f"{context}: extra CSV fields")
            publication = corpus.publications.get(aid)
            truth = (row.get("groundtruth_arxiv_id") or "").strip()
            reviewer = (row.get("reviewer") or "").strip()
            if truth not in ("", "UNRESOLVED") and not reviewer:
                problems.append(f"{context}: missing reviewer on decided row")
            if publication is None:
                problems.append(f"{context}: unknown publication")
                continue
            if key not in {e["citation_key"] for e in publication.entries}:
                problems.append(f"{context}: unknown entry")
            stamp = (row.get("input_fingerprint") or "").strip()
            if (aid, stamp) not in stamps:
                stamps[(aid, stamp)] = publication.accepts_stamp(stamp)
            if not stamps[(aid, stamp)]:
                message = f"{context}: stale input_fingerprint"
                (stale if allow_stale else problems).append(message)
            if truth in ("", "UNRESOLVED"):
                status, reference = Status.UNRESOLVED, None
            elif truth == "NO_MATCH":
                status, reference = Status.NO_MATCH, None
            elif truth in publication.reference_ids:
                status, reference = Status.MATCHED, truth
            else:
                problems.append(f"{context}: answer not among same publication "
                                f"references: {truth}")
                continue
            labels[identity] = Label(aid, key, Source.MANUAL, status, reference,
                                     reviewer, row.get("evidence") or "")
    for aid in sorted(present & corpus.publications.keys()):
        for entry in corpus.publications[aid].entries:
            if (aid, entry["citation_key"]) not in seen:
                problems.append(f"{path}: missing entry {(aid, entry['citation_key'])}")
    if stale:
        warnings.warn("Allowed stale manual labels:\n" + "\n".join(stale),
                      UserWarning, stacklevel=2)
    if problems:
        raise ManualLabelError(problems)
    return labels


def read_manual_sheets(paths: Iterable[str | Path], corpus: Corpus) -> dict[EntryId, Label]:
    """Union complete sheets, collecting validation and cross-file duplicates."""
    labels: dict[EntryId, Label] = {}
    problems: list[str] = []
    for path in sorted(paths, key=str):
        try:
            incoming = read_manual_sheet(path, corpus)
        except ManualLabelError as error:
            problems.extend(error.problems)
            continue
        for key in sorted(incoming):
            if key in labels:
                problems.append(f"{path}: duplicate row across files: {key}")
            labels[key] = incoming[key]
    if problems:
        raise ManualLabelError(problems)
    return labels


def label_drift(paths: Iterable[str | Path], corpus: Corpus) -> dict:
    """Classify every sheet row against the current corpus, without raising.

    Used when a new data snapshot arrives: ``valid`` rows keep their decision as is;
    ``orphan_entry`` rows name a citation key that no longer exists; ``answer_gone``
    rows point to a reference ID that left the candidate set; ``review`` rows belong
    to a publication whose entries or candidate IDs changed and must be re-checked.
    """
    rows_out: list[dict] = []
    counts: Counter = Counter()
    for path in sorted(paths, key=str):
        with Path(path).open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                aid = (row.get("arxiv_id") or "").strip()
                key = (row.get("citation_key") or "").strip()
                truth = (row.get("groundtruth_arxiv_id") or "").strip()
                pub = corpus.publications.get(aid)
                if pub is None:
                    state = "unknown_publication"
                elif key not in {e["citation_key"] for e in pub.entries}:
                    state = "orphan_entry"
                elif truth not in ("", "NO_MATCH", "UNRESOLVED") and truth not in pub.reference_ids:
                    state = "answer_gone"
                elif pub.accepts_stamp((row.get("input_fingerprint") or "").strip()):
                    state = "valid"
                else:
                    state = "review"
                counts[state] += 1
                if state != "valid":
                    rows_out.append({"sheet": str(path), "arxiv_id": aid, "citation_key": key,
                                     "groundtruth_arxiv_id": truth, "state": state})
    return {"counts": dict(sorted(counts.items())), "rows": rows_out}


def write_manual_template(path: str | Path, publications: Iterable[Publication]) -> None:
    """Create an empty complete review sheet without overwriting any existing file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=MANUAL_FIELDS)
        writer.writeheader()
        for pub in sorted(publications, key=lambda p: p.arxiv_id):
            stamp = pub.label_fingerprint()
            for entry in sorted(pub.entries, key=lambda e: e["citation_key"]):
                writer.writerow({"arxiv_id": pub.arxiv_id,
                                 "citation_key": entry["citation_key"],
                                 "input_fingerprint": stamp})


def auto_labels(publication: Publication) -> dict[EntryId, Label]:
    """Label every entry using the fixed rule, retaining abstention provenance."""
    labels: dict[EntryId, Label] = {}
    for entry in sorted(publication.entries, key=lambda e: e["citation_key"]):
        match = match_entry(entry, publication.references)
        status = (Status.MATCHED if match.ref_arxiv_id else Status.UNRESOLVED
                  if match.rule == "no_title" else Status.HEURISTIC_NO_MATCH)
        label = Label(publication.arxiv_id, entry["citation_key"], Source.AUTO,
                      status, match.ref_arxiv_id, match.rule, rule_version=RULE_VERSION)
        labels[label.key] = label
    return labels


def quota_report(manual: dict[EntryId, Label], corpus: Corpus, *,
                 min_publications: int = 5, min_pairs: int = 20,
                 min_member_pairs: int = 100) -> dict:
    """Count human matched pairs; short manual papers remain valid training labels."""
    counts: dict[str, Counter] = {}
    for label in manual.values():
        if label.source is Source.MANUAL:
            counts.setdefault(label.arxiv_id, Counter())[label.status.value] += 1
    members: dict[str, dict] = {}
    for member in sorted(corpus.members):
        publications = []
        for pub in corpus.of_member(member):
            if pub.arxiv_id not in counts:
                continue
            count = counts[pub.arxiv_id]
            publications.append({
                "arxiv_id": pub.arxiv_id, "entries": len(pub.entries),
                "matched": count[Status.MATCHED.value],
                "no_match": count[Status.NO_MATCH.value],
                "unresolved": count[Status.UNRESOLVED.value],
                "qualifies": count[Status.MATCHED.value] >= min_pairs,
            })
        qualifying = sum(p["qualifies"] for p in publications)
        matched = sum(p["matched"] for p in publications)
        members[member] = {
            "publications": publications, "manual_publications": len(publications),
            "qualifying_publications": qualifying,
            **{key: sum(p[key] for p in publications)
               for key in ("entries", "matched", "no_match", "unresolved")},
            "passes": qualifying >= min_publications and matched >= min_member_pairs,
        }
    totals = {key: sum(m[key] for m in members.values())
              for key in ("manual_publications", "qualifying_publications", "entries",
                          "matched", "no_match", "unresolved")}
    return {
        "requirement": (f"Per member: at least {min_publications} manual publications with "
                        f"at least {min_pairs} matched pairs each, and at least "
                        f"{min_member_pairs} matched pairs in total."),
        "criteria": {"min_publications": min_publications, "min_pairs": min_pairs,
                     "min_member_pairs": min_member_pairs},
        "members": members,
        "group": {**totals, "members": len(members),
                  "passes": bool(members) and all(m["passes"] for m in members.values())},
    }
