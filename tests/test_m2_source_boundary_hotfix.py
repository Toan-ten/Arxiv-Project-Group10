"""Only the source-boundary emergency regression and minimal native smoke."""
import errno
from pathlib import Path
from unittest.mock import Mock
import pytest
from scripts import m2_coverage_colab as m
from test_m2_coverage_colab import cfg, triplet


def test_real_old_refs_directory_error_is_local():
    source=Path('D:/NM_KHDL/m2_sample_input_new/nguoi-1/cohort_0111_corpus/2502-09277/v1/old_refs.tex')
    if not source.is_dir():pytest.skip('Local real-source snapshot unavailable')
    with pytest.raises(OSError) as caught:source.read_bytes()
    # Windows can report PermissionError for opening a directory; Linux EISDIR.
    assert not m.fatal_failure(caught.value)
    assert not m.fatal_failure(IsADirectoryError(errno.EISDIR,'old_refs.tex is a directory',str(source)))


@pytest.mark.parametrize('error',[IsADirectoryError(errno.EISDIR,'old_refs.tex'),NotADirectoryError(errno.ENOTDIR,'bad path'),FileNotFoundError(errno.ENOENT,'include missing'),UnicodeDecodeError('utf8',b'\xff',0,1,'bad source'),ValueError('local audit'),KeyError('local key'),IndexError('local index'),TypeError('local value'),RecursionError('source recursion')])
def test_default_publication_boundary_is_soft(error):
    assert not m.fatal_failure(error)
    assert m.fatal_failure(error,stage='output')


def test_broken_publication_between_good_ones_exports_and_resumes(tmp_path,monkeypatch):
    archives=triplet(tmp_path,papers=3)
    class Inline:
        def __init__(self,seconds):self.spent={}
        def __call__(self,v,fn,args):return fn(*args)
    monkeypatch.setattr(m,'VersionExecutor',Inline)
    monkeypatch.setattr(m,'call_with_timeout',lambda fn,args,seconds:fn(*args))
    config=dict(student_id='24120010',start_cohort=1,end_cohort=1,workers=1,input_roots=[str(archives)],output_root=str(tmp_path/'output'),scratch_root=str(tmp_path/'scratch'),runtime_sha=m.PARSER_SHA,local_development=True,parse_timeout_seconds=300)
    original=m._publication_worker
    def malformed(job):
        if job['failure_inventory']['arxiv_id']=='2508.07873':
            # Match the real malformed source shape; input itself remains intact.
            bad=Path(job['path'])/'v1/old_refs.tex';bad.mkdir()
            raise IsADirectoryError(errno.EISDIR,'old_refs.tex is a directory',str(bad))
        return original(job)
    monkeypatch.setattr(m,'_publication_worker',malformed)
    result=m.operate(config,'resume');ctx=m.context(config)
    assert result['versions']==6 and result['publications']==3
    assert result['statuses']==dict(strict_success=2,partial_success=2,failed=2)
    files=list((ctx['campaign']/'checkpoints').glob('*.json.gz'));assert len(files)==3
    import json,gzip
    path=next(p for p in files if '07873' in p.name);value=json.loads(gzip.decompress(path.read_bytes()))['payload']
    checked=m.checkpoint(path,value['identity'],value['aid'],value['strict']['source_fingerprint'])
    assert all(checked['strict']['payload'][name]==[] for name in m.runner.TABLE_COLUMNS)
    assert all(r['status']=='parse_error' for r in checked['strict']['payload']['versions'])
    old={p.name:m.filehash(p) for p in files};marker=(ctx['campaign']/'completed/0001.json').read_bytes()
    monkeypatch.setattr(m,'_publication_worker',Mock(side_effect=AssertionError('No reparse')))
    assert m.operate(config,'resume')==result
    assert old=={p.name:m.filehash(p) for p in files} and (ctx['campaign']/'completed/0001.json').read_bytes()==marker


def test_failure_payload_uses_coordinator_inventory_without_reopening_source(cfg,monkeypatch):
    publication=Path(cfg['input_roots'][0]).parent/'fixture/2508-07872'
    job=dict(path=str(publication),artifact_root=None,seconds=30,identity='test',source_fingerprint=m.runner.source_fingerprint(publication)[0],failure_inventory=m.read(publication/'manifest.json'))
    monkeypatch.setattr(m,'read',Mock(side_effect=IsADirectoryError('Cannot re-open source')))
    monkeypatch.setattr(m.runner,'source_fingerprint',Mock(side_effect=PermissionError('Cannot read source again')))
    result=m.failed_publication(job,IsADirectoryError('old_refs.tex'))
    assert len(result['strict']['payload']['versions'])==2
    assert result['strict']['quality']['status']=='UNRESOLVED'


def test_real_output_write_failure_remains_fatal(cfg,monkeypatch):
    original=m.publish
    def disk_full(ctx,data,target):
        if Path(target).parent.name=='checkpoints':raise OSError(errno.ENOSPC,'No space left on device')
        return original(ctx,data,target)
    monkeypatch.setattr(m,'publish',disk_full)
    with pytest.raises(OSError):m.operate(cfg,'resume')
    assert not (m.context(cfg)['campaign']/'completed/0001.json').exists()
