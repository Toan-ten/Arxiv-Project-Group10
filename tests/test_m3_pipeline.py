"""Tiny two-member group snapshots; no local production data or network."""
from __future__ import annotations

import csv
import json
from dataclasses import replace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from scripts.m3 import build_pools_from_sheets, main
from src.m3 import data, pipeline
from src.m3.analysis import analysis_numbers
from src.m3.artifacts import read_json, sha256, write_json
from src.m3.config import load_run_config
from src.m3.data import load_corpus
from src.m3.labels import MANUAL_FIELDS, write_manual_template
from src.m3.release import verify_release
from src.m3.schemas import canonical_schemas


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    """Use real member ID ranges, restricted to 40 positions for a tiny quota."""
    scopes = {m: set(sorted(ids)[:40]) for m, ids in data.member_scopes().items()
              if m in ('24120035', '24120260')}
    monkeypatch.setattr(data, 'member_scopes', lambda *_: scopes)
    cfg = {'snapshot': 'synthetic-two-member', 'pools': 'pools.json', 'output': 'runs',
           'seed': 17, 'members': {}}
    for member, scope in scopes.items():
        rows = {name: [] for name in canonical_schemas()}
        for aid in sorted(scope)[:9]:
            rows['papers'].append({'arxiv_id': aid, 'title': 'Synthetic citing publication'})
            rows['elements'].append({'arxiv_id': aid, 'element_id': aid + '-root',
                                     'kind': 'document', 'content': 'Synthetic source'})
            rows['hierarchy'].append({'arxiv_id': aid, 'element_id': aid + '-root',
                                      'parent_id': aid + '-root', 'version': 1})
            for i, title in enumerate(('Graph learning for citations', 'Quantum gravity theory')):
                rows['references'].append({'arxiv_id': aid, 'ref_arxiv_id': f'2001.{i:05}',
                    'ref_title': title, 'ref_authors': ['Alice Smith'], 'ref_submission_date': '2020-01-01'})
            for i in range(22):
                rows['bibtex'].append({'arxiv_id': aid, 'citation_key': f'k{i:02}',
                    'entry_type': 'article', 'title': 'Graph learning for citations' if i < 20 else None,
                    'authors': ['A. Smith'], 'year': 2020})
        source = {'manual_labels': f'{member}/manual.csv'}
        for name, schema in canonical_schemas().items():
            directory = tmp_path / member / name
            directory.mkdir(parents=True)
            pq.write_table(pa.Table.from_pylist(rows[name], schema=schema), directory / 'part.parquet')
            source[name] = f'{member}/{name}'
        cfg['members'][member] = source
    path = tmp_path / 'config.json'
    write_json(path, cfg)
    config = load_run_config(path)
    corpus = load_corpus(config)
    for member, source in config.members.items():
        pubs = corpus.of_member(member)[:5]
        write_manual_template(source.manual_labels[0], pubs)
        with source.manual_labels[0].open(newline='') as stream:
            rows = list(csv.DictReader(stream))
        for row in rows:
            i = int(row['citation_key'][1:])
            row.update(groundtruth_arxiv_id='2001.00000' if i < 20 else 'NO_MATCH' if i == 20 else 'UNRESOLVED',
                       reviewer='Synthetic reviewer', evidence='Synthetic title and author comparison')
        with source.manual_labels[0].open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=MANUAL_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
    build_pools_from_sheets(config, [s.manual_labels[0] for s in config.members.values()], config.pools)
    return config


def test_end_to_end_resume_determinism_history_release_and_analysis(snapshot, tmp_path, monkeypatch):
    config = snapshot
    root = config.output / 'first'
    assert pipeline.run(config, experiment_id='first', until='split')['status'] == 'stopped'
    assert read_json(config.output / 'test_history.json') == []
    original_select = pipeline.model.select_model

    def selection_guard(train, valid, labels, *args):
        allowed = {p.arxiv_id for p in train + valid}
        assert {k[0] for k in labels} <= allowed
        return original_select(train, valid, labels, *args)

    monkeypatch.setattr(pipeline.model, 'select_model', selection_guard)
    manifest = pipeline.run(config, experiment_id='first')
    assert manifest['status'] == 'complete' and manifest['completed_stages'] == list(pipeline.STAGES)
    for name in ('inputs.json', 'labels.parquet', 'quota.json', 'split_manifest.json', 'split_summary.csv',
                 'model/model.joblib', 'model/model_config.json', 'model/valid_search.csv',
                 'model/ablation.csv', 'model/train_pairs.parquet', 'evaluation.json',
                 'test_entries.csv', 'errors.json', 'validation_report.json'):
        assert (root / name).is_file(), name
    assert read_json(root / 'validation_report.json')['passed']
    report = read_json(root / 'evaluation.json')
    assert report['test']['official']['denominator'] == 80
    assert report['test']['official']['numerator'] == 80
    history = read_json(config.output / 'test_history.json')
    assert len(history) == 1 and history[0]['experiment_id'] == 'first'
    assert len(history[0]['publications']) == 4
    before = (root / 'evaluation.json').read_bytes()
    pipeline.run(config, experiment_id='first')
    assert read_json(config.output / 'test_history.json') == history
    assert (root / 'evaluation.json').read_bytes() == before
    # A fresh history is necessary to reproduce the same partitions and metrics.
    other = replace(config, output=tmp_path / 'reproduction')
    pipeline.run(other, experiment_id='second')
    assert read_json(other.output / 'second' / 'evaluation.json') == report
    receipts = read_json(root / 'predictions_manifest.json')
    second = read_json(other.output / 'second' / 'predictions_manifest.json')
    assert receipts == second
    pipeline.run(config, experiment_id='next', until='split')
    choices = read_json(config.output / 'next' / 'split_manifest.json')['partitions']
    assert all(choices[aid] == 'train' for aid in history[0]['publications'])
    pipeline.run(config, experiment_id='next')
    assert len(read_json(config.output / 'test_history.json')) == 2
    for member in config.members:
        release = tmp_path / f'release-{member}'
        assert main(['release', '--config', str(config.source), '--run', str(root),
                     '--member', member, '--output', str(release)]) == 0
        assert verify_release(release)['passed']
        assert main(['verify-release', str(release)]) == 0
    numbers = analysis_numbers(root)
    split = read_json(root / 'split_manifest.json')['partitions']
    ntrain = sum(v == 'train' for v in split.values())
    assert numbers['feature_distributions']['title_exact']['positive']['count'] == 20 * ntrain
    assert numbers['test_official'] == report['test']['official']
    assert len(numbers['valid_model_comparison']) == 13
    from src.m3.analysis import analyze
    try:
        import matplotlib  # noqa: F401
    except ImportError:
        with pytest.raises(RuntimeError, match='matplotlib'):
            analyze(root)
        assert read_json(root / 'analysis' / 'analysis_summary.json') == numbers
    else:
        analyze(root)
        assert len(list((root / 'analysis').glob('*.png'))) == 6
        first = {p.name: sha256(p) for p in (root / 'analysis').glob('*.png')}
        analyze(root)
        assert {p.name: sha256(p) for p in (root / 'analysis').glob('*.png')} == first


def test_locked_model_does_not_search(snapshot, tmp_path, monkeypatch):
    pipeline.run(snapshot, experiment_id='search', until='train')
    locked = replace(snapshot, model_config=snapshot.output / 'search' / 'model' / 'model_config.json')

    def forbidden(*args, **kwargs):
        raise AssertionError('locked run must not search')

    monkeypatch.setattr(pipeline.model, 'select_model', forbidden)
    pipeline.run(locked, experiment_id='locked', until='train')
    model = read_json(locked.output / 'locked' / 'model' / 'model_config.json')
    assert model['extra'] == {'fit_partition': 'train', 'locked': True,
                              'selection_mode': 'locked', 'selection_folds': 0}
    rows = list(csv.DictReader((locked.output / 'locked' / 'model' / 'valid_search.csv').open()))
    assert len(rows) == 1


def test_release_quota_blocks_and_dev_is_provisional(snapshot, tmp_path):
    for source in snapshot.members.values():
        with source.manual_labels[0].open(newline='') as stream:
            rows = list(csv.DictReader(stream))
        # Keep complete sheets, but make the fifth manual paper have 19 matches.
        aid = sorted({r['arxiv_id'] for r in rows})[-1]
        next(r for r in rows if r['arxiv_id'] == aid and r['citation_key'] == 'k00')['groundtruth_arxiv_id'] = 'NO_MATCH'
        with source.manual_labels[0].open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=MANUAL_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
    with pytest.raises(ValueError, match='quota'):
        pipeline.run(snapshot, experiment_id='release-blocked', mode='release')
    assert read_json(snapshot.output / 'release-blocked' / 'run_manifest.json')['status'] == 'failed'
    assert not (snapshot.output / 'release-blocked' / 'model').exists()
    pipeline.run(snapshot, experiment_id='provisional', until='label')
    assert read_json(snapshot.output / 'provisional' / 'quota.json')['provisional']
    assert main(['check-labels', '--config', str(snapshot.source)]) == 1


@pytest.mark.parametrize('change', ['seed', 'corpus', 'sheet', 'pools'])
def test_experiment_reuse_refuses_changed_inputs(snapshot, change):
    pipeline.run(snapshot, experiment_id='immutable', until='prepare')
    if change == 'seed':
        snapshot = replace(snapshot, seed=999)
    elif change == 'corpus':
        path = next(iter(snapshot.members.values())).bibtex / 'part.parquet'
        table = pq.read_table(path)
        rows = table.to_pylist()
        rows[0]['title'] = 'Changed snapshot content'
        pq.write_table(pa.Table.from_pylist(rows, schema=table.schema), path)
    elif change == 'sheet':
        path = next(iter(snapshot.members.values())).manual_labels[0]
        path.write_text(path.read_text().replace('Synthetic reviewer', 'Changed reviewer'))
    else:
        doc = read_json(snapshot.pools)
        doc['created_at'] = 'changed'
        write_json(snapshot.pools, doc)
    before = (snapshot.output / 'immutable' / 'run_manifest.json').read_bytes()
    with pytest.raises(ValueError, match='fingerprint'):
        pipeline.run(snapshot, experiment_id='immutable')
    assert (snapshot.output / 'immutable' / 'run_manifest.json').read_bytes() == before


def test_cli_review_hints_escaping_and_no_overwrite(snapshot, tmp_path):
    aid = load_corpus(snapshot).of_member('24120260')[0].arxiv_id
    out = tmp_path / 'review'
    assert main(['review', '--config', str(snapshot.source), '--publications', aid, '--output', str(out)]) == 0
    from src.m3.review import build_payload, write_review
    payload = build_payload(out)
    entry = payload['papers'][0]['entries'][0]
    assert len(entry['candidates']) == 2
    assert entry['suggestion']['ref_arxiv_id'] == '2001.00000'
    assert entry['prefill']['groundtruth_arxiv_id'] == ''
    assert main(['check-labels', '--config', str(snapshot.source)]) == 0
    pub = load_corpus(snapshot).publications[aid]
    entries = tuple({**e, 'title': '</script><b>unsafe</b>'} for e in pub.entries)
    write_review([replace(pub, entries=entries)], tmp_path / 'escaped', title='<script>')
    html = (tmp_path / 'escaped' / 'review.html').read_text()
    embedded = html.split('<script id="data" type="application/json">', 1)[1].split('</script>', 1)[0]
    assert json.loads(embedded)['papers'][0]['entries'][0]['title'] == '</script><b>unsafe</b>'
    assert '&lt;script&gt;' in html
    with pytest.raises(FileExistsError):
        write_review([pub], out)
    with pytest.raises(SystemExit) as error:
        main(['pools', '--config', str(snapshot.source), '--manual-from',
              *[str(s.manual_labels[0]) for s in snapshot.members.values()], '--output', str(snapshot.pools)])
    assert error.value.code == 1


def test_automatic_quota_cannot_be_reduced_in_pool_file(snapshot):
    doc = read_json(snapshot.pools)
    for spec in doc['members'].values():
        spec['automatic'] = spec['automatic'][:2]
        spec['automatic_required'] = 2
    write_json(snapshot.pools, doc)
    with pytest.raises(ValueError, match='automatic pool requires 4'):
        pipeline.run(snapshot, experiment_id='invalid-auto', until='label')


def test_successful_release_mode_and_interrupted_test_protection(snapshot, monkeypatch):
    pipeline.run(snapshot, experiment_id='official', mode='release', until='predict')
    root = snapshot.output / 'official'
    original = pipeline.metrics.evaluate
    calls = []

    def interrupted(*args, **kwargs):
        calls.append(args[-1])
        raise RuntimeError('simulated interruption')

    monkeypatch.setattr(pipeline.metrics, 'evaluate', interrupted)
    with pytest.raises(RuntimeError, match='interruption'):
        pipeline.run(snapshot, experiment_id='official', mode='release')
    assert len(read_json(snapshot.output / 'test_history.json')) == 1
    assert not (root / 'evaluation.json').exists()
    monkeypatch.setattr(pipeline.metrics, 'evaluate', original)
    with pytest.raises(ValueError, match='already evaluated'):
        pipeline.run(snapshot, experiment_id='official', mode='release')
    assert len(calls) == 1
    result = pipeline.run(snapshot, experiment_id='fresh-official', mode='release')
    assert result['status'] == 'complete'
    assert len(read_json(snapshot.output / 'test_history.json')) == 2


def test_feature_report_train_only_and_rebuild(snapshot):
    from scripts.m3_feature_report import write_feature_report

    pipeline.run(snapshot, experiment_id='feat-rep', until='train')
    root = snapshot.output / 'feat-rep'
    direct = write_feature_report(root)
    assert direct['rebuilt_from_corpus'] is False
    assert direct['partition'] == 'train'
    assert (root / 'analysis' / 'feature_report.csv').is_file()
    assert (root / 'analysis' / 'feature_report.json').is_file()

    split = read_json(root / 'split_manifest.json')['partitions']
    ntrain = sum(v == 'train' for v in split.values())
    assert direct['counts']['all']['n_positive'] == 20 * ntrain
    assert direct['counts']['manual']['n_pairs'] > 0
    assert direct['counts']['auto']['n_pairs'] > 0

    (root / 'model' / 'train_pairs.parquet').unlink()
    rebuilt = write_feature_report(root)
    assert rebuilt['rebuilt_from_corpus'] is True
    assert rebuilt['counts'] == direct['counts']
    assert rebuilt['by_feature'] == direct['by_feature']
