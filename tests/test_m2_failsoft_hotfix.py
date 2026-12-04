"""Emergency fail-soft smoke: no broad qualification or corpus run."""
from pathlib import Path
from unittest.mock import Mock
import pytest
from scripts import m2_coverage_colab as m
from src.m2.latex import ParseError
from test_m2_coverage_colab import cfg, triplet


def test_empty_render_uses_native_failed_version_path(tmp_path):
    aid='2502.09235';sources=[]
    for v in (1,2):
        path=tmp_path/f'v{v}';path.mkdir()
        body='' if v==1 else r'\section{Results}Scientific measurements are preserved. The observed results are reproducible.'
        (path/'main.tex').write_text(r'\documentclass{article}\begin{document}'+body+r'\end{document}',encoding='utf-8')
        sources.append((v,path))
    class Inline:
        spent={}
        def __call__(self,v,fn,args):return fn(*args)
    executor=m.FailSoftExecutor(30);executor.delegate=Inline()
    payload=m.runner.parse_versions(aid,sources,version_executor=executor,bbl_fallback=True)
    assert [(r['version'],r['status']) for r in payload['versions']]==[(1,'parse_error'),(2,'success')]
    assert [e for e in payload['hierarchy'] if e['version']==2]
    assert not [e for e in payload['hierarchy'] if e['version']==1]


@pytest.mark.parametrize('error',[ValueError('bad normalization'),RuntimeError('parser failure'),TimeoutError('deadline')])
def test_publication_exception_is_counted_and_next_publication_runs(cfg,monkeypatch,error):
    original=m._publication_worker
    def fail_one(job):
        if Path(job['path']).name.endswith('07872'):raise error
        return original(job)
    monkeypatch.setattr(m,'_publication_worker',fail_one)
    result=m.operate(cfg,'resume');ctx=m.context(cfg)
    assert result['versions']==4 and result['statuses']=={'failed':2,'strict_success':1,'partial_success':1}
    assert result['scope_complete'] and not result['dataset_ready']
    assert len(list((ctx['campaign']/'checkpoints').glob('*.json.gz')))==2
    marker=(ctx['campaign']/'completed/0001.json').read_bytes()
    monkeypatch.setattr(m,'_publication_worker',Mock(side_effect=AssertionError('No reparse')))
    assert m.operate(cfg,'resume')==result
    assert (ctx['campaign']/'completed/0001.json').read_bytes()==marker


def test_payload_audit_failure_is_not_exported_as_success(cfg,monkeypatch):
    original=m._publication_worker
    def bad(job):
        if Path(job['path']).name.endswith('07872'):raise ValueError('Success has no hierarchy output')
        return original(job)
    monkeypatch.setattr(m,'_publication_worker',bad)
    result=m.operate(cfg,'resume')
    assert result['statuses']['failed']==2 and result['versions']==4


@pytest.mark.parametrize('error',[ValueError('Checkpoint checksum differs'),OSError('Disk full'),MemoryError('RAM exhausted')])
def test_storage_integrity_failure_still_stops_without_completion(cfg,monkeypatch,error):
    monkeypatch.setattr(m,'_publication_worker',Mock(side_effect=error))
    with pytest.raises(type(error)):m.operate(cfg,'resume')
    assert not (m.context(cfg)['campaign']/'completed/0001.json').exists()


@pytest.mark.parametrize('student,start,end',[('24120010',19,50),('24120035',87,100),('24120232',111,150),('24120260',175,190)])
def test_selected_member_range_and_two_workers(tmp_path,student,start,end):
    from scripts import m2_coverage_simple as simple
    root=tmp_path/'archives';root.mkdir();output=tmp_path/'shared';output.mkdir()
    for n in range(start,end+1):
        _,ids=m.archive.expected_ids(n);stem=f'cohort_{n:04d}_corpus';p=root/(stem+'.tar.gz');p.write_bytes(b'small-preflight-fixture')
        digest=m.filehash(p)
        (root/(stem+'.manifest.json')).write_bytes(m.encoded(dict(cohort_number=n,archive_filename=p.name,archive_sha256=digest,expected_ids=ids,expected_count=100,included_ids=[],included_count=0,omitted_count=100)))
        (root/(stem+'.tar.gz.sha256')).write_text(digest+'  '+p.name,encoding='utf-8')
    config=simple.configure(student,str(root),str(output),start_cohort=start,end_cohort=end)
    assert (config['start_cohort'],config['end_cohort'],config['workers'])==(start,end,2)
    with pytest.raises(ValueError,match='Selected range'):
        simple.configure(student,str(root),str(output),start_cohort=start,end_cohort=201)


def test_failsoft_notebook_five_cells_and_dynamic_range():
    import nbformat,ast
    nb=nbformat.read(m.REPO/'notebooks/m2/M2_FailSoft_Colab.ipynb',as_version=4);nbformat.validate(nb)
    cells=[c for c in nb.cells if c.cell_type=='code'];assert len(cells)==5
    for cell in cells:ast.parse(cell.source)
    first=ast.parse(cells[0].source)
    assert [n.targets[0].id for n in first.body]==['STUDENT_ID','START_COHORT','END_COHORT','INPUT_ROOT','OUTPUT_ROOT']
    assert '--start-cohort' in cells[1].source and '--end-cohort' in cells[1].source
    assert 'START_COHORT, END_COHORT' in cells[1].source


def test_empty_version_is_exported_as_failed_not_diagnostic(cfg):
    root=Path(cfg['input_roots'][0]).parent/'fixture'
    publication=next(root.glob('2508-07872'));source=publication/'v1/main.tex'
    source.write_text(r'\documentclass{article}\begin{document}\end{document}',encoding='utf-8')
    for name in ['manifest.json','metadata.json']:
        value=m.read(publication/name);value['versions']['v1']['file_checksums']['main.tex']=m.filehash(source)
        (publication/name).write_bytes(m.encoded(value))
    job=dict(path=str(publication),artifact_root=None,seconds=300,identity='test-identity',source_fingerprint=m.runner.source_fingerprint(publication)[0])
    result=m.publication_worker(job);tables,versions,_=m.cf.adapt_publication(result['strict'],result['recovery'])
    assert versions[0]['status']=='failed' and versions[0]['original_status']=='parse_error'
    assert versions[1]['status']=='partial_success'
    assert not any(r['version']==1 for r in tables['hierarchy'])
