"""Strict benchmark JSON boundary, typed diagnostics and legacy checkpoint resume."""
import importlib.util
import json
from pathlib import Path
import shutil
import socket
import subprocess
import tarfile
from unittest.mock import Mock

import pytest

from scripts import m2_colab_benchmark as bench
from scripts import m2_colab_export as export
from scripts import m2_colab_recovery as recovery
from src.m2 import runner
from tests.test_m2_colab_export import fixture_archive

REPO = Path(__file__).resolve().parents[1]
OLD_RUNTIME = '85b774d307805a8c091c7e6bf2887d346902f1e5'


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError('Network forbidden')
    monkeypatch.setattr(socket.socket, 'connect', blocked)
    monkeypatch.setattr(socket, 'create_connection', blocked)
    monkeypatch.setattr(runner, 'VersionExecutor', lambda seconds: lambda ver, func, args: func(*args))
    current = subprocess.check_output(['git', '-C', str(REPO), 'rev-parse', 'HEAD'], text=True).strip()
    monkeypatch.setattr(bench, 'verify_runtime', lambda c: dict(parser_sha=c['release_commit'],
        parser_source_commit=bench.PARSER_SOURCE_COMMIT, parser_fingerprint=bench.PARSER_FINGERPRINT))
    archives = tmp_path / 'archives'
    archives.mkdir()
    for number in (33, 34):
        corpus, folder, name, _ = fixture_archive(tmp_path / f'fixture-{number}', number=number, student='24120010')
        if number == 34:
            paper = next(corpus.iterdir())
            source = paper / 'v1/main.tex'
            source.write_text(source.read_text(encoding='utf8').replace('Preserved',
                r'Before rule.\hrule height 1pt width 4pt Preserved'), encoding='utf8')
            for filename in ('manifest.json', 'metadata.json'):
                path = paper / filename
                metadata = export.read(path)
                metadata['versions']['v1']['file_checksums']['main.tex'] = export.sha(source)
                path.write_bytes(export.encoded(metadata))
            archive = folder / (name + '.tar.gz')
            with tarfile.open(archive, 'w:gz') as stream:
                stream.add(paper, arcname=paper.name)
            path = folder / (name + '.manifest.json')
            manifest = export.read(path)
            manifest['archive_sha256'] = export.sha(archive)
            path.write_bytes(export.encoded(manifest))
            (folder / (name + '.tar.gz.sha256')).write_text(export.sha(archive) + '  ' + archive.name, encoding='utf8')
        for path in folder.iterdir():
            shutil.copy2(path, archives / path.name)
    return dict(repo=str(REPO), release_commit=current, start_cohort=33, end_cohort=34,
        input_drive_dir=str(archives), output_drive_dir=str(tmp_path / 'benchmark'),
        scratch=str(tmp_path / 'scratch'), cohorts_per_batch=50, auto_continue=True)


def hashes(root):
    return {p.relative_to(root).as_posix(): export.sha(p) for p in root.rglob('*') if p.is_file()}


def test_fresh_dimensions_run_audits_before_completion(campaign, monkeypatch):
    config = campaign | dict(start_cohort=34)
    _, root, _ = bench.paths(config)
    marker = root / 'completed/cohort_0034_corpus.json'
    captured = {}
    original_run, original_audit = runner.run, recovery.audit_attempt
    def observed_run(*args, **kwargs):
        attempt = original_run(*args, **kwargs)
        captured['raw'] = attempt
        return attempt
    def observed_audit(attempt, *args, **kwargs):
        assert not marker.exists()
        captured['audited'] = attempt
        result = original_audit(attempt, *args, **kwargs)
        assert result['verified'] and not marker.exists()
        return result
    monkeypatch.setattr(runner, 'run', observed_run)
    monkeypatch.setattr(recovery, 'audit_attempt', observed_audit)
    result = bench.operate(config, 'smoke')
    assert result['summary']['benchmark_complete'] and marker.is_file()
    raw, audited = captured['raw'], captured['audited']
    dimensions = lambda a: next(m['dimensions'] for m in a['versions_detail'][0]['layout_metadata'] if m['command'] == 'hrule')
    assert dimensions(raw) == [('height', '1pt'), ('width', '4pt')]
    assert dimensions(audited) == [['height', '1pt'], ['width', '4pt']]
    assert runner.encoded(raw) == runner.encoded(audited)
    native = Path(audited['run_root'])
    payload = export.read(next((native / 'papers').glob('*/result.json')))['payload']
    text = ' '.join(n['content'] or '' for n in payload['elements'])
    assert 'Before rule.' in text and 'Preserved' in text and '$x=y$' in text and r'\cite{k}' in text
    assert payload['bibtex'][0]['title'] == 'Evidence'
    persisted = export.read(next((root / 'native_evidence').glob('*.json')))
    assert persisted == audited


@pytest.mark.parametrize('mutation,message', [
    ('parquet_checksum', 'Parquet checksum mismatch'),
    ('checkpoint_checksum', 'Paper checkpoint checksum mismatch'),
    ('provenance', 'Run provenance mismatch'),
    ('own_version_bibliography', 'Citation lacks bibliography evidence in its own version'),
    ('citation_alias', 'Citation lacks bibliography evidence in its own version'),
    ('root_value', 'Attempt differs from checkpoints'),
    ('dimension_value', 'Attempt differs from checkpoints'),
])
def test_json_boundary_retains_integrity_guards(campaign, monkeypatch, mutation, message):
    config = campaign | dict(start_cohort=34)
    _, root, _ = bench.paths(config)
    original = runner.run
    def damaged(*args, **kwargs):
        attempt = original(*args, **kwargs)
        native = Path(attempt['run_root'])
        if mutation == 'parquet_checksum':
            with (native / 'data/elements/part-00000.parquet').open('ab') as stream:
                stream.write(b'corrupt')
        elif mutation == 'provenance':
            attempt['provenance']['git_commit'] = 'f' * 40
        elif mutation == 'root_value':
            attempt['versions_detail'][0]['root'] = 'different.tex'
        elif mutation == 'dimension_value':
            item = next(m for m in attempt['versions_detail'][0]['layout_metadata'] if m['command'] == 'hrule')
            item['dimensions'][0] = ('height', '99pt')
        else:
            path = next((native / 'papers').glob('*/result.json'))
            envelope = export.read(path)
            if mutation == 'checkpoint_checksum':
                envelope['sha256'] = '0' * 64
            else:
                record = envelope['payload']['versions'][0]
                if mutation == 'own_version_bibliography':
                    envelope['payload']['versions'][1]['bibliography_evidence'] = record['bibliography_evidence']
                    record['bibliography_evidence'] = []
                else:
                    record['citation_aliases'] = {'k': 'other_version_key'}
                envelope['sha256'] = runner.digest(runner.encoded(envelope['payload']))
            path.write_bytes(export.encoded(envelope))
        return attempt
    monkeypatch.setattr(runner, 'run', damaged)
    with pytest.raises(bench.BenchmarkFailure):
        bench.operate(config, 'smoke')
    assert not (root / 'completed/cohort_0034_corpus.json').exists()
    finished = export.read(next((root / 'events').glob('*/finished.json')))
    error = finished['record']['errors'][-1]
    assert message in error['error_message']
    trace = Path(error['traceback_path']).read_text(encoding='utf8')
    assert message in trace
    if mutation in {'root_value', 'dimension_value'}:
        assert 'real_value_mismatch' in trace and '2508.11172' in trace
        assert 'field_path' in trace and 'checkpoint_path' in trace


def test_raw_representation_mismatch_has_precise_diagnostic(campaign):
    corpus, rows, _ = bench.input_for(campaign, bench.paths(campaign)[0], 'cohort_0034_corpus')
    attempt = runner.run(corpus, Path(campaign['output_drive_dir']) / 'probe')
    with pytest.raises(ValueError, match='Attempt differs from checkpoints') as caught:
        bench.audit_native_attempt(attempt, rows, expected_parser_commit=campaign['release_commit'])
    note = '\n'.join(caught.value.__notes__)
    assert 'representation_mismatch' in note and '2508.11172' in note
    assert '$.layout_metadata[0].dimensions[0]' in note
    assert 'tuple' in note and 'list' in note and 'result.json' in note


def test_legacy_85_campaign_resumes_failed_34_without_overwriting_33(campaign, monkeypatch, tmp_path):
    blob = subprocess.check_output(['git', '-C', str(REPO), 'show', OLD_RUNTIME + ':scripts/m2_colab_benchmark.py'])
    modulefile = tmp_path / 'legacy_85.py'
    modulefile.write_bytes(blob)
    spec = importlib.util.spec_from_file_location('legacy_85', modulefile)
    legacy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(legacy)
    old_config = campaign | dict(release_commit=OLD_RUNTIME)
    original_output = subprocess.check_output
    with monkeypatch.context() as patch:
        patch.setattr(legacy, 'verify_runtime', lambda c: dict(parser_sha=OLD_RUNTIME,
            parser_source_commit=bench.PARSER_SOURCE_COMMIT, parser_fingerprint=bench.PARSER_FINGERPRINT))
        def old_head(args, *a, **kw):
            if args[:2] == ['git', '-c'] and args[-2:] == ['rev-parse', 'HEAD']:
                return OLD_RUNTIME + '\n'
            return original_output(args, *a, **kw)
        patch.setattr(subprocess, 'check_output', old_head)
        legacy.operate(old_config, 'smoke')
        _, root, _ = legacy.paths(old_config)
        with pytest.raises(legacy.BenchmarkFailure):
            legacy.operate(old_config, 'run')
    marker33 = root / 'completed/cohort_0033_corpus.json'
    marker34 = root / 'completed/cohort_0034_corpus.json'
    assert marker33.is_file() and not marker34.exists()
    before33 = marker33.read_bytes()
    before_identity = (root / 'benchmark.json').read_bytes()
    before_native = {str(p): export.sha(p) for p in (root / 'native').rglob('result.json')}
    before_parquet = {str(p): export.sha(p) for p in (root / 'native').rglob('*.parquet')}
    config = campaign | dict(benchmark_campaign=str(root), scratch=str(tmp_path / 'new-runtime-scratch'))
    assert bench.paths(config)[1] == root
    monkeypatch.setattr(runner, 'parse_versions', Mock(side_effect=AssertionError('No cached paper may parse again')))
    calls = []
    original_audit = bench.audit_native_attempt
    def audited(attempt, rows, **kwargs):
        name = Path(attempt['run_root']).parent.name
        calls.append((name, attempt['cached_papers']))
        if name == 'cohort_0034_corpus':
            assert not marker34.exists()
        return original_audit(attempt, rows, **kwargs)
    monkeypatch.setattr(bench, 'audit_native_attempt', audited)
    bench.operate(config, 'report')
    result = bench.operate(json.loads(json.dumps(config)), 'run')
    assert result['summary']['benchmark_complete'] and marker34.is_file()
    assert ('cohort_0033_corpus', 0) in calls  # Re-audit its original persisted attempt.
    assert ('cohort_0034_corpus', 1) in calls  # New assembly using native cache.
    assert marker33.read_bytes() == before33 and (root / 'benchmark.json').read_bytes() == before_identity
    assert {str(p): export.sha(p) for p in (root / 'native').rglob('result.json')} == before_native
    assert {str(p): export.sha(p) for p in (root / 'native').rglob('*.parquet')} == before_parquet
    assert export.read(root / export.read(marker33)['payload']['attempt_path'])['provenance']['git_commit'] == OLD_RUNTIME
    assert export.read(root / export.read(marker34)['payload']['attempt_path'])['provenance']['git_commit'] == campaign['release_commit']
    monkeypatch.setattr(bench, 'audit_native_attempt', original_audit)
    monkeypatch.setattr(runner, 'run', Mock(side_effect=AssertionError('All completed cohorts must now skip runner')))
    assert bench.operate(config, 'run')['summary']['benchmark_complete']
