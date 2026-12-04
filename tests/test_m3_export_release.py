"""Synthetic schemas, prediction integrity and per-member release regressions."""
from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from src.m3.artifacts import read_json, sha256, write_json
from src.m3.config import MemberSource
from src.m3.data import Publication
from src.m3.export import prediction_rows, validate_predictions, write_predictions
from src.m3.release import build_release, verify_release
from src.m3.schemas import PREDICTIONS_SCHEMA, TABLES, canonical_schemas
from src.m3.types import Label, Partition, Source, Status

MEMBER = '24120260'
AID = '2501.02642'


def tiny_publication():
    entries = tuple({'arxiv_id': AID, 'citation_key': f'k{i}', 'entry_type': 'article'}
                    for i in range(4))
    refs = ({'arxiv_id': AID, 'ref_arxiv_id': '2001.00001'},
            {'arxiv_id': AID, 'ref_arxiv_id': 'hep-th/9901001'})
    pub = Publication(AID, MEMBER, entries, refs)
    labels = {(AID, 'k0'): Label(AID, 'k0', Source.MANUAL, Status.MATCHED, '2001.00001', 'human'),
              (AID, 'k1'): Label(AID, 'k1', Source.MANUAL, Status.NO_MATCH, None, 'human'),
              (AID, 'k2'): Label(AID, 'k2', Source.AUTO, Status.UNRESOLVED, None, 'rule')}
    return pub, labels


def input_source(root: Path):
    pub, _ = tiny_publication()
    rows = {'papers': [{'arxiv_id': AID, 'title': 'A publication', 'authors': ['Author']}],
            'references': list(pub.references),
            'elements': [{'arxiv_id': AID, 'element_id': 'root', 'kind': 'document', 'content': 'x'}],
            'hierarchy': [{'arxiv_id': AID, 'element_id': 'root', 'parent_id': 'root', 'version': 1}],
            'bibtex': list(pub.entries)}
    tables = {}
    for name, schema in canonical_schemas().items():
        path = root / name / 'part.parquet'
        path.parent.mkdir(parents=True)
        pq.write_table(pa.Table.from_pylist(rows[name], schema=schema), path)
        tables[name] = path.parent
    return MemberSource(MEMBER, tables)


def prediction_package(root):
    pub, labels = tiny_publication()
    partitions = {AID: Partition.TEST}
    rankings = {(AID, 'k0'): ['hep-th/9901001', '2001.00001']}
    rows = prediction_rows([pub], partitions, labels, rankings)
    receipts = write_predictions(rows, root, {AID: MEMBER}, max_rows_per_shard=2)
    return pub, labels, partitions, rows, receipts


def test_prediction_rows_schema_padding_sort_and_no_overwrite(tmp_path):
    pub, labels, partitions, rows, receipts = prediction_package(tmp_path)
    assert TABLES == ('papers', 'references', 'elements', 'hierarchy', 'bibtex', 'predictions')
    assert PREDICTIONS_SCHEMA.field('partition').type == pa.dictionary(pa.int32(), pa.string())
    assert len(rows) == 4 and [r['groundtruth_arxiv_id'] for r in rows] == ['2001.00001', None, None, None]
    assert [rows[0][f'cand_{i}'] for i in range(1, 6)] == ['hep-th/9901001', '2001.00001', None, None, None]
    assert [r['rows'] for r in receipts] == [2, 2]
    assert validate_predictions(tmp_path, {AID: pub}, partitions, labels)['passed']
    for receipt in receipts:
        assert receipt['sha256'] == sha256(tmp_path / receipt['path'])
        assert pq.read_schema(tmp_path / receipt['path']).equals(PREDICTIONS_SCHEMA)
    before = [(p, p.read_bytes()) for p in tmp_path.rglob('*') if p.is_file()]
    with pytest.raises(FileExistsError):
        write_predictions(rows, tmp_path, {AID: MEMBER})
    assert all(path.read_bytes() == content for path, content in before)
    assert prediction_rows([pub], {}, labels, {}) == []
    with pytest.raises(ValueError):
        write_predictions([], tmp_path / 'bad', {}, max_rows_per_shard=0)


@pytest.mark.parametrize('change,check', [
    ('duplicate', 'unique_identity'), ('unknown', 'identity_in_bibtex'),
    ('candidate', 'candidates_legal'), ('truth', 'groundtruth_matches_label'),
    ('partition', 'partition_values'), ('missing', 'row_count'),
    ('schema', 'schema'), ('receipt', 'shard_checksums'), ('corrupt', 'schema'),
])
def test_prediction_validation_detects_tampering(tmp_path, change, check):
    pub, labels, partitions, rows, receipts = prediction_package(tmp_path)
    path = tmp_path / receipts[0]['path']
    first = pq.read_table(path).to_pylist()
    if change == 'duplicate':
        first[1] = dict(first[0])
    elif change == 'unknown':
        first[0]['citation_key'] = 'absent'
    elif change == 'candidate':
        first[0]['cand_2'] = first[0]['cand_1']
    elif change == 'truth':
        first[0]['groundtruth_arxiv_id'] = 'hep-th/9901001'
    elif change == 'partition':
        first[0]['partition'] = 'valid'
    elif change == 'missing':
        first.pop()
    elif change == 'receipt':
        write_json(tmp_path / 'predictions_manifest.json', [])
    if change == 'corrupt':
        path.write_bytes(b'not parquet')
    elif change == 'schema':
        pq.write_table(pa.Table.from_pylist(first), path)
    elif change != 'receipt':
        pq.write_table(pa.Table.from_pylist(first, schema=PREDICTIONS_SCHEMA), path)
    report = validate_predictions(tmp_path, [pub], partitions, labels)
    assert not report['passed']
    assert not next(c for c in report['checks'] if c['name'] == check)['passed']


def test_release_canonical_cast_card_order_and_verify(tmp_path):
    source = input_source(tmp_path / 'inputs')
    prediction_package(tmp_path / 'run')
    # An ordinary string input is safely cast to the dictionary field.
    rows = pq.read_table(source.tables['bibtex'] / 'part.parquet').to_pylist()
    pq.write_table(pa.Table.from_pylist(rows), source.tables['bibtex'] / 'part.parquet')
    out = tmp_path / 'release'
    manifest = build_release(MEMBER, source, tmp_path / 'run', out,
                             card={'snapshot': 'synthetic', 'summary': 'Synthetic fixture',
                                   'model': 'TRAIN only', 'tables & schema': 'Explicit canonical tables',
                                   'how to reproduce': 'pytest'})
    assert verify_release(out)['passed']
    assert set(manifest['table_rows']) == set(TABLES)
    assert manifest['table_rows']['predictions'] == 4
    assert manifest['snapshot'] == 'synthetic'
    text = (out / 'README.md').read_text()
    assert 'Explicit canonical tables' in text
    configs = json.loads(text.split('---', 2)[1])['configs']
    assert [c['config_name'] for c in configs] == list(TABLES)
    for name in TABLES:
        paths = sorted((out / 'data' / name).glob('*.parquet'))
        assert paths
        assert pq.read_schema(paths[0]).equals({**canonical_schemas(), 'predictions': PREDICTIONS_SCHEMA}[name])
    got = pq.read_table(out / 'data' / 'bibtex' / 'part-00000.parquet').to_pylist()
    assert got == rows
    with pytest.raises(FileExistsError):
        build_release(MEMBER, source, tmp_path / 'run', out, card={})
    (out / 'data' / 'papers' / 'part-00000.parquet').write_bytes(b'changed')
    assert not verify_release(out)['passed']


@pytest.mark.parametrize('bad', ['null_key', 'unsafe_cast', 'foreign_scope', 'prediction_checksum'])
def test_release_rejects_bad_inputs(tmp_path, bad):
    source = input_source(tmp_path / 'inputs')
    prediction_package(tmp_path / 'run')
    if bad == 'null_key':
        path = source.tables['papers'] / 'part.parquet'
        table = pq.read_table(path)
        schema = pa.schema([pa.field(f.name, f.type) for f in table.schema])
        rows = table.to_pylist()
        rows[0]['arxiv_id'] = None
        pq.write_table(pa.Table.from_pylist(rows, schema=schema), path)
    elif bad == 'unsafe_cast':
        path = source.tables['hierarchy'] / 'part.parquet'
        rows = pq.read_table(path).to_pylist()
        rows[0]['version'] = 1.5
        pq.write_table(pa.Table.from_pylist(rows), path)
    elif bad == 'foreign_scope':
        path = source.tables['papers'] / 'part.parquet'
        rows = pq.read_table(path).to_pylist()
        rows[0]['arxiv_id'] = '2502.08235'
        pq.write_table(pa.Table.from_pylist(rows, schema=canonical_schemas()['papers']), path)
    else:
        path = next((tmp_path / 'run' / 'predictions').rglob('*.parquet'))
        path.write_bytes(b'changed')
    with pytest.raises((ValueError, pa.ArrowException)):
        build_release(MEMBER, source, tmp_path / 'run', tmp_path / 'bad-release', card={})


def test_release_sharding_is_bounded_and_keeps_row_order(tmp_path, monkeypatch):
    from src.m3 import release
    source = input_source(tmp_path / 'inputs')
    pub, labels = tiny_publication()
    rows = prediction_rows([pub], {AID: Partition.TRAIN}, labels, {})
    write_predictions(rows, tmp_path / 'run', {AID: MEMBER}, max_rows_per_shard=2)
    monkeypatch.setattr(release, 'MAX_SHARD_ROWS', 2)
    build_release(MEMBER, source, tmp_path / 'run' / 'predictions', tmp_path / 'release', card={})
    paths = sorted((tmp_path / 'release' / 'data' / 'bibtex').glob('*.parquet'))
    assert [pq.read_metadata(p).num_rows for p in paths] == [2, 2]
    assert [r['citation_key'] for p in paths for r in pq.read_table(p).to_pylist()] == ['k0', 'k1', 'k2', 'k3']


def test_null_identity_reports_schema_failure_without_crashing(tmp_path):
    pub, labels, partitions, rows, receipts = prediction_package(tmp_path)
    path = tmp_path / receipts[0]['path']
    data = pq.read_table(path).to_pylist()
    data[0]['arxiv_id'] = None
    nullable = pa.schema([pa.field(f.name, f.type) for f in PREDICTIONS_SCHEMA])
    pq.write_table(pa.Table.from_pylist(data, schema=nullable), path)
    report = validate_predictions(tmp_path, [pub], partitions, labels)
    assert not report['passed']
    assert not next(c for c in report['checks'] if c['name'] == 'schema')['passed']


@pytest.mark.parametrize('bad', ['extra_file', 'card', 'scope', 'rows', 'bytes', 'schema'])
def test_verify_release_detects_manifest_card_and_schema_drift(tmp_path, bad):
    source = input_source(tmp_path / 'inputs')
    prediction_package(tmp_path / 'run')
    out = tmp_path / 'release'
    build_release(MEMBER, source, tmp_path / 'run', out, card={})
    manifest = read_json(out / 'release_manifest.json')
    if bad == 'extra_file':
        (out / 'unexpected.log').write_text('unexpected')
    elif bad == 'card':
        (out / 'README.md').write_text('---\n{}\n---\n')
    elif bad == 'scope':
        manifest['scope'] = ['2502.08235']
    elif bad == 'rows':
        manifest['table_rows']['papers'] = 100
    elif bad == 'bytes':
        manifest['files'][0]['bytes'] += 1
    else:
        path = out / 'data' / 'bibtex' / 'part-00000.parquet'
        table = pq.read_table(path)
        pq.write_table(pa.Table.from_pylist(table.to_pylist()), path)
        receipt = next(r for r in manifest['files'] if r['path'] == path.relative_to(out).as_posix())
        receipt.update(sha256=sha256(path), bytes=path.stat().st_size)
    write_json(out / 'release_manifest.json', manifest)
    assert not verify_release(out)['passed']
