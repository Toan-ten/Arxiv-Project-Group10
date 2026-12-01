"""Complete per-entry predictions and independently checked per-member shards."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from src.m3.artifacts import component, read_json, sha256, write_json
from src.m3.data import Publication
from src.m3.schemas import PREDICTIONS_SCHEMA
from src.m3.types import EntryId, Label, Partition, Status


def prediction_rows(publications: Iterable[Publication] | Mapping[str, Publication],
                    partitions: dict[str, Partition], labels: dict[EntryId, Label],
                    rankings: Mapping[EntryId, Sequence[str | None]]) -> list[dict]:
    """Build one row per entry, with nullable truth and five padded candidates."""
    pubs = publications.values() if isinstance(publications, Mapping) else publications
    rows = []
    for pub in sorted(pubs, key=lambda p: p.arxiv_id):
        if pub.arxiv_id not in partitions:
            continue
        for entry in sorted(pub.entries, key=lambda e: e['citation_key']):
            key = pub.arxiv_id, entry['citation_key']
            label = labels.get(key)
            candidates = list(rankings.get(key, ()))[:5]
            candidates += [None] * (5 - len(candidates))
            rows.append({'arxiv_id': key[0], 'partition': Partition(partitions[key[0]]).value,
                         'citation_key': key[1], 'groundtruth_arxiv_id':
                         label.ref_arxiv_id if label and label.status is Status.MATCHED else None,
                         **{f'cand_{i + 1}': c for i, c in enumerate(candidates)}})
    return rows


def write_predictions(rows: list[dict], directory: str | Path, members: dict[str, str],
                      *, max_rows_per_shard: int = 200_000) -> list[dict]:
    """Write new schema-checked shards and a persistent checksum receipt list."""
    if max_rows_per_shard < 1:
        raise ValueError('max_rows_per_shard must be positive')
    root = Path(directory)
    if (root / 'predictions').exists() or (root / 'predictions_manifest.json').exists():
        raise FileExistsError(f'Predictions already exist under {root}')
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        groups[component(members[row['arxiv_id']])].append(row)
    tables = {member: pa.Table.from_pylist(sorted(group, key=lambda r: (
        r['arxiv_id'], r['citation_key'])), schema=PREDICTIONS_SCHEMA)
        for member, group in sorted(groups.items())}
    (root / 'predictions').mkdir(parents=True)
    receipts = []
    for member, table in tables.items():
        target = root / 'predictions' / member
        target.mkdir()
        for index, offset in enumerate(range(0, len(table), max_rows_per_shard)):
            path = target / f'part-{index:05d}.parquet'
            chunk = table.slice(offset, max_rows_per_shard)
            pq.write_table(chunk, path)
            receipts.append({'path': path.relative_to(root).as_posix(),
                             'rows': len(chunk), 'sha256': sha256(path)})
    write_json(root / 'predictions_manifest.json', receipts)
    return receipts


def validate_predictions(directory: str | Path,
                         publications: Iterable[Publication] | Mapping[str, Publication],
                         partitions: dict[str, Partition],
                         labels: dict[EntryId, Label]) -> dict:
    """Check persisted schemas, identities, candidates, truth and shard receipts."""
    root = Path(directory)
    pubs = dict(publications) if isinstance(publications, Mapping) else {
        p.arxiv_id: p for p in publications}
    paths = sorted((root / 'predictions').rglob('*.parquet'))
    rows, schema_errors = [], []
    for path in paths:
        try:
            table = pq.read_table(path)
            if not table.schema.equals(PREDICTIONS_SCHEMA, check_metadata=False):
                schema_errors.append(str(path))
            if any(table[f.name].null_count for f in PREDICTIONS_SCHEMA if not f.nullable):
                schema_errors.append(f'{path}: null key')
            rows.extend(table.to_pylist())
        except (OSError, pa.ArrowException) as error:
            schema_errors.append(f'{path}: {error}')
    expected = {(p.arxiv_id, e['citation_key']) for p in pubs.values()
                if p.arxiv_id in partitions for e in p.entries}
    all_keys = {(p.arxiv_id, e['citation_key']) for p in pubs.values() for e in p.entries}
    identities = [(r.get('arxiv_id'), r.get('citation_key')) for r in rows]
    checks = []

    def check(name: str, passed: bool, detail: object) -> None:
        checks.append({'name': name, 'passed': bool(passed), 'detail': detail})

    check('schema', not schema_errors, schema_errors)
    check('unique_identity', len(set(identities)) == len(identities), len(identities))
    check('identity_in_bibtex', set(identities) <= all_keys, sorted(set(identities) - all_keys, key=repr))
    candidate_errors, truth_errors, partition_errors = [], [], []
    for row, key in zip(rows, identities):
        legal = set(pubs[key[0]].reference_ids) if key[0] in pubs else set()
        ranked = [row.get(f'cand_{i}') for i in range(1, 6) if row.get(f'cand_{i}') is not None]
        truth = row.get('groundtruth_arxiv_id')
        if len(ranked) != len(set(ranked)) or not set(ranked) <= legal or (
                truth is not None and truth not in legal):
            candidate_errors.append(key)
        label = labels.get(key)
        expected_truth = label.ref_arxiv_id if label and label.status is Status.MATCHED else None
        if truth != expected_truth:
            truth_errors.append(key)
        if key[0] not in partitions or row.get('partition') != partitions[key[0]]:
            partition_errors.append(key)
    check('candidates_legal', not candidate_errors, candidate_errors[:10])
    check('row_count', len(rows) == len(expected) and set(identities) == expected,
          {'expected': len(expected), 'actual': len(rows)})
    check('partition_values', not partition_errors, partition_errors[:10])
    checksum_errors = []
    try:
        receipts = read_json(root / 'predictions_manifest.json')
        actual = {p.relative_to(root).as_posix() for p in paths}
        if actual != {r['path'] for r in receipts} or len(receipts) != len(actual):
            checksum_errors.append('Shard inventory differs from receipts')
        for receipt in receipts:
            name = receipt['path']
            if name not in actual or sha256(root / name) != receipt['sha256'] or (
                    pq.read_metadata(root / name).num_rows != receipt['rows']):
                checksum_errors.append(name)
    except (OSError, ValueError, KeyError, TypeError, pa.ArrowException) as error:
        checksum_errors.append(str(error))
    check('shard_checksums', not checksum_errors, checksum_errors)
    check('groundtruth_matches_label', not truth_errors, truth_errors[:10])
    return {'passed': all(c['passed'] for c in checks), 'checks': checks}
