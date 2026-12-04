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
