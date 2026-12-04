"""Đối chiếu toàn bộ luồng notebook với golden sinh từ runtime S0."""
from __future__ import annotations

import fcntl
import gzip
import importlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys

import pytest

GOLDEN = Path(__file__).with_name('golden')


def execute_fixture(output):
    helper = Path(__file__).with_name('m1_golden_fixture.py')
    env = os.environ.copy()
    env['PYTHONHASHSEED'] = '0'
    env['PYTHONPATH'] = os.pathsep.join((str(helper.parent / 'offline_runtime'), str(helper.parents[1])))
    # Khóa chỉ bảo vệ fixture tên cố định, không liên quan lock corpus production.
    with open('/tmp/m1-s0-golden.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        completed = subprocess.run([sys.executable, str(helper), str(output)],
                                   cwd=helper.parents[1], env=env, capture_output=True,
                                   text=True, timeout=120)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return json.loads(output.read_text())


@pytest.fixture(scope='module')
def observed(tmp_path_factory):
    root = tmp_path_factory.mktemp('m1-golden')
    return [execute_fixture(root / f'run-{index}.json') for index in range(2)]


_SUM_ROUNDOFF_FIELDS = {
    'results[3].benchmark.assigned_paper_timings.average_seconds',
    'results[3].benchmark.average_assigned_paper_seconds',
    'results[3].benchmark.paper_timings.average_seconds',
}


def assert_results_equal(actual, expected, path='results'):
    """Chỉ cho phép sai khác làm tròn ở ba số trung bình trên Python 3.11/3.12."""
    assert type(actual) is type(expected), path
    if isinstance(expected, dict):
        assert actual.keys() == expected.keys(), path
        for key in expected:
            assert_results_equal(actual[key], expected[key], f'{path}.{key}')
    elif isinstance(expected, list):
        assert len(actual) == len(expected), path
        for index, (left, right) in enumerate(zip(actual, expected)):
            assert_results_equal(left, right, f'{path}[{index}]')
    elif path in _SUM_ROUNDOFF_FIELDS:
        assert math.isclose(actual, expected, rel_tol=0, abs_tol=1e-12), path
    else:
        assert actual == expected, path


def test_notebook_outputs_match_current_runtime_golden(observed):
    with gzip.open(GOLDEN / 'm1_notebook.json.gz', 'rt', encoding='utf-8') as handle:
        expected = json.load(handle)
    actual = observed[0]
    assert actual.keys() == expected.keys()
    assert actual['files'].keys() == expected['files'].keys()
    # Chỉ rõ đường dẫn lỗi thay vì in snapshot lớn khi một byte thay đổi.
    for path, record in expected['files'].items():
        assert actual['files'][path] == record, path
    for key in ('stdout', 'write_order', 'http_calls'):
        assert actual[key] == expected[key], key
    assert_results_equal(actual['results'], expected['results'])


def test_golden_regeneration_is_deterministic(observed):
    assert observed[0] == observed[1]


INVENTORY = json.loads((GOLDEN / 'm1_import_inventory.json').read_text())


@pytest.mark.parametrize('module,symbol', INVENTORY['imports'])
def test_m2_m3_m1_import_compatibility(module, symbol):
    imported = importlib.import_module(module)
    if symbol:
        assert hasattr(imported, symbol), f'{module}.{symbol}'


def test_public_facades_keep_current_signatures_and_function_identity():
    import inspect
    from src import m1_phases, m1_workflow
    expected = json.loads((GOLDEN / 'm1_public_api.json').read_text())
    for name, signature in expected.items():
        value = getattr(m1_phases, name)
        assert str(inspect.signature(value)) == signature, name
        assert getattr(m1_workflow, name) is value, name


def test_fixture_reaches_required_behavior_branches(observed):
    snapshot = observed[0]
    files = snapshot['files']
    source_statuses = {}
    for path, record in files.items():
        if path.startswith('local/') and path.endswith('/manifest.json'):
            manifest = record['json']
            source_statuses[manifest['arxiv_id']] = {
                name: version['status'] for name, version in manifest['versions'].items()}
    assert source_statuses['2501.02642'] == {'v1': 'success', 'v2': 'success'}
    for aid, status in [('2501.02643', 'withdrawn_version'),
                        ('2501.02644', 'no_tex_source'),
                        ('2501.02645', 'unsafe_archive'),
                        ('2501.02646', 'size_limit')]:
        assert source_statuses[aid] == {'v1': status}
    assert sum(not versions for versions in source_statuses.values()) == 192
    rules = {record['json']['result']['identity_conflict']['rule']
             for path, record in files.items()
             if '/s2/' in path and path.endswith('/metadata.json')
             and record['json']['result'].get('identity_conflict')}
    assert rules == {'s2_foreign_arxiv_record_v1', 's2_other_arxiv_record_v1'}
    assert any('/02_bbl_artifacts/bbl-exception-v1/' in path and path.endswith('/paper.bbl')
               for path in files)
    first, resumed = snapshot['results'][1:3]
    assert first['stopped'] and first['stop_reason']['http_status'] == 429
    assert not resumed['stopped']
    assert resumed['metadata_complete'] == resumed['references_complete'] == 200
    assert snapshot['results'][-2]['manifest']['rows'] == {'papers': 8, 'references': 5}
    assert snapshot['results'][-1]['raised'] == 'M1PhaseError'
    validation = snapshot['results'][3]
    assert validation['benchmark']['data_signature'] == validation['evidence_fingerprint']['sha256']
    assert ['audit', 0] not in validation['benchmark']['missing_stages']


def test_fixture_writes_only_numbered_drive_layout(observed):
    """Mọi tệp Drive của thành viên nằm trong thư mục đánh số, .locks hoặc README.md."""
    allowed = ('00_inputs/', '01_archives/', '02_bbl_artifacts/', '03_sessions/',
               '04_arxiv_batches/', '05_checkpoints/', '06_validation/', '07_tables/',
               '.locks/', 'README.md')
    member = [path.split('/', 2)[2] for path in observed[0]['files']
              if path.startswith('drive/24120260/')]
    assert member and all(path.startswith(allowed) for path in member)
