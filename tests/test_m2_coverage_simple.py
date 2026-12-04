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


def metadata_archives(root, student):
    root.mkdir(parents=True)
    start,end=simple.member_range(student)
    for n in range(start,end+1):
        owner,ids=m.archive.expected_ids(n);stem=f'cohort_{n:04d}_corpus'
        data=(stem+student).encode();(root/(stem+'.tar.gz')).write_bytes(data)
        digest=m.filehash(root/(stem+'.tar.gz'))
        (root/(stem+'.manifest.json')).write_bytes(m.encoded(dict(cohort_number=n,archive_filename=stem+'.tar.gz',archive_sha256=digest,expected_ids=ids,expected_count=100,included_ids=[],included_count=0,omitted_count=100)))
        (root/(stem+'.tar.gz.sha256')).write_text(digest+'  '+stem+'.tar.gz',encoding='utf-8')
    return root


def test_manual_configuration_selects_exact_root_even_when_copy_exists(tmp_path,monkeypatch):
    monkeypatch.setattr(simple,'discover_inputs',Mock(side_effect=AssertionError('No discovery allowed')))
    root=metadata_archives(tmp_path/'archives','24120232')
    other=metadata_archives(tmp_path/'archives (2)','24120232')
    output=tmp_path/'existing shared output';output.mkdir()
    cfg=simple.configure('24120232',str(root),str(output),scratch=str(tmp_path/'scratch'))
    assert cfg['workers']==2 and (cfg['start_cohort'],cfg['end_cohort'])==(101,150)
    assert cfg['input_roots']==[str(root)] and cfg['output_root']==str(output)
    assert cfg['runtime_sha']==simple.RUNTIME_SHA and not cfg['local_development']
    assert not list(output.iterdir()), 'Only the temporary permission probe may be removed'
    (root/'cohort_0101_corpus.manifest.json').unlink()
    with pytest.raises(ValueError,match='cohort_0101_corpus.manifest.json'):
        simple.configure('24120232',str(root),str(output),scratch=str(tmp_path/'scratch'))
    assert other.is_dir()


def test_manual_configuration_wrong_input_never_falls_back(tmp_path):
    metadata_archives(tmp_path/'archives (2)','24120010')
    output=tmp_path/'shared';output.mkdir()
    with pytest.raises(ValueError,match='INPUT_ROOT'):
        simple.configure('24120010',str(tmp_path/'archives'),str(output))


@pytest.mark.parametrize('bad',['archive','sidecar','ownership'])
def test_manual_input_checksum_and_ownership_guards(tmp_path,bad):
    root=metadata_archives(tmp_path/'archives','24120010');output=tmp_path/'shared';output.mkdir()
    if bad=='archive':(root/'cohort_0001_corpus.tar.gz').write_bytes(b'corrupt source')
    elif bad=='sidecar':(root/'cohort_0001_corpus.tar.gz.sha256').write_text('0'*64+'  cohort_0001_corpus.tar.gz',encoding='utf-8')
    else:
        p=root/'cohort_0001_corpus.manifest.json';value=m.read(p);value['expected_ids']=m.archive.expected_ids(51)[1];p.write_bytes(m.encoded(value))
    with pytest.raises(ValueError):simple.configure('24120010',str(root),str(output))


@pytest.mark.parametrize('relation',['same','output_inside','input_inside'])
def test_manual_input_output_overlap_rejected(tmp_path,relation):
    root=metadata_archives(tmp_path/'archives','24120010')
    if relation=='same':output=root
    elif relation=='output_inside':output=root/'shared';output.mkdir()
    else:output=root.parent
    with pytest.raises(ValueError,match='overlap'):
        simple.configure('24120010',str(root),str(output))


def test_shared_output_missing_or_unwritable_is_rejected(tmp_path,monkeypatch):
    root=metadata_archives(tmp_path/'archives','24120010');output=tmp_path/'shared'
    with pytest.raises(ValueError,match='OUTPUT_ROOT'):simple.configure('24120010',str(root),str(output))
    output.mkdir()
    def denied(*args,**kwargs):raise PermissionError('test denied')
    monkeypatch.setattr(simple.tempfile,'TemporaryDirectory',denied)
    with pytest.raises(ValueError,match='OUTPUT_ROOT.*read/write'):
        simple.configure('24120010',str(root),str(output))


def test_two_members_share_output_but_have_disjoint_campaigns(tmp_path):
    output=tmp_path/'shared';output.mkdir();contexts=[]
    for student in ('24120010','24120035'):
        root=metadata_archives(tmp_path/student/'archives',student)
        config=simple.configure(student,str(root),str(output),scratch=str(tmp_path/'scratch'))
        ctx=m.context(dict(config,local_development=True));contexts.append(ctx)
        assert ctx['campaign'].parent==output/student
    with m.writer(contexts[0]), m.writer(contexts[1]):
        assert all((ctx['campaign']/'.coverage-first-writer.lock').is_file() for ctx in contexts)
        assert all((ctx['campaign']/'definition.json').is_file() for ctx in contexts)
    assert contexts[0]['campaign']!=contexts[1]['campaign']
    assert (contexts[0]['campaign']/'definition.json').is_file()


def test_manual_path_alias_same_bytes_retains_identity_changed_data_does_not(tmp_path):
    import shutil
    root=metadata_archives(tmp_path/'archives','24120010');alias=tmp_path/'archives (2)';shutil.copytree(root,alias)
    output=tmp_path/'shared';output.mkdir()
    def context(path):
        cfg=simple.configure('24120010',str(path),str(output),scratch=str(tmp_path/'scratch'))
        return m.context(dict(cfg,local_development=True))
    original=context(root);same=context(alias)
    assert original['identity']==same['identity'] and original['campaign']==same['campaign']
    p=alias/'cohort_0001_corpus.tar.gz';p.write_bytes(b'different declared source')
    digest=m.filehash(p);sidecar=alias/'cohort_0001_corpus.manifest.json';value=m.read(sidecar);value['archive_sha256']=digest;sidecar.write_bytes(m.encoded(value))
    (alias/'cohort_0001_corpus.tar.gz.sha256').write_text(digest+'  '+p.name,encoding='utf-8')
    changed=context(alias)
    assert changed['identity']!=original['identity'] and changed['campaign']!=original['campaign']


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
    assert root.is_relative_to(Path(cfg['output_root'])/cfg['student_id'])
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
    config=ast.parse(cells[0].source)
    assert [node.targets[0].id for node in config.body if isinstance(node,ast.Assign)]==['STUDENT_ID','INPUT_ROOT','OUTPUT_ROOT']
    assert '--input-root' in code and '--output-root' in code
    assert 'ACTIVE_CONFIG' in code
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
