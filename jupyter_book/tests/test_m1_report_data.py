"""Kiểm tra tập nền và tính nhất quán giữa các artifact hiển thị M1."""
import csv
import gzip
import io
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'report_book' / 'data'
MEMBERS = ['24120010', '24120035', '24120232', '24120260']
RUNTIMES = {'24120010': '1fb4f6f', '24120035': 'f08804f', '24120232': '1fb4f6f', '24120260': '1fb4f6f'}


def read_text(name):
    path = DATA / name
    if path.suffix == '.gz':
        return gzip.decompress(path.read_bytes()).decode('utf-8')
    return path.read_text(encoding='utf-8')


def read_json(name):
    return json.loads(read_text(name))


def read_csv(name):
    return list(csv.DictReader(io.StringIO(read_text(name))))


def test_final_scope_has_four_official_members_on_pinned_runtimes():
    summary = read_json('m1_summary.json')
    assert summary['status'] == 'COMPLETE' and not summary['provisional']
    assert not summary['missing_members'] and not summary['invalid_members']
    for mssv in MEMBERS:
        member = summary['members'][mssv]
        assert member['status'] == 'VALID' and member['is_official']
        assert member['provenance']['runtime'].startswith(RUNTIMES[mssv])
        assert member['assigned_positions'] == 5000
    for key in ['assigned', 'papers', 'reference_rows', 'versions', 'crawl_success', 'references_complete']:
        assert summary['group']['counts'][key] == sum(summary['members'][m]['counts'][key] for m in MEMBERS)
    check = read_json('m1_group_tables_check.json')
    assert check['problems'] == []
    assert check['totals']['papers'] == summary['group']['counts']['papers']
    assert check['totals']['references'] == summary['group']['counts']['reference_rows']


def test_distributions_cover_papers_and_versions_in_each_scope():
    summary = read_json('m1_summary.json')
    rows = read_csv('m1_distributions.csv.gz')
    scopes = {**summary['members'], 'GROUP': summary['group']}
    for scope, member in scopes.items():
        for metric, key in [('versions_per_paper', 'existing'), ('version_status', 'versions')]:
            actual = sum(int(r['count']) for r in rows if r['mssv'] == scope and r['metric'] == metric)
            assert actual == member['counts'][key]


def test_benchmark_sessions_and_timeline_agree():
    bench = read_json('m1_benchmark.json.gz')
    sessions = bench['sessions']
    table = read_csv('m1_benchmark_sessions.csv')
    assert {(s['mssv'], s['session_id']) for s in sessions} == {(s['mssv'], s['session_id']) for s in table}
    for row in read_csv('m1_crawl_timeline.csv'):
        if row['phase'] != 'discovery' and row['sessions']:
            assert int(row['sessions']) == sum(
                s['mssv'] == row['mssv'] and s['phase'] == row['phase'] for s in sessions)
    for key in ['sampled_peak_rss_bytes', 'sampled_peak_system_ram_bytes']:
        assert bench['group'][key] == max(s[key] for s in sessions if s['in_benchmark_scope'] and s[key] is not None)
    assert bench['status'] == 'COMPLETE'
    assert bench['group']['end_to_end_wall_seconds'] > 0
    assert not any(s['blocking_flags'] for s in sessions if s['in_benchmark_scope'])
    assert bench['group']['processed_papers'] == 20000


def test_archive_listing_has_three_files_per_cohort_package():
    rows = [r for r in read_csv('m1_archive_listing.csv') if r['final_output'] == 'True']
    for mssv in MEMBERS:
        names = {r['name'] for r in rows if r['mssv'] == mssv}
        assert len(names) == 300
        assert all(re.fullmatch(r'cohort_\d{4}_(corpus|bbl_artifacts)\.(tar\.gz|manifest\.json|tar\.gz\.sha256)', n)
                   for n in names)


def test_published_outputs_hide_local_paths_and_student_numbers():
    for path in DATA.glob('m1_*'):
        assert '/home/' not in read_text(path.name)
    for name in ['06-statistics', '07-benchmark', '08-parameters']:
        notebook = json.loads((ROOT / 'report_book' / 'm1' / f'{name}.ipynb').read_text(encoding='utf-8'))
        for cell in notebook['cells']:
            if cell['cell_type'] == 'markdown':
                visible = ''.join(cell['source'])
            else:
                assert cell['execution_count'] is not None
                assert 'remove-input' in cell['metadata'].get('tags', [])
                visible = json.dumps(cell.get('outputs', []), ensure_ascii=False)
                assert all(o['output_type'] != 'error' for o in cell.get('outputs', []))
            assert not re.search(r'24120(?:010|035|232|260)', visible)
            assert '/home/' not in visible
