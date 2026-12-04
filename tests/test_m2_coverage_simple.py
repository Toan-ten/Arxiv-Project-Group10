"""Simple notebook orchestration and unchanged native checkpoint safety."""
import ast
import copy
from pathlib import Path
from unittest.mock import Mock
import nbformat
import pytest
from scripts import m2_coverage_colab as m, m2_coverage_simple as simple
from test_m2_coverage_colab import cfg, triplet


@pytest.mark.parametrize('student,start,end', [
    ('24120010',1,50), ('24120035',51,100), ('24120232',101,150), ('24120260',151,200)])
def test_official_member_ranges(student,start,end):
    assert simple.member_range(student)==(start,end)


def test_unknown_member_rejected():
    with pytest.raises(ValueError, match='STUDENT_ID'):simple.member_range('00000000')


@pytest.mark.parametrize('directory',['archives','01_archives'])
def test_configuration_autodiscovers_50_and_defaults_two_workers(tmp_path,directory):
    root=tmp_path/'MyDrive/M1-pipeline-optimization-full/24120232'/directory
    root.mkdir(parents=True)
    for n in range(101,151):
        for suffix in ('.tar.gz','.manifest.json','.tar.gz.sha256'):
            (root/f'cohort_{n:04d}_corpus{suffix}').touch()
    cfg=simple.configure('24120232',tmp_path,tmp_path/'scratch')
    assert cfg['workers']==2 and cfg['start_cohort']==101 and cfg['end_cohort']==150
    assert cfg['input_roots']==[str(root.resolve())]
    assert cfg['runtime_sha']==simple.RUNTIME_SHA and not cfg['local_development']
    assert 'Candidate_Output' in cfg['output_root']
    (root/'cohort_0101_corpus.manifest.json').unlink()
    with pytest.raises(ValueError,match='cohort_0101_corpus.manifest.json'):
        simple.configure('24120232',tmp_path,tmp_path/'scratch')


def test_duplicate_input_cohorts_rejected(tmp_path):
    for name in ('M1-pipeline-optimization-full','M2_ALL_ARCHIVES'):
        root=tmp_path/'MyDrive'/name/'24120010/archives';root.mkdir(parents=True)
        for suffix in ('.tar.gz','.manifest.json','.tar.gz.sha256'):
            (root/('cohort_0001_corpus'+suffix)).touch()
    with pytest.raises(ValueError,match='Duplicate cohort'):simple.discover_inputs(tmp_path,'24120010',1,1)


def test_missing_input_reports_path_and_cohort(tmp_path):
    with pytest.raises(ValueError,match='Missing input.*cohort_0001_corpus'):
        simple.discover_inputs(tmp_path,'24120010',1,1)


def test_shortcut_like_resolved_aliases_do_not_duplicate(tmp_path,monkeypatch):
    real=triplet(tmp_path)
    drive=tmp_path/'drive';canonical=drive/'MyDrive/M1-pipeline-optimization-full/24120010/archives'
    canonical.parent.mkdir(parents=True)
    try:canonical.symlink_to(real,target_is_directory=True)
    except OSError:
        # Windows lacks symlink privilege: still exercise canonical path identity.
        from shutil import copytree
        copytree(real,canonical)
    assert len(simple.discover_inputs(drive,'24120010',1,1))==1


def test_fresh_report_and_finalize_three_tables_no_reparse(cfg,monkeypatch):
    result=m.operate(cfg,'run');ctx=m.context(cfg)
    before={p.relative_to(ctx['campaign']).as_posix():p.read_bytes() for folder in ['completed','checkpoints'] for p in (ctx['campaign']/folder).iterdir()}
    monkeypatch.setattr(m,'publication_worker',Mock(side_effect=AssertionError('No parsing during report/finalize/resume')))
    report=simple.report(cfg)
    assert report['versions']==4 and report['statuses']==result['statuses']
    assert report['bibliography_records']>0 and report['peak_observed_process_tree_rss_bytes']>0
    out=simple.finalize(cfg);root=Path(out['output']);manifest=m.read(root/'manifest.json')
    assert out['dataset_ready'] is False and m.cf.verify_export(root)['rows']==result['rows']
    assert manifest['statuses']=={'strict_success':2,'partial_success':2}
    import zipfile
    with zipfile.ZipFile(root/'raw_and_audit.zip') as evidence:
        assert len(evidence.namelist())==4 and len(set(evidence.namelist()))==4
    hashes={p.name:m.filehash(p) for p in root.iterdir()}
    assert simple.finalize(cfg)['reused'] is True
    assert hashes=={p.name:m.filehash(p) for p in root.iterdir()}
    assert m.operate(cfg,'resume')==result
    assert before=={p.relative_to(ctx['campaign']).as_posix():p.read_bytes() for folder in ['completed','checkpoints'] for p in (ctx['campaign']/folder).iterdir()}


def test_interrupted_cohort_reuses_verified_publication(cfg,monkeypatch):
    original=m.publication_worker;calls=[]
    def stop_second(job):
        if calls:raise KeyboardInterrupt('simulated disconnect')
        calls.append(job['path']);return original(job)
    monkeypatch.setattr(m,'publication_worker',stop_second)
    with pytest.raises(KeyboardInterrupt):m.operate(cfg,'resume')
    ctx=m.context(cfg);checkpoint=next((ctx['campaign']/'checkpoints').glob('*.gz'));old=checkpoint.read_bytes()
    assert not list((ctx['campaign']/'completed').glob('*.json'))
    def missing_only(job):
        assert job['path'] not in calls
        return original(job)
    monkeypatch.setattr(m,'publication_worker',missing_only)
    result=m.operate(cfg,'resume')
    assert result['versions']==4 and checkpoint.read_bytes()==old
    assert m.read(ctx['campaign']/'completed/0001.json')['cache_reused']==1


def test_finalize_missing_cohort_and_stale_lock_rejected(cfg):
    with pytest.raises(ValueError,match='missing 0001'):simple.finalize(cfg)
    m.operate(cfg,'run');ctx=m.context(cfg);lock=ctx['campaign']/'.coverage-first-writer.lock'
    lock.write_bytes(m.encoded({'token':'test-abandoned-owner'}));old=lock.read_bytes()
    with pytest.raises(ValueError,match='Writer claim'):simple.finalize(cfg)
    assert lock.read_bytes()==old


@pytest.mark.parametrize('kind',['package','receipt','identity','status','scope','rows','duplicate','checksum'])
def test_finalize_rejects_bad_source_or_output(cfg,kind):
    m.operate(cfg,'run');ctx=m.context(cfg);marker=ctx['campaign']/'completed/0001.json'
    receipt=m.read(marker)
    if kind=='package':(ctx['campaign']/receipt['package']).write_bytes(b'bad')
    elif kind=='receipt':receipt['versions']+=1;marker.write_bytes(m.encoded(receipt))
    elif kind=='identity':receipt['identity_sha256']='0'*64;marker.write_bytes(m.encoded(receipt))
    else:
        import tempfile
        with tempfile.TemporaryDirectory(dir=ctx['scratch']) as d:
            root=Path(d)/'export';m.unpack_package(ctx['campaign']/receipt['package'],root)
            manifest=m.read(root/'manifest.json')
            if kind=='status':
                versions=m.read(root/'version_results.json');versions[0]['status']='failed'
                (root/'version_results.json').write_bytes(m.encoded(versions))
                manifest['checksums']['version_results.json']=m.filehash(root/'version_results.json')
            elif kind=='scope':manifest['scope']='smoke_subset'
            elif kind=='rows':manifest['rows']['elements']+=1
            elif kind=='duplicate':manifest['provenance'].append(manifest['provenance'][0])
            else:manifest['checksums']['elements.parquet']='0'*64
            (root/'manifest.json').write_bytes(m.encoded(manifest))
            (root/'COMPLETE.json').write_bytes(m.encoded(dict(verified=True,manifest_sha256=m.filehash(root/'manifest.json'))))
            package=Path(d)/'changed.zip';m.make_package(root,package)
            import shutil
            shutil.copyfile(package,ctx['campaign']/receipt['package'])
            receipt['package_sha256']=m.filehash(package);marker.write_bytes(m.encoded(receipt))
    with pytest.raises((ValueError,KeyError)) as error:simple.finalize(cfg)
    assert error.value is not None
    assert not list(ctx['campaign'].glob('member-export-*/COMPLETE.json'))


def test_finalize_interrupted_publication_is_retryable_without_overwrite(cfg,monkeypatch):
    m.operate(cfg,'run');original=m.publish;calls=[]
    def interrupt(ctx,data,target):
        if target.parent.name.startswith('member-export-'):
            if len(calls)==3:raise KeyboardInterrupt('Interrupted member upload')
            calls.append(str(target))
        return original(ctx,data,target)
    monkeypatch.setattr(m,'publish',interrupt)
    with pytest.raises(KeyboardInterrupt):simple.finalize(cfg)
    ctx=m.context(cfg);target=next(ctx['campaign'].glob('member-export-*'))
    before={p.name:m.filehash(p) for p in target.iterdir()}
    assert not (target/'COMPLETE.json').exists()
    monkeypatch.setattr(m,'publish',original)
    result=simple.finalize(cfg)
    assert result['output']==str(target) and (target/'COMPLETE.json').exists()
    assert all(m.filehash(target/n)==digest for n,digest in before.items())


def test_source_runtime_rejects_mixed_parser(monkeypatch):
    monkeypatch.setattr(m,'PARSER_SHA','0'*40)
    with pytest.raises(ValueError,match='Wrong frozen'):simple.engine()


def test_notebook_five_cells_pinned_runtime_and_safe_stop():
    nb=nbformat.read(m.REPO/'notebooks/m2/M2_CoverageFirst_Simple_Colab.ipynb',as_version=4)
    nbformat.validate(nb)
    cells=[c for c in nb.cells if c.cell_type=='code']
    assert len(cells)==5 and all(c.execution_count is None and c.outputs==[] for c in cells)
    for c in cells:ast.parse(c.source)
    code='\n'.join(c.source for c in cells)
    assert simple.RUNTIME_SHA in code and simple.PARSER_SHA in code and simple.PARSER_FP in code
    assert 'start_new_session=True' in code and 'os.killpg' in code
    assert 'invoke("resume")' in code and 'invoke("finalize")' in code
    assert 'RUN_' not in code and 'local_development=True' not in code
    assert 'pyarrow==26.0.1' in code and 'psutil==7.2.2' in code
    assert 'input(' not in code and 'unlink(' not in code
    assert 'print(line, end="", flush=True)' in code


def test_two_cohort_member_merge_preserves_full_publication_tables(cfg,tmp_path):
    import pyarrow.parquet as pq
    other=tmp_path/'second';other.mkdir()
    cfg=dict(cfg,end_cohort=2,input_roots=cfg['input_roots']+[str(triplet(other,number=2,papers=1))])
    before=m.operate(cfg,'run');ctx=m.context(cfg)
    out=simple.finalize(cfg);root=Path(out['output'])
    assert out['versions']==6 and out['rows']==before['rows']
    manifest=m.read(root/'manifest.json')
    assert len(manifest['provenance'])==3 and manifest['statuses']=={'strict_success':3,'partial_success':3}
    for name in m.runner.TABLE_COLUMNS:
        with pq.ParquetFile(root/(name+'.parquet')) as file:
            assert file.num_row_groups==3
            for index,proof in enumerate(manifest['provenance']):
                assert all(r['arxiv_id']==proof['arxiv_id'] for r in file.read_row_group(index).to_pylist())
    assert m.cf.verify_export(root)['verified']


def test_wrong_profile_or_source_identity_still_rejected(cfg,monkeypatch):
    with pytest.raises(ValueError,match='immutable'):
        simple.report(dict(cfg,local_development=False,runtime_sha='0'*40))
    m.operate(cfg,'run');ctx=m.context(cfg)
    marker=ctx['campaign']/'completed/0001.json';old=marker.read_bytes()
    changed=copy.deepcopy(cfg);changed['parse_timeout_seconds']=301
    with pytest.raises(ValueError,match='missing'):simple.finalize(changed)
    assert marker.read_bytes()==old
