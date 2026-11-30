"""Publication-scoped supervised matching with explicit label provenance."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import platform
import random
import re
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import sklearn
from rapidfuzz.fuzz import ratio
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

RULE_VERSION = "auto-v1"
AUTO_THRESHOLDS = {"title_ratio": 0.96, "title_margin": 0.08, "author_jaccard": 0.5}

FEATURES = (
    "title_exact",
    "title_jaccard",
    "title_ratio",
    "author_jaccard",
    "year_exact",
    "year_near",
    "title_missing",
    "authors_missing",
    "year_missing",
)


POOLS_SCHEMA = "m3-pools-v1"
UNRESOLVED = "UNRESOLVED"
LABEL_FIELDS = ["arxiv_id", "citation_key", "groundtruth_arxiv_id", "reviewer", "evidence", "input_fingerprint"]


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_pools(pools_path: Path, member_id: str | None, eligible: list[str], bib: dict) -> dict:
    """Read the frozen manual/automatic publication sets of one member from ``pools.json``.

    Manual publications are kept by ``arxiv_id``: if one is no longer eligible (missing
    BibTeX/references or fewer than 20 entries) the run stops and lists it, so labels are
    never silently moved to another paper. Automatic publications that dropped out are
    replaced by ``automatic_reserve`` in file order, and each replacement is recorded.
    """
    data = json.loads(Path(pools_path).read_text(encoding="utf-8"))
    if data.get("schema") != POOLS_SCHEMA:
        raise ValueError(f"Unsupported pools schema {data.get('schema')!r}; expected {POOLS_SCHEMA}")
    member_key = str(member_id or "24120260")
    if member_key not in data.get("members", {}):
        raise ValueError(f"Member {member_key} is not in {pools_path}")
    member = data["members"][member_key]
    eligible_set = set(eligible)
    manual = [m["arxiv_id"] for m in member["manual"]]
    lost_manual = [a for a in manual if a not in eligible_set or len(bib.get(a, [])) < 20]
    if lost_manual:
        raise ValueError(
            "Manual publications from pools.json are no longer eligible in this snapshot: "
            + ", ".join(lost_manual) + "; record a decision (M3-V2-12) before rerunning"
        )
    required = int(member["automatic_required"])
    automatic = [a for a in member["automatic"] if a in eligible_set]
    dropped = [a for a in member["automatic"] if a not in eligible_set]
    replacements = []
    for aid in member.get("automatic_reserve", []):
        if len(automatic) >= required:
            break
        if aid in eligible_set and aid not in automatic and aid not in manual:
            automatic.append(aid)
            replacements.append(aid)
    if len(automatic) < required:
        raise ValueError(
            f"Only {len(automatic)} automatic publications remain for {required} required; "
            f"dropped: {', '.join(dropped)}"
        )
    if len(manual) < 5 or len(set(manual) | set(automatic)) != len(manual) + len(automatic):
        raise ValueError("pools.json must hold 5 manual publications disjoint from automatic ones")
    return {
        "path": str(pools_path),
        "sha256": _sha256_file(pools_path),
        "member_id": member_key,
        "manual": manual,
        "automatic": automatic,
        "automatic_required": required,
        "automatic_dropped": dropped,
        "automatic_replacements": replacements,
    }


def publication_fingerprint(refs: dict, bib: dict, aid: str) -> str:
    """Fingerprint of one publication's BibTeX entries and references, independent of shard
    layout. A manual label stays valid while this value is unchanged."""
    digest = hashlib.sha256()
    for name, groups in (("references", refs), ("bibtex", bib)):
        digest.update(name.encode())
        for line in sorted(json.dumps(row, sort_keys=True, ensure_ascii=False, default=str)
                           for row in groups.get(aid, [])):
            digest.update(line.encode())
            digest.update(b"\n")
    return digest.hexdigest()


def content_fingerprint(refs: dict, bib: dict) -> str:
    """Order-independent fingerprint of all grouped rows of a member."""
    digest = hashlib.sha256()
    for aid in sorted(set(refs) | set(bib)):
        digest.update(aid.encode())
        digest.update(publication_fingerprint(refs, bib, aid).encode())
    return digest.hexdigest()


def _check_run_manifest(path: Path, manifest: dict) -> None:
    """Pin pools and split of an experiment; a later step with other pools must stop."""
    if path.is_file():
        stored = json.loads(path.read_text(encoding="utf-8"))
        for key in ("member_id", "pools_sha256", "manual_pool", "auto_pool", "partition"):
            if stored.get(key) != manifest.get(key):
                raise ValueError(
                    f"run_manifest.json differs on {key!r}: this experiment was prepared with "
                    "other pools or split. Use a new --experiment-id."
                )
        return
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_review_template(review: Path, manual_pool: list[str], bib: dict, refs: dict) -> None:
    """Write the empty review sheet once; never overwrite a sheet that exists."""
    review.mkdir(exist_ok=True)
    expected = [(a, b["citation_key"]) for a in manual_pool for b in bib[a]]
    stamps = {a: publication_fingerprint(refs, bib, a) for a in manual_pool}
    sheet = review / "labels.csv"
    if sheet.is_file():
        with sheet.open(encoding="utf-8", newline="") as f:
            present = [(r["arxiv_id"], r["citation_key"]) for r in csv.DictReader(f)]
        if sorted(present) != sorted(expected):
            raise ValueError(
                f"{sheet} exists with other entries; it is kept. Use a new --experiment-id."
            )
    else:
        with sheet.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=LABEL_FIELDS)
            writer.writeheader()
            writer.writerows(
                {"arxiv_id": a, "citation_key": k, "input_fingerprint": stamps[a]} for a, k in expected
            )
    source = review / "source.json"
    payload = json.dumps(
        {a: {"entries": bib[a], "references": refs[a]} for a in manual_pool},
        ensure_ascii=False, indent=2,
    )
    if not source.is_file():
        source.write_text(payload, encoding="utf-8")
    elif source.read_text(encoding="utf-8") != payload:
        raise ValueError(f"{source} differs from the current snapshot; use a new --experiment-id.")


def read_manual_labels(manual_path: Path, manual_pool: list[str], bib: dict, refs: dict) -> dict:
    """Load a completed review sheet; every entry of the manual pool needs a decision."""
    manual_rows: dict = {}
    unresolved = []
    with Path(manual_path).open(encoding="utf-8", newline="") as f:
        records = list(csv.DictReader(f))
    for row in records:
        identity = (row["arxiv_id"], row["citation_key"])
        if identity in manual_rows or identity in unresolved:
            raise ValueError(f"Duplicate manual row: {identity}")
        truth = (row.get("groundtruth_arxiv_id") or "").strip()
        if truth == UNRESOLVED:
            unresolved.append(identity)
            continue
        if not (row.get("reviewer") or "").strip() or not (row.get("evidence") or "").strip():
            raise ValueError("Manual labels require reviewer and evidence")
        if not truth:
            raise ValueError("Use explicit NO_MATCH for a reviewed negative entry")
        stamp = (row.get("input_fingerprint") or "").strip()
        if identity[0] in bib and stamp and stamp != publication_fingerprint(refs, bib, identity[0]):
            raise ValueError(
                f"Label {identity} was made on another snapshot ({stamp[:12]}); "
                "reconcile labels first (docs/m3_data_contract.md, section 4)"
            )
        if identity[0] not in manual_pool or identity[1] not in {b["citation_key"] for b in bib[identity[0]]}:
            raise ValueError(f"Unexpected manual entry {identity}")
        if truth != "NO_MATCH" and truth not in {r["ref_arxiv_id"] for r in refs[identity[0]]}:
            raise ValueError(f"Manual truth outside publication candidate space: {identity} -> {truth}")
        manual_rows[identity] = None if truth == "NO_MATCH" else truth
    if unresolved:
        raise ValueError(f"{len(unresolved)} manual entries are still {UNRESOLVED}; decide them before training")
    expected = {(a, b["citation_key"]) for a in manual_pool for b in bib[a]}
    if set(manual_rows) != expected:
        missing = len(expected - set(manual_rows))
        raise ValueError(f"Complete the entire five-publication review package ({missing} entries missing)")
    return manual_rows


def normalize(value: Any) -> str:
    """Normalize Unicode text and bounded TeX formatting for lexical comparison."""
    text = unicodedata.normalize("NFKD", str(value or "")).casefold()
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"\\[a-zA-Z]+", " ", text)
    return " ".join(re.findall(r"[^\W_]+", text, flags=re.UNICODE))


def _authors(value: Any) -> set[str]:
    if not value:
        return set()
    if isinstance(value, str):
        value = re.split(r"\s+and\s+|;", value)
    return {normalize(x).split()[-1] for x in value if normalize(x)}


def _jaccard(left: set, right: set) -> float:
    return len(left & right) / len(left | right) if left and right else 0.0


def _year(value: Any) -> int | None:
    match = re.match(r"^(\d{4})(?:\D|$)", str(value or ""))
    return int(match[1]) if match else None


def features(entry: dict, ref: dict) -> list[float]:
    """Compute pair features without labels, citation IDs, or publication IDs."""
    a, b = normalize(entry.get("title")), normalize(ref.get("ref_title"))
    aa, ab = _authors(entry.get("authors")), _authors(ref.get("ref_authors"))
    ya, yb = _year(entry.get("year")), _year(ref.get("ref_submission_date"))
    return [
        float(bool(a and b) and a == b),
        _jaccard(set(a.split()), set(b.split())),
        ratio(a, b) / 100 if a and b else 0.0,
        _jaccard(aa, ab),
        float(ya is not None and yb is not None and ya == yb),
        float(ya is not None and yb is not None and abs(ya - yb) <= 1),
        float(not a or not b),
        float(not aa or not ab),
        float(ya is None or yb is None),
    ]


def automatic_label(entry: dict, refs: list[dict]) -> tuple[str | None, str]:
    """Assign weak labels using identifiers or unique conservative title rules."""
    url = str(entry.get("url") or "")
    identifiers = set(
        re.findall(
            r"(?:arxiv\.org/(?:abs|pdf)/|arxiv:)(\d{4}\.\d{4,5}|[a-z-]+/\d{7})",
            url,
            re.IGNORECASE,
        )
    )
    found = [r["ref_arxiv_id"] for r in refs if r["ref_arxiv_id"] in identifiers]
    if len(set(found)) == 1:
        return found[0], "arxiv_url"
    title = normalize(entry.get("title"))
    exact = [
        r["ref_arxiv_id"]
        for r in refs
        if title and title == normalize(r.get("ref_title"))
    ]
    if len(exact) == 1:
        return exact[0], "unique_title_exact"
    scores = sorted(
        [
            (
                ratio(title, normalize(r.get("ref_title"))) / 100
                if title and r.get("ref_title")
                else 0.0,
                r,
            )
            for r in refs
        ],
        key=lambda x: (-x[0], x[1]["ref_arxiv_id"]),
    )
    if scores:
        top, ref = scores[0]
        margin = top - (scores[1][0] if len(scores) > 1 else 0.0)
        author = _jaccard(
            _authors(entry.get("authors")), _authors(ref.get("ref_authors"))
        )
        if top >= 0.96 and margin >= 0.08 and author >= 0.5:
            return ref["ref_arxiv_id"], "title_author_rule"
    return None, "no_rule_match"


def reciprocal_rank(candidates: list[str], truth: str | None) -> float:
    """Score every labeled entry; a null truth contributes zero to MRR@5."""
    if truth is None or truth not in candidates[:5]:
        return 0.0
    return 1.0 / (candidates[:5].index(truth) + 1)


def _read(path: Path) -> list[dict]:
    if path.is_dir():
        paths = sorted(path.glob("*.parquet"))
        if not paths:
            raise ValueError(f"No shards: {path}")
        return [row for p in paths for row in pq.read_table(p).to_pylist()]
    return pq.read_table(path).to_pylist()


def _member_scope_ids(member_id: str | None = None, config_path=None) -> set[str]:
    """Return the set of in-scope arxiv IDs for a member from config/group10_id_ranges.json."""
    if member_id is None:
        member_id = "24120260"
    if config_path is None:
        config_path = Path("config/group10_id_ranges.json")
    cp = Path(config_path)
    if not cp.is_file():
        repo_root = Path(__file__).resolve().parents[2]
        alt = repo_root / "config" / "group10_id_ranges.json"
        if alt.is_file():
            cp = alt
        else:
            raise FileNotFoundError(f"Member config not found: {config_path}")
    data = json.loads(cp.read_text(encoding="utf-8"))
    for member in data.get("members", []):
        if member.get("mssv") == str(member_id):
            yy, mm = member["start_month"].split("-")
            start = int(member["start_id"])
            end = int(member["end_id"])
            return {f"{yy[2:]}{mm}.{i:05d}" for i in range(start, end + 1)}
    raise ValueError(f"Unknown member_id: {member_id}")


def _group(rows: list[dict], key: str, scope: set[str] | None = None) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = defaultdict(list)
    seen = set()
    if scope is None:
        scope = _member_scope_ids("24120260")
    for row in rows:
        aid = row["arxiv_id"]
        if aid not in scope:
            raise ValueError(f"Out-of-scope publication: {aid}")
        identity = (aid, row[key])
        if identity in seen:
            raise ValueError(f"Duplicate identity: {identity}")
        seen.add(identity)
        groups[aid].append(row)
    for rows_for_paper in groups.values():
        rows_for_paper.sort(key=lambda row: row[key])
    return dict(groups)


def prediction_schema() -> pa.Schema:
    """Return the nine-column official prediction schema."""
    return pa.schema(
        [
            pa.field("arxiv_id", pa.string(), nullable=False),
            pa.field(
                "partition", pa.dictionary(pa.int32(), pa.string()), nullable=False
            ),
            pa.field("citation_key", pa.string(), nullable=False),
            pa.field("groundtruth_arxiv_id", pa.string()),
            *[pa.field(f"cand_{i}", pa.string()) for i in range(1, 6)],
        ]
    )


def _member_config(member_id, config_path=None):
    """Return (seed, assigned_publications) for a member from config/group10_id_ranges.json."""
    if member_id is None:
        return 24120260, 5000
    import json
    from pathlib import Path
    if config_path is None:
        config_path = Path("config/group10_id_ranges.json")
    cp = Path(config_path)
    if not cp.is_file():
        repo_root = Path(__file__).resolve().parents[2]
        alt = repo_root / "config" / "group10_id_ranges.json"
        if alt.is_file():
            cp = alt
        else:
            raise FileNotFoundError(f"Member config not found: {config_path}")
    data = json.loads(cp.read_text(encoding="utf-8"))
    for member in data.get("members", []):
        if member.get("mssv") == str(member_id):
            start = int(member["start_id"])
            end = int(member["end_id"])
            return int(member_id), max(1, end - start + 1)
    raise ValueError(f"Unknown member_id: {member_id}")


def _input_fingerprint(references, bibtex):
    """Compute a stable fingerprint of the input tables."""
    import hashlib
    from pathlib import Path
    digest = hashlib.sha256()
    for path in (references, bibtex):
        p = Path(path)
        if p.is_dir():
            for name in sorted(p.rglob("*.parquet")):
                digest.update(name.relative_to(p).as_posix().encode())
                digest.update(hashlib.sha256(name.read_bytes()).hexdigest().encode())
        elif p.is_file():
            digest.update(p.name.encode())
            digest.update(hashlib.sha256(p.read_bytes()).hexdigest().encode())
    return digest.hexdigest()


def audit_auto_vs_manual(manual_pool, bib, refs, manual_rows):
    """Cross-check automatic labels against manual labels for the reserved publications.

    Returns a report dict with per-rule agreement counts and entry-level detail.
    """
    from collections import defaultdict

    per_rule: dict = defaultdict(lambda: {"total": 0, "agree": 0, "disagree": 0})
    entries = []
    for aid in manual_pool:
        for entry in bib[aid]:
            identity = (aid, entry["citation_key"])
            auto_truth, auto_rule = automatic_label(entry, refs[aid])
            manual_truth = manual_rows.get(identity)
            agree = auto_truth == manual_truth
            if not entry.get("title") or not refs[aid]:
                status = "unresolved"
            elif auto_truth is None:
                status = "heuristic_no_match"
            else:
                status = "matched"
            per_rule[auto_rule]["total"] += 1
            if agree:
                per_rule[auto_rule]["agree"] += 1
            else:
                per_rule[auto_rule]["disagree"] += 1
            entries.append(
                {
                    "arxiv_id": aid,
                    "citation_key": entry["citation_key"],
                    "auto_truth": auto_truth,
                    "auto_rule": auto_rule,
                    "manual_truth": manual_truth,
                    "agree": agree,
                    "label_status": status,
                }
            )
    total = len(entries)
    agrees = sum(1 for e in entries if e["agree"])
    return {
        "rule_version": RULE_VERSION,
        "thresholds": AUTO_THRESHOLDS,
        "entries": total,
        "agreements": agrees,
        "agreement_rate": (agrees / total) if total else 0.0,
        "per_rule": {k: dict(v) for k, v in per_rule.items()},
        "entries_detail": entries,
    }


def validate_predictions(refs, bib, predictions, pools, output, experiment_id, member_id, input_fp, receipts):
    """Validate predictions against the official schema and write validation_report.json."""
    import hashlib

    expected_columns = ["arxiv_id", "partition", "citation_key", "groundtruth_arxiv_id",
                        "cand_1", "cand_2", "cand_3", "cand_4", "cand_5"]
    errors = []
    # Schema check
    schema_ok = True
    try:
        import pyarrow as pa
        # predictions is a list of dicts
        if predictions:
            keys = list(predictions[0].keys())
            if keys != expected_columns:
                schema_ok = False
                errors.append({"check": "schema_columns", "expected": expected_columns, "actual": keys})
    except Exception as exc:
        schema_ok = False
        errors.append({"check": "schema", "error": str(exc)})

    # (arxiv_id, citation_key) uniqueness
    identities = [(r["arxiv_id"], r["citation_key"]) for r in predictions]
    unique_ok = len(identities) == len(set(identities))
    if not unique_ok:
        errors.append({"check": "unique_identity", "total": len(identities), "unique": len(set(identities))})

    # Each identity present in bibtex of same publication
    bib_keys = {(r["arxiv_id"], r["citation_key"]) for r in bib_rows_flat(bib)}
    in_bib_ok = all(ident in bib_keys for ident in identities)
    if not in_bib_ok:
        missing = [ident for ident in identities if ident not in bib_keys]
        errors.append({"check": "identity_in_bibtex", "missing_count": len(missing), "sample": missing[:5]})

    # Candidates/answer belong to references of same publication, no duplicates
    cand_ok = True
    for row in predictions:
        legal = {r["ref_arxiv_id"] for r in refs[row["arxiv_id"]]}
        ranked = [row[f"cand_{i}"] for i in range(1, 6) if row[f"cand_{i}"] is not None]
        if len(ranked) != len(set(ranked)):
            cand_ok = False
            errors.append({"check": "duplicate_candidates", "identity": (row["arxiv_id"], row["citation_key"])})
            break
        if not set(ranked) <= legal:
            cand_ok = False
            errors.append({"check": "candidate_outside_publication", "identity": (row["arxiv_id"], row["citation_key"])})
            break
        gt = row["groundtruth_arxiv_id"]
        if gt is not None and gt not in legal:
            cand_ok = False
            errors.append({"check": "groundtruth_outside_publication", "identity": (row["arxiv_id"], row["citation_key"])})
            break

    # Row count == total entries of articles in 3 partitions
    expected_rows = sum(len(bib[a]) for a in pools)
    count_ok = len(predictions) == expected_rows
    if not count_ok:
        errors.append({"check": "row_count", "expected": expected_rows, "actual": len(predictions)})

    # Partition values
    partitions = set(r["partition"] for r in predictions)
    partition_ok = partitions <= {"train", "valid", "test"}
    if not partition_ok:
        errors.append({"check": "partition_values", "values": sorted(partitions)})

    # Shard checksums (already in receipts)
    shard_ok = all("sha256" in r and "rows" in r for r in receipts)

    report = {
        "experiment_id": experiment_id,
        "member_id": member_id,
        "input_fingerprint": input_fp,
        "checks": {
            "schema": schema_ok,
            "unique_identity": unique_ok,
            "identity_in_bibtex": in_bib_ok,
            "candidates_legal": cand_ok,
            "row_count": count_ok,
            "partition_values": partition_ok,
            "shard_checksums": shard_ok,
        },
        "passed": not errors,
        "errors": errors,
        "row_counts": {
            "total": len(predictions),
            "expected": expected_rows,
            "by_partition": {p: sum(1 for r in predictions if r["partition"] == p) for p in ("train", "valid", "test")},
        },
        "shards": receipts,
    }
    (output / "validation_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return report


def bib_rows_flat(bib):
    out = []
    for aid, rows in bib.items():
        for r in rows:
            out.append({"arxiv_id": aid, "citation_key": r["citation_key"]})
    return out


def run(
    references: Path,
    bibtex: Path,
    output: Path,
    *,
    manual_path: Path | None = None,
    member_id: str | None = None,
    assigned_publications: int | None = None,
    seed: int | None = None,
    experiment_id: str | None = None,
    release: bool = False,
    config_path: Path | None = None,
    input_fingerprint: str | None = None,
    step: str | None = None,
    pools_path: Path | None = None,
) -> dict:
    """Train, evaluate and export; distinguish a provisional run from final compliance."""
    if seed is None:
        seed, cfg_assigned = _member_config(member_id, config_path)
        if assigned_publications is None:
            assigned_publications = cfg_assigned
    else:
        if assigned_publications is None:
            assigned_publications = 5000
    if assigned_publications is None:
        assigned_publications = 5000
    if experiment_id is None:
        experiment_id = time.strftime("run-%Y%m%d-%H%M%S")
    _STEPS = ("prepare", "review", "split", "features", "train", "evaluate", "export", "summary", "all")
    if step is not None and step not in _STEPS:
        raise ValueError(f"Unknown step {step!r}; choose from {_STEPS}")
    if step is None:
        step = "all"
    run_output = Path(output) / experiment_id
    run_output.mkdir(parents=True, exist_ok=True)
    # Fingerprint lock: refuse to overwrite a run with different inputs.
    fingerprint_path = run_output / "input_fingerprint.json"
    computed_fp = input_fingerprint if input_fingerprint is not None else _input_fingerprint(references, bibtex)
    if fingerprint_path.is_file():
        stored = json.loads(fingerprint_path.read_text(encoding="utf-8"))
        if stored.get("fingerprint") != computed_fp:
            raise ValueError(
                "Input fingerprint mismatch: this output directory was produced from "
                "different inputs. Use a new --experiment-id or --output."
            )
    else:
        fingerprint_path.write_text(
            json.dumps({"fingerprint": computed_fp, "references": str(references),
                        "bibtex": str(bibtex)}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    started = time.monotonic()
    output = run_output
    scope = _member_scope_ids(member_id, config_path)
    refs = _group(_read(references), "ref_arxiv_id", scope)
    bib = _group(_read(bibtex), "citation_key", scope)
    eligible = sorted(set(refs) & set(bib))
    manual_eligible = [aid for aid in eligible if len(bib[aid]) >= 20]
    label_fp = content_fingerprint(refs, bib)
    pools_info = None
    if pools_path is not None:
        pools_info = load_pools(pools_path, member_id, eligible, bib)
        manual_pool = pools_info["manual"]
        auto_pool = pools_info["automatic"]
        minimum_auto = pools_info["automatic_required"]
    else:
        # Small complete bibliographies reduce human annotation burden; lexical tie break.
        manual_pool = sorted(manual_eligible, key=lambda a: (len(bib[a]), a))[:5]
        if len(manual_pool) < 5:
            raise ValueError("Fewer than five manual-review eligible publications")
        rng = random.Random(seed)
        automatic_eligible = [a for a in eligible if a not in manual_pool]
        rng.shuffle(automatic_eligible)
        minimum_auto = math.ceil((assigned_publications - 5) * 0.1)
        if len(automatic_eligible) < minimum_auto:
            raise ValueError("Insufficient eligible publications for the 10% requirement")
        auto_pool = automatic_eligible[:minimum_auto]
    partition = {a: "train" for a in auto_pool + manual_pool}
    for pool in [auto_pool, manual_pool]:
        partition[pool[0]] = "test"
        partition[pool[1]] = "valid"
    _check_run_manifest(run_output / "run_manifest.json", {
        "member_id": str(member_id or "24120260"),
        "input_fingerprint": computed_fp,
        "content_fingerprint": label_fp,
        "pools_path": pools_info["path"] if pools_info else None,
        "pools_sha256": pools_info["sha256"] if pools_info else None,
        "automatic_replacements": pools_info["automatic_replacements"] if pools_info else [],
        "manual_pool": manual_pool,
        "auto_pool": sorted(auto_pool),
        "partition": dict(sorted(partition.items())),
    })
    if step == "prepare":
        return {"status": "prepared", "experiment_id": output.name, "manual_pool": manual_pool, "auto_pool": auto_pool, "minimum_auto": minimum_auto}
    manual_rows = {}
    if manual_path:
        manual_rows = read_manual_labels(manual_path, manual_pool, bib, refs)
    # Save the review package even when the current run proceeds with weak supervision.
    _write_review_template(output / "manual_review", manual_pool, bib, refs)
    if step == "review":
        return {"status": "review_written", "experiment_id": output.name, "manual_publications": len(manual_pool)}
    pools = {a: "automatic" for a in auto_pool}
    if manual_rows:
        pools.update({a: "manual" for a in manual_pool})
    labels, reasons = {}, Counter()
    provenance = []
    for aid, label_source in pools.items():
        for entry in bib[aid]:
            identity = (aid, entry["citation_key"])
            if label_source == "manual":
                truth, reason = manual_rows[identity], "human_review"
            else:
                truth, reason = automatic_label(entry, refs[aid])
            labels[identity] = truth
            reasons[reason] += 1
            if label_source == "manual":
                status = "matched" if truth is not None else "heuristic_no_match"
            else:
                if not entry.get("title") or not refs[aid]:
                    status = "unresolved"
                elif truth is None:
                    status = "heuristic_no_match"
                else:
                    status = "matched"
            provenance.append(
                {
                    "arxiv_id": aid,
                    "citation_key": entry["citation_key"],
                    "truth": truth,
                    "source": label_source,
                    "rule": reason,
                    "rule_version": RULE_VERSION if label_source == "automatic" else "manual",
                    "label_status": status,
                    "thresholds": AUTO_THRESHOLDS if label_source == "automatic" else None,
                    "candidate_id": truth,
                    "partition": partition[aid],
                }
            )
    (output / "labels.json").write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    audit = None
    if manual_rows:
        audit = audit_auto_vs_manual(manual_pool, bib, refs, manual_rows)
        (output / "audit.json").write_text(
            json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    (output / "split.json").write_text(
        json.dumps(
            {a: {"partition": partition[a], "source": pools[a]} for a in pools},
            indent=2,
        ),
        encoding="utf-8",
    )
    if step == "split":
        return {"status": "split_written", "experiment_id": output.name, "partition_publications": dict(Counter(partition[a] for a in pools))}
    # Enumerate the complete m*n candidate matrix, including all-negative rows.
    matrices, yparts, spans = [], [], []
    offset = 0
    for aid in pools:
        for entry in bib[aid]:
            truth = labels[(aid, entry["citation_key"])]
            rows = [features(entry, ref) for ref in refs[aid]]
            matrices.extend(rows)
            yparts.extend(
                int(truth is not None and truth == ref["ref_arxiv_id"])
                for ref in refs[aid]
            )
            spans.append((aid, entry, offset, offset + len(rows)))
            offset += len(rows)
    print(
        f"Prepared {len(spans)} entries and {len(matrices)} candidate pairs", flush=True
    )
    if step == "features":
        return {"status": "features_built", "experiment_id": output.name, "entries": len(spans), "pairs": len(matrices)}
    x = np.asarray(matrices, dtype=np.float64)
    y = np.asarray(yparts, dtype=np.int8)
    del matrices, yparts
    train = np.zeros(len(y), dtype=bool)
    for aid, _, start, stop in spans:
        if partition[aid] == "train":
            train[start:stop] = True
    if len(set(y[train])) != 2:
        raise ValueError("Training matrix requires positive and negative examples")
    candidates = []
    for c in (0.1, 1.0, 10.0):
        model = make_pipeline(
            StandardScaler(),
            LogisticRegression(
                C=c, class_weight="balanced", max_iter=1000, random_state=seed
            ),
        )
        model.fit(x[train], y[train])
        scores = model.predict_proba(x)[:, 1]
        valid_rr = []
        for aid, entry, start, stop in spans:
            if partition[aid] != "valid":
                continue
            ordering = sorted(
                range(stop - start),
                key=lambda i: (-scores[start + i], refs[aid][i]["ref_arxiv_id"]),
            )
            ranked = [refs[aid][i]["ref_arxiv_id"] for i in ordering[:5]]
            valid_rr.append(
                reciprocal_rank(ranked, labels[(aid, entry["citation_key"])])
            )
        candidates.append((float(np.mean(valid_rr)), c, model, scores))
    # Validation only determines C; test results are computed after selection.
    _valid_mrr, best_c, model, scores = max(candidates, key=lambda v: (v[0], -v[1]))
    joblib.dump(model, output / "model.joblib")
    if step == "train":
        return {"status": "trained", "experiment_id": output.name, "selected_C": best_c}
    predictions, metrics = [], defaultdict(list)
    baseline = defaultdict(list)
    for aid, entry, start, stop in spans:
        ordering = sorted(
            range(stop - start),
            key=lambda i: (-scores[start + i], refs[aid][i]["ref_arxiv_id"]),
        )
        ranked = [refs[aid][i]["ref_arxiv_id"] for i in ordering[:5]]
        truth = labels[(aid, entry["citation_key"])]
        p = partition[aid]
        metrics[p].append(reciprocal_rank(ranked, truth))
        base_order = sorted(
            range(stop - start),
            key=lambda i: (
                -(
                    0.6 * x[start + i, 1]
                    + 0.25 * x[start + i, 3]
                    + 0.15 * x[start + i, 4]
                ),
                refs[aid][i]["ref_arxiv_id"],
            ),
        )
        baseline[p].append(
            reciprocal_rank(
                [refs[aid][i]["ref_arxiv_id"] for i in base_order[:5]], truth
            )
        )
        predictions.append(
            {
                "arxiv_id": aid,
                "partition": p,
                "citation_key": entry["citation_key"],
                "groundtruth_arxiv_id": truth,
                **{
                    f"cand_{i + 1}": ranked[i] if i < len(ranked) else None
                    for i in range(5)
                },
            }
        )
    target = output / "data" / "predictions"
    target.mkdir(parents=True, exist_ok=True)
    receipts = []
    for index, p in enumerate(("train", "valid", "test")):
        rows = [r for r in predictions if r["partition"] == p]
        table = pa.Table.from_pylist(rows, schema=prediction_schema())
        path = target / f"part-{index:05d}.parquet"
        pq.write_table(table, path, compression="zstd")
        if not pq.read_table(path).equals(table):
            raise ValueError("Prediction round-trip mismatch")
        receipts.append(
            {
                "path": str(path.relative_to(output)),
                "rows": len(rows),
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
    if step == "export":
        return {"status": "exported", "experiment_id": output.name, "prediction_rows": len(predictions), "shards": receipts}
    # All nine columns are validated against the selected publication matrices.
    for row in predictions:
        legal = {r["ref_arxiv_id"] for r in refs[row["arxiv_id"]]}
        ranked = [row[f"cand_{i}"] for i in range(1, 6) if row[f"cand_{i}"] is not None]
        if len(ranked) != len(set(ranked)) or not set(ranked) <= legal:
            raise ValueError("Invalid candidate IDs")
    validation = validate_predictions(refs, bib, predictions, pools, output, run_output.name, member_id, computed_fp, receipts)
    if release and not manual_rows:
        raise ValueError("Release mode requires completed manual labels (--manual-labels)")
    if release and len(manual_rows) < 5 * 20:
        raise ValueError("Release mode requires at least 5 publications x 20 entries of manual labels")
    summary = {
        "status": "complete" if manual_rows else "provisional_missing_manual_labels",
        "experiment_id": run_output.name,
        "step": step,
        "member_id": member_id,
        "assigned_publications": assigned_publications,
        "bibtex_publications": len(bib),
        "references_publications": len(refs),
        "eligible_publications": len(eligible),
        "manual_eligible_publications": len(manual_eligible),
        "reserved_manual_publications": manual_pool,
        "pools": pools_info,
        "manual_publications": len(manual_pool) if manual_rows else 0,
        "manual_entries": len(manual_rows),
        "automatic_publications": len(auto_pool),
        "minimum_automatic_publications": minimum_auto,
        "label_rules": dict(reasons),
        "validation_passed": validation["passed"],
        "auto_label_status_counts": dict(Counter(p["label_status"] for p in provenance if p["source"] == "automatic")),
        "audit": audit,
        "prediction_rows": len(predictions),
        "pair_rows": len(y),
        "training_pair_rows": int(train.sum()),
        "training_positive_pairs": int(y[train].sum()),
        "selected_C": best_c,
        "validation_search": [{"C": a[1], "mrr_at_5": a[0]} for a in candidates],
        "partition_publications": dict(Counter(partition[a] for a in pools)),
        "partition_entries": {p: len(v) for p, v in metrics.items()},
        "mrr_at_5": {p: float(np.mean(v)) for p, v in metrics.items()},
        "baseline_mrr_at_5": {p: float(np.mean(v)) for p, v in baseline.items()},
        "features": FEATURES,
        "seed": seed,
        "release_mode": release,
        "input_fingerprint": computed_fp,
        "content_fingerprint": label_fp,
        "shards": receipts,
        "train_feature_means_positive": dict(
            zip(FEATURES, np.mean(x[train & (y == 1)], axis=0).tolist())
        ),
        "train_feature_means_negative": dict(
            zip(FEATURES, np.mean(x[train & (y == 0)], axis=0).tolist())
        ),
        "coefficients": dict(zip(FEATURES, model[-1].coef_[0].tolist())),
        "environment": {
            "python": platform.python_version(),
            "numpy": np.__version__,
            "scikit_learn": sklearn.__version__,
            "pyarrow": pa.__version__,
        },
        "wall_seconds": time.monotonic() - started,
    }
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return summary
