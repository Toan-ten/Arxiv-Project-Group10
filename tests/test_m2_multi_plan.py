"""Read-only Plan audit, external mount aliases and interruption regressions."""
import copy
from collections import Counter
import json
import shutil
import threading
from pathlib import Path
from unittest.mock import Mock
import pytest
from tests.test_m2_multi_export import multi, cfg_for, make_archive, fast_native

f=multi.flow


def snapshot(root):
    return {p.relative_to(root):p.read_bytes() for p in root.rglob('*') if p.is_file()}


def alias(target, destination):
    if __import__('os').name=='nt':
        import _winapi
        _winapi.CreateJunction(str(target),str(destination))
    else:
        destination.symlink_to(target,target_is_directory=True)
    return destination


@pytest.fixture
def completed(tmp_path,monkeypatch):
    cfg=cfg_for(tmp_path,slot=2)
    for n in (86,87):make_archive(tmp_path,n)
    monkeypatch.setattr(multi.runner,'VersionExecutor',fast_native())
    native=multi.native_config(cfg,86,86);ctx=f.context(native)
    ctx['root'].mkdir(parents=True)
    with f.b2.writer(ctx['root']):
        f.b2.publish(ctx['root']/'definition.json',multi.runner.encoded(ctx['definition']))
        f.cohort_run(ctx,86)
    cfg.update(run_start_cohort=87,run_end_cohort=87,
        source_campaigns=[dict(campaign=str(ctx['root']),profile_dir=native['profile_dir'])])
    monkeypatch.setattr(multi.runner,'run',Mock(side_effect=AssertionError('Plan must never parse')))
    return cfg,ctx


def native_evidence(ctx):
    root=ctx['root'];marker=root/'completed/0086.json';c=f.audit.read(marker)
    processed=root/c['processed'];proc=f.audit.read(processed)
    return marker,c,processed,proc


def update_receipts(marker,c,processed,proc):
    processed.write_bytes(multi.runner.encoded(proc))
    c['processed_sha256']=f.audit.sha(processed)
    marker.write_bytes(multi.runner.encoded(c))


def test_plan_reads_each_large_source_once_and_reports_progress(completed,monkeypatch,capsys):
    cfg,ctx=completed;before=snapshot(ctx['root']);opened=Counter();original=Path.open
    def count(path,*args,**kwargs):
        if path.is_relative_to(ctx['root']) and ('r' in (args[0] if args else kwargs.get('mode','r'))):opened[path]+=1
        return original(path,*args,**kwargs)
    monkeypatch.setattr(Path,'open',count)
    result=multi.plan(cfg)
    assert result['pending']==[87] and set(result['sources'][0]['cohorts'])=={'86'}
    large=[p for p in opened if p.name=='result.json' or p.suffix=='.parquet' or p.parent.name=='attempts']
    assert len(large)==5
    assert {str(p):opened[p] for p in large}=={str(p):1 for p in large}
    log=capsys.readouterr().err
    assert 'Cohort 0086' in log and 'verified' in log and 'Plan' in log
    assert snapshot(ctx['root'])==before


@pytest.mark.parametrize('shared_alias',['MyDrive','.shortcut-targets-by-id'])
def test_mixed_mount_aliases_preserve_recorded_paths(completed,tmp_path,shared_alias):
    cfg,ctx=completed;real=Path(cfg['shared_output_root'])
    mount=alias(real,tmp_path/'MyDrive');shortcut=alias(real,tmp_path/'.shortcut-targets-by-id')
    marker,c,processed,proc=native_evidence(ctx)
    attempt_path=Path(proc['attempt_path']);attempt=f.audit.read(attempt_path)
    def recorded(path):return str(mount/Path(path).relative_to(real))
    for key in ('publication_root','run_root'):attempt[key]=recorded(attempt[key])
    attempt_path.write_bytes(multi.runner.encoded(attempt))
    proc['checksums'][attempt_path.relative_to(processed.parent).as_posix()]=f.audit.sha(attempt_path)
    proc['attempt_path']=recorded(attempt_path)
    update_receipts(marker,c,processed,proc)
    cfg['shared_output_root']=str(tmp_path/shared_alias)
    cfg['source_campaigns']=[dict(campaign=str(shortcut/ctx['root'].relative_to(real)),
        profile_dir=str(mount/Path(cfg['source_campaigns'][0]['profile_dir']).relative_to(real)))]
    before=snapshot(ctx['root'])
    result=multi.plan(cfg)
    assert result['pending']==[87] and set(result['sources'][0]['cohorts'])=={'86'}
    assert f.audit.read(attempt_path)['run_root'].startswith(str(mount))
    assert snapshot(ctx['root'])==before


def test_lookalike_campaign_outside_selected_member_still_rejected(completed,tmp_path):
    cfg,ctx=completed;other=tmp_path/'foreign'/ctx['root'].name
    shutil.copytree(ctx['root'],other)
    cfg['source_campaigns']=[dict(campaign=str(other),profile_dir=cfg['source_campaigns'][0]['profile_dir'])]
    with pytest.raises(ValueError,match='Campaign outside'):multi.plan(cfg)


def test_internal_link_still_rejected(completed,tmp_path):
    cfg,ctx=completed;alias(tmp_path/'archives',ctx['root']/'unexpected-link')
    with pytest.raises(ValueError,match='Links inside'):multi.plan(cfg)


@pytest.mark.parametrize('damage',['checksum','provenance','own-version','parquet-value'])
def test_plan_integrity_guards_remain_strict(completed,damage):
    cfg,ctx=completed;marker,c,processed,proc=native_evidence(ctx)
    paper=next((processed.parent/'native').glob('run-*/papers/*/result.json'))
    if damage=='checksum':paper.write_bytes(paper.read_bytes()+b'\n')
    elif damage=='provenance':
        p=Path(proc['attempt_path']);value=f.audit.read(p);value['provenance']['git_commit']='0'*40
        p.write_bytes(multi.runner.encoded(value));proc['checksums'][p.relative_to(processed.parent).as_posix()]=f.audit.sha(p)
        update_receipts(marker,c,processed,proc)
    elif damage=='parquet-value':
        import pyarrow as pa
        import pyarrow.parquet as pq
        run=Path(proc['attempt_path']).parent.parent
        table=run/'data/bibtex/part-00000.parquet';old=pq.read_table(table)
        rows=old.to_pylist();rows[0]['year']=1999
        pq.write_table(pa.Table.from_pylist(rows,schema=old.schema),table)
        output=run/'output_checksums.json';hashes=f.audit.read(output)
        hashes['data/bibtex/part-00000.parquet']=f.audit.sha(table);output.write_bytes(multi.runner.encoded(hashes))
        for p in [output,table]:proc['checksums'][p.relative_to(processed.parent).as_posix()]=f.audit.sha(p)
        update_receipts(marker,c,processed,proc)
    else:
        value=f.audit.read(paper);value['payload']['versions'][0]['citation_aliases']={}
        value['sha256']=multi.runner.digest(multi.runner.encoded(value['payload']))
        paper.write_bytes(multi.runner.encoded(value));proc['checksums'][paper.relative_to(processed.parent).as_posix()]=f.audit.sha(paper)
        update_receipts(marker,c,processed,proc)
    before=snapshot(ctx['root'])
    with pytest.raises(ValueError):multi.plan(cfg)
    assert snapshot(ctx['root'])==before


def test_interrupted_plan_leaves_sources_unchanged_and_retry_reaudits(completed,monkeypatch):
    cfg,ctx=completed;before=snapshot(ctx['root']);original=f.coverage.audit_publication
    temporary=multi.tempfile.TemporaryDirectory;created=[]
    def scratch(*args,**kwargs):
        value=temporary(*args,**kwargs);created.append(Path(value.name));return value
    monkeypatch.setattr(multi.tempfile,'TemporaryDirectory',scratch)
    monkeypatch.setattr(f.coverage,'audit_publication',Mock(side_effect=KeyboardInterrupt('fixture interruption')))
    with pytest.raises(KeyboardInterrupt):multi.plan(cfg)
    assert snapshot(ctx['root'])==before
    assert created and all(not p.exists() for p in created)
    monkeypatch.setattr(f.coverage,'audit_publication',original)
    assert multi.plan(cfg)['pending']==[87]
    # A later invocation must read again and reject new corruption, never trust a previous Plan cache.
    paper=next(ctx['root'].glob('results/0086/b2-*/native/run-*/papers/*/result.json'))
    paper.write_bytes(paper.read_bytes()+b'\n')
    with pytest.raises(ValueError):multi.plan(cfg)


def test_heartbeat_identifies_blocked_source_read(completed,monkeypatch):
    cfg,ctx=completed;before=snapshot(ctx['root'])
    paper=next(ctx['root'].glob('results/0086/b2-*/native/run-*/papers/*/result.json'))
    blocked=threading.Event();release=threading.Event();heartbeat=threading.Event();errors=[]
    original=Path.open
    def opened(path,*args,**kwargs):
        if path==paper and args and args[0]=='rb':
            blocked.set()
            if not release.wait(5):raise RuntimeError('fixture release timeout')
        return original(path,*args,**kwargs)
    def log(message):
        if 'Plan heartbeat' in message and str(paper) in message:heartbeat.set()
    monkeypatch.setattr(multi,'PLAN_HEARTBEAT_SECONDS',0.02)
    monkeypatch.setattr(multi,'_plan_log',log)
    monkeypatch.setattr(Path,'open',opened)
    def work():
        try:multi.plan(cfg)
        except BaseException as exc:errors.append(exc)
    worker=threading.Thread(target=work);worker.start()
    try:
        assert blocked.wait(3)
        assert heartbeat.wait(2)
    finally:
        release.set();worker.join(8)
    assert not worker.is_alive() and not errors
    assert snapshot(ctx['root'])==before


def test_source_change_during_audit_is_rejected(completed,monkeypatch):
    cfg,ctx=completed;marker=ctx['root']/'completed/0086.json'
    original=f.coverage.audit_publication
    def changed(*args,**kwargs):
        marker.write_bytes(marker.read_bytes()+b'\n')
        return original(*args,**kwargs)
    monkeypatch.setattr(f.coverage,'audit_publication',changed)
    with pytest.raises(ValueError,match='changed during re-audit'):multi.plan(cfg)


def test_cache_cannot_write_under_source_campaign(completed,monkeypatch):
    cfg,ctx=completed;before=snapshot(ctx['root'])
    monkeypatch.setattr(multi.tempfile,'gettempdir',lambda:str(ctx['root']))
    with pytest.raises(ValueError,match='Audit scratch must be local'):multi.plan(cfg)
    assert snapshot(ctx['root'])==before
