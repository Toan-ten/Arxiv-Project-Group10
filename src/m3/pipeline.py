"""Checkpointed group stages; model selection sees TRAIN and VALID only."""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

import joblib
import pyarrow as pa
import pyarrow.parquet as pq

from src.m3 import evaluate as metrics, export as exports, labels as labeling, model
from src.m3 import pools as pooling, split as splitting
from src.m3.artifacts import code_commit, component, read_json, sha256, write_csv, write_json
from src.m3.config import RunConfig
from src.m3.data import Corpus, files_sha256, load_corpus
from src.m3.features import FEATURES
from src.m3.types import Label, Partition, Source, Status

STAGES = ('prepare', 'label', 'split', 'train', 'predict', 'evaluate', 'export')
LABEL_SCHEMA = pa.schema([pa.field(n, pa.string()) for n in (
    'arxiv_id', 'citation_key', 'source', 'status', 'ref_arxiv_id',
    'provenance', 'evidence', 'rule_version')])


def prepare(config: RunConfig, corpus: Corpus, directory: Path) -> dict:
    """Record grouped input counts, skipped rows and file/content fingerprints."""
    inputs = {m: asdict(v) for m, v in sorted(corpus.members.items())}
    for member, source in sorted(config.members.items()):
        inputs[member]['tables_sha256'] = {n: files_sha256(p) for n, p in source.tables.items()}
    result = {'corpus_fingerprint': corpus.fingerprint(), 'members': inputs}
    write_json(directory / 'inputs.json', result)
    return result


def label(config: RunConfig, corpus: Corpus, pools: pooling.Pools,
          directory: Path, mode: str) -> dict:
    """Combine validated human sheets and fixed automatic labels without overlap."""
    manual = labeling.read_manual_sheets(
        [p for s in config.members.values() for p in s.manual_labels], corpus)
    manual_ids = {aid for ids in pools.manual.values() for aid in ids}
    if {k[0] for k in manual} != manual_ids:
        raise ValueError('Manual sheets must cover exactly the locked manual pool')
    for member, inputs in corpus.members.items():
        required = pooling.automatic_quota(inputs.assigned_positions, len(pools.manual[member]))
        if len(pools.automatic[member]) != required:
            raise ValueError(f'{member}: automatic pool requires {required} publications')
    combined = dict(manual)
    for ids in pools.automatic.values():
        for aid in ids:
            combined.update(labeling.auto_labels(corpus.publications[aid]))
    quota = labeling.quota_report(manual, corpus)
    quota['provisional'] = not quota['group']['passes']
    write_json(directory / 'quota.json', quota)
    pq.write_table(pa.Table.from_pylist([asdict(v) for _, v in sorted(combined.items())],
                                      schema=LABEL_SCHEMA), directory / 'labels.parquet')
    if mode == 'release' and not quota['group']['passes']:
        raise ValueError('Release mode requires passing manual matched-pair quota')
    return combined


DEV_MIN_MANUAL_PAIRS = 10  # dev only: lets the pipeline run before the manual quota is met


def split(config: RunConfig, pools: pooling.Pools, labels: dict,
          members: dict[str, str], directory: Path, mode: str) -> splitting.Split:
    """Choose publication partitions, excluding all previously viewed test IDs.

    Release mode draws held-out manual papers among quota papers (>= 20 matched pairs);
    dev mode accepts papers with >= DEV_MIN_MANUAL_PAIRS so development can start early.
    """
    history_path = config.output / 'test_history.json'
    if not history_path.exists():
        write_json(history_path, [])
    history = read_json(history_path)
    viewed = {aid for record in history for aid in record['publications']}
    pairs = 20 if mode == 'release' else DEV_MIN_MANUAL_PAIRS
    result = splitting.assign_partitions(pools, labels, seed=config.seed, test_history=viewed,
                                         min_manual_pairs=pairs)
    manifest = splitting.split_manifest(result, pools, labels, members)
    if manifest['problems']:
        raise ValueError(f'Invalid split: {manifest["problems"]}')
    write_json(directory / 'split_manifest.json', manifest)
    write_csv(directory / 'split_summary.csv', manifest['summary'],
              ('partition', 'source', 'member', 'publications', 'entries', 'matched'))
    return result


def train(config: RunConfig, publications: dict, partitions: dict,
          labels: dict, directory: Path) -> model.Ranker:
    """Fit TRAIN, select with configured mode, and report VALID."""
    train_pubs = [p for aid, p in sorted(publications.items()) if partitions.get(aid) == Partition.TRAIN]
    valid_pubs = [p for aid, p in sorted(publications.items()) if partitions.get(aid) == Partition.VALID]
    visible = {k: v for k, v in labels.items() if partitions.get(k[0]) in (Partition.TRAIN, Partition.VALID)}
    x, y, groups, sources = model.training_arrays(train_pubs, visible)
    if config.model_config:
        spec, seed = model.load_model_spec(config.model_config)
        ranker = model.Ranker(spec, seed).fit(x, y, groups)
        keys = [k for k in visible if partitions[k[0]] == Partition.VALID]
        score = metrics.mrr(model.predict(ranker, valid_pubs), visible, keys)
        search = [{'name': spec.name, 'kind': spec.kind, 'params': spec.params,
                   'valid_mrr_at_5': score['mrr_at_5'], 'numerator': score['numerator'],
                   'denominator': score['denominator'],
                   'hits_at': score['hits_at'], 'selection_mode': 'locked',
                   'selection_mrr_at_5': None, 'fold_reports': []}]
    else:
        seed = config.seed
        selection = model.select_model(
            train_pubs, valid_pubs, visible, model.default_grid(), seed,
            config.selection_mode,
        )
        spec, ranker, search = selection.best, selection.ranker, selection.table
    target = directory / 'model'
    selection_mode = 'locked' if config.model_config else config.selection_mode
    model.save_model(ranker, spec, target, seed=seed, extra={
        'fit_partition': 'train', 'locked': config.model_config is not None,
        'selection_mode': selection_mode,
        'selection_folds': 5 if selection_mode == 'groupkfold' else 0,
    })
    write_csv(target / 'valid_search.csv', search, (
        'name', 'kind', 'params', 'valid_mrr_at_5', 'numerator', 'denominator',
        'hits_at', 'selection_mode', 'selection_mrr_at_5', 'fold_reports',
    ))
    ablation = model.ablation(train_pubs, valid_pubs, visible, spec, seed)
    write_csv(target / 'ablation.csv', ablation,
              ('group', 'dropped_features', 'valid_mrr_at_5', 'delta', 'numerator', 'denominator'))
    pairs = pa.table({
        **{name: x[:, i] for i, name in enumerate(FEATURES)},
        'target': y, 'query_group': groups,
        'source': pa.array(sources, type=pa.string()),
    })
    pq.write_table(pairs, target / 'train_pairs.parquet')
    return ranker


def predict(ranker: model.Ranker, publications: dict, partitions: dict,
            labels: dict, directory: Path) -> dict:
    """Rank every entry of partitioned publications and persist a resumable table."""
    rankings = model.predict(ranker, [p for aid, p in sorted(publications.items()) if aid in partitions])
    rows = exports.prediction_rows(publications, partitions, labels, rankings)
    pq.write_table(pa.Table.from_pylist(rows, schema=exports.PREDICTIONS_SCHEMA),
                   directory / 'rankings.parquet')
    return rankings


def evaluate(config: RunConfig, rankings: dict, labels: dict, partitions: dict,
             members: dict, publications: dict, directory: Path) -> dict:
    """Reserve a test evaluation in history, score it once, and save result slices."""
    output = directory / 'evaluation.json'
    if output.exists():
        return read_json(output)
    history_path = config.output / 'test_history.json'
    history = read_json(history_path)
    test_ids = sorted(aid for aid, part in partitions.items() if part == Partition.TEST)
    viewed = {aid for record in history for aid in record['publications']}
    if viewed.intersection(test_ids):
        raise ValueError('Test publications were already evaluated; create a fresh split')
    history.append({'experiment_id': directory.name, 'publications': test_ids,
                    'timestamp': datetime.now(timezone.utc).isoformat()})
    write_json(history_path, history)
    reports = {p.value: metrics.evaluate(rankings, labels, partitions, members, p)
               for p in (Partition.VALID, Partition.TEST)}
    write_csv(directory / 'test_entries.csv', reports['test']['entries'],
              ('arxiv_id', 'citation_key', 'member', 'source', 'truth', 'rank', 'rr'))
    write_json(directory / 'errors.json', metrics.error_analysis(
        reports['test']['entries'], publications, rankings))
    write_json(output, reports)
    return reports


def export(publications: dict, partitions: dict, labels: dict, rankings: dict,
           members: dict, directory: Path) -> dict:
    """Export and validate the final per-member prediction tables."""
    if not (directory / 'predictions_manifest.json').exists():
        exports.write_predictions(exports.prediction_rows(publications, partitions, labels, rankings),
                                  directory, members)
    report = exports.validate_predictions(directory, publications, partitions, labels)
    write_json(directory / 'validation_report.json', report)
    if not report['passed']:
        raise ValueError(f'Prediction validation failed: {report}')
    return report


def _identity(config: RunConfig, corpus: Corpus, pools: pooling.Pools, mode: str) -> dict:
    effective = asdict(config)
    effective['manual_sha256'] = {m: [sha256(p) for p in s.manual_labels]
                                for m, s in sorted(config.members.items())}
    effective['model_sha256'] = sha256(config.model_config) if config.model_config else None
    encoded = json.dumps(effective, sort_keys=True, default=str).encode()
    return {'config_fingerprint': hashlib.sha256(encoded).hexdigest(),
            'corpus_fingerprint': corpus.fingerprint(), 'pools_sha256': pools.sha256, 'mode': mode,
            'config_path': str(config.source) if config.source else None,
            'config_sha256': sha256(config.source) if config.source else None}


def _restore(stage: str, directory: Path):
    if stage == 'label':
        rows = pq.read_table(directory / 'labels.parquet').to_pylist()
        values = [Label(**{**r, 'source': Source(r['source']), 'status': Status(r['status'])}) for r in rows]
        return {v.key: v for v in values}
    if stage == 'split':
        doc = read_json(directory / 'split_manifest.json')
        return splitting.Split({k: Partition(v) for k, v in doc['partitions'].items()},
                               doc['picks'], doc['seed'], doc['criteria'])
    if stage == 'train':
        return joblib.load(directory / 'model' / 'model.joblib')
    if stage == 'predict':
        return {(r['arxiv_id'], r['citation_key']): [r[f'cand_{i}'] for i in range(1, 6)]
                for r in pq.read_table(directory / 'rankings.parquet').to_pylist()}
    return read_json(directory / {'prepare': 'inputs.json', 'evaluate': 'evaluation.json',
                                  'export': 'validation_report.json'}[stage])


def run(config: RunConfig, *, experiment_id: str | None = None,
        mode: str = 'dev', until: str | None = None) -> dict:
    """Execute stages in order or resume an unchanged, checkpointed experiment."""
    if mode not in ('dev', 'release') or (until is not None and until not in STAGES):
        raise ValueError('Invalid mode or stop stage')
    experiment_id = component(experiment_id or datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    corpus = load_corpus(config)
    pools = pooling.load_pools(config.pools, corpus)
    directory = config.output / experiment_id
    identity = _identity(config, corpus, pools, mode)
    manifest_path = directory / 'run_manifest.json'
    if manifest_path.exists():
        manifest = read_json(manifest_path)
        if any(manifest.get(k) != v for k, v in identity.items()):
            raise ValueError('Experiment config/corpus fingerprint differs; choose a new experiment_id')
    else:
        if directory.exists() and any(directory.iterdir()):
            raise FileExistsError(f'Experiment directory is not empty: {directory}')
        manifest = {**identity, 'experiment_id': experiment_id, 'snapshot': config.snapshot,
                    'code_commit': code_commit(), 'seed': config.seed, 'stage_timings': {},
                    'completed_stages': [], 'versions': {n: version(n) for n in (
                        'numpy', 'pyarrow', 'scikit-learn', 'rapidfuzz', 'joblib')}}
    state = {}
    members = {aid: pub.member for aid, pub in corpus.publications.items()}
    calls = {
        'prepare': lambda: prepare(config, corpus, directory),
        'label': lambda: label(config, corpus, pools, directory, mode),
        'split': lambda: split(config, pools, state['label'], members, directory, mode),
        'train': lambda: train(config, corpus.publications, state['split'].partitions, state['label'], directory),
        'predict': lambda: predict(state['train'], corpus.publications, state['split'].partitions, state['label'], directory),
        'evaluate': lambda: evaluate(config, state['predict'], state['label'], state['split'].partitions,
                                     members, corpus.publications, directory),
        'export': lambda: export(corpus.publications, state['split'].partitions, state['label'],
                                state['predict'], members, directory),
    }
    manifest['status'] = 'running'
    write_json(manifest_path, manifest)
    try:
        for stage in STAGES:
            if stage in manifest['completed_stages']:
                state[stage] = _restore(stage, directory)
            else:
                started = time.perf_counter()
                state[stage] = calls[stage]()
                manifest['stage_timings'][stage] = time.perf_counter() - started
                manifest['completed_stages'].append(stage)
                write_json(manifest_path, manifest)
            if stage == until:
                break
        manifest['status'] = 'complete' if 'export' in manifest['completed_stages'] else 'stopped'
        manifest.pop('error', None)
    except Exception as error:
        manifest.update(status='failed', error=str(error))
        raise
    finally:
        write_json(manifest_path, manifest)
    return manifest
