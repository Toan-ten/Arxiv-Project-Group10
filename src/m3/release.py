"""Offline, canonical six-table Hugging Face packages for individual members."""
from __future__ import annotations

import json
import shutil
from collections import Counter
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from src.m3.artifacts import code_commit, component, read_json, sha256, write_json
from src.m3.config import MemberSource
from src.m3.data import member_scopes, parquet_files
from src.m3.schemas import PREDICTIONS_SCHEMA, TABLES, canonical_schemas

MAX_SHARD_ROWS = 500_000
CARD_SECTIONS = ('summary', 'scope', 'tables & schema', 'labels', 'features',
                 'model', 'results', 'limitations', 'how to reproduce')


def _cast(table: pa.Table, schema: pa.Schema, context: str) -> pa.Table:
    """Reject missing/extra columns and null keys before Arrow's safe cast."""
    try:
        if set(table.column_names) != set(schema.names):
            raise ValueError(f'columns differ: expected {schema.names}, got {table.column_names}')
        for field in schema:
            if not field.nullable and (table[field.name].null_count or (
                    pa.types.is_string(field.type) and
                    any(v == '' for v in table[field.name].to_pylist()))):
                raise ValueError(f'null or empty non-null key {field.name}')
        return table.select(schema.names).cast(schema, safe=True)
    except (ValueError, pa.ArrowException) as error:
        raise ValueError(f'{context}: unsafe canonical schema cast: {error}') from error


def _card(card: dict, scope: list[str], schemas: dict[str, pa.Schema]) -> str:
    configs = [{'config_name': name, 'data_files': [
        {'split': 'train', 'path': f'data/{name}/*.parquet'}]} for name in TABLES]
    # JSON is a YAML 1.2 subset, avoiding another runtime dependency.
    front = json.dumps({'configs': configs}, indent=2)
    bodies = dict(card)
    bodies['scope'] = (f"Member {card['member']}: {scope[0]}–{scope[-1]} "
                       f"({len(scope)} assigned ID positions).\n\n" + str(card.get('scope', '')))
    bodies['tables & schema'] = str(card.get('tables & schema', '')) + '\n\n' + '\n\n'.join(
        f'### {name}\n\n```text\n{schemas[name]}\n```' for name in TABLES)
    return '---\n' + front + '\n---\n\n' + '\n\n'.join(
        f'## {name.capitalize()}\n\n{bodies.get(name, "Not supplied.")}'
        for name in CARD_SECTIONS) + '\n'


def build_release(member: str, source: MemberSource, predictions_dir: str | Path,
                  out_dir: str | Path, *, card: dict) -> dict:
    """Cast input tables, copy verified predictions, and write a local dataset card."""
    component(member)
    out = Path(out_dir)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise FileExistsError(f'Release directory is not empty: {out}')
    if member != source.member:
        raise ValueError('Requested member differs from MemberSource.member')
    missing = set(TABLES[:-1]) - set(source.tables)
    if missing:
        raise ValueError(f'{member}: missing release tables {sorted(missing)}')
    scopes = member_scopes()
    if member not in scopes:
        raise ValueError(f'Unknown member {member}')
    scope = scopes[member]
    schemas = {**canonical_schemas(), 'predictions': PREDICTIONS_SCHEMA}
    prediction_root = Path(predictions_dir)
    if prediction_root.name == 'predictions':
        prediction_root = prediction_root.parent
    prediction_paths = parquet_files(prediction_root / 'predictions' / member)
    receipts = {r['path']: r for r in read_json(prediction_root / 'predictions_manifest.json')}
    for path in prediction_paths:
        name = path.relative_to(prediction_root).as_posix()
        receipt = receipts.get(name)
        if not receipt or receipt['sha256'] != sha256(path) or (
                receipt['rows'] != pq.read_metadata(path).num_rows):
            raise ValueError(f'Prediction checksum/rows mismatch: {name}')
    out.mkdir(parents=True, exist_ok=True)
    files, counts = [], Counter()
    for name in TABLES:
        target = out / 'data' / name
        target.mkdir(parents=True)
        paths = prediction_paths if name == 'predictions' else parquet_files(source.tables[name])
        for path in paths:
            table = _cast(pq.read_table(path), schemas[name], str(path))
            if not set(table['arxiv_id'].to_pylist()) <= scope:
                raise ValueError(f'{path}: arxiv_id outside member scope {member}')
            if name == 'predictions' and not table.schema.equals(pq.read_schema(path)):
                raise ValueError(f'{path}: predictions must already have canonical schema')
            if name == 'predictions' and len(table) > MAX_SHARD_ROWS:
                raise ValueError(f'{path}: prediction shard exceeds {MAX_SHARD_ROWS} rows')
            for offset in range(0, max(1, len(table)), MAX_SHARD_ROWS):
                chunk = table.slice(offset, MAX_SHARD_ROWS)
                dest = target / f'part-{len(list(target.glob("*.parquet"))):05d}.parquet'
                if name == 'predictions':
                    shutil.copyfile(path, dest)
                else:
                    pq.write_table(chunk, dest)
                counts[name] += len(chunk)
                files.append({'path': dest.relative_to(out).as_posix(), 'rows': len(chunk),
                              'bytes': dest.stat().st_size, 'sha256': sha256(dest)})
    readme = out / 'README.md'
    readme.write_text(_card({**card, 'member': member}, sorted(scope), schemas), encoding='utf-8')
    files.append({'path': 'README.md', 'rows': None, 'bytes': readme.stat().st_size,
                  'sha256': sha256(readme)})
    manifest = {'schema': 'm3-release-v1', 'member': member, 'scope': sorted(scope),
                'snapshot': card.get('snapshot'), 'code_commit': card.get('code_commit', code_commit()),
                'table_rows': {name: counts[name] for name in TABLES}, 'files': files}
    write_json(out / 'release_manifest.json', manifest)
    result = verify_release(out)
    if not result['passed']:
        raise ValueError(f'Release verification failed: {result}')
    return manifest


def verify_release(out_dir: str | Path) -> dict:
    """Re-read all shards and verify the manifest, card, schemas and member scope."""
    out = Path(out_dir)
    checks = []
    try:
        manifest = read_json(out / 'release_manifest.json')
        schemas = {**canonical_schemas(), 'predictions': PREDICTIONS_SCHEMA}
        scope = member_scopes()[manifest['member']]
        if set(manifest['scope']) != scope:
            raise ValueError('Manifest scope differs from assigned member scope')
        listed = [r['path'] for r in manifest['files']]
        actual = {p.relative_to(out).as_posix() for p in out.rglob('*') if p.is_file()}
        checks.append({'name': 'inventory', 'passed': len(listed) == len(set(listed)) and
                       set(listed) | {'release_manifest.json'} == actual})
        totals = Counter()
        table_files = Counter()
        for receipt in manifest['files']:
            name = receipt['path']
            if Path(name).is_absolute() or '..' in Path(name).parts:
                raise ValueError('Unsafe manifest path')
            path = out / name
            ok = path.stat().st_size == receipt['bytes'] and sha256(path) == receipt['sha256']
            if path.suffix == '.parquet':
                table_name = path.parent.name
                table = pq.read_table(path)
                _cast(table, schemas[table_name], name)
                ok = (ok and table.schema.equals(schemas[table_name], check_metadata=False)
                      and len(table) == receipt['rows'] and len(table) <= MAX_SHARD_ROWS
                      and set(table['arxiv_id'].to_pylist()) <= scope)
                if table_name == 'predictions':
                    ok = ok and set(table['partition'].to_pylist()) <= {'train', 'valid', 'test'}
                totals[table_name] += len(table)
                table_files[table_name] += 1
            checks.append({'name': name, 'passed': ok})
        checks.append({'name': 'table_rows', 'passed': set(table_files) == set(TABLES) and
                       dict(totals) == manifest['table_rows']})
        text = (out / 'README.md').read_text(encoding='utf-8')
        front = text.split('---', 2)[1]
        configs = json.loads(front)['configs']
        expected = [{'config_name': n, 'data_files': [
            {'split': 'train', 'path': f'data/{n}/*.parquet'}]} for n in TABLES]
        checks.append({'name': 'yaml_configs', 'passed': configs == expected})
    except (OSError, ValueError, KeyError, TypeError, IndexError, pa.ArrowException) as error:
        checks.append({'name': 'read_release', 'passed': False, 'detail': str(error)})
    return {'passed': all(c['passed'] for c in checks), 'checks': checks}
