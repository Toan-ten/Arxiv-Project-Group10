"""Notebook log transport: real tiny subprocesses, fake Drive, no production data."""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import uuid
import pytest
import nbformat
import psutil
from tests.test_m2_multi_export import multi, ROOT


def notebook_invoke(tmp_path,monkeypatch,program):
    nb=nbformat.read(ROOT/'notebooks/m2/M2_MultiRun_Colab.ipynb',as_version=4)
    cell=next(c.source for c in nb.cells if c.get('id')=='mount-profile')
    node=next(n for n in ast.parse(cell).body if isinstance(n,ast.FunctionDef) and n.name=='invoke')
    control=tmp_path/'local-control';control.mkdir()
    drive=tmp_path/'fake-drive-logs';drive.mkdir()
    script=tmp_path/'fixture-child.py';script.write_text(program,encoding='utf-8')
    previous=tmp_path/'old-checkpoints'/'completed';previous.mkdir(parents=True)
    marker=previous/'0051.json';marker.write_bytes(b'old verified receipt fixture\n')
    env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1')
    ns=dict(Path=Path,json=json,uuid=uuid,sys=sys,subprocess=subprocess,CFG=control/'config.json',
        CONTROL=control,LOG_DIR=drive,HELPER=script,RUNTIME=tmp_path,ENV=env,
        export_helper=multi,request_config=lambda name:dict(source_campaigns=[str(previous.parent)]))
    exec(compile(ast.Module(body=[node],type_ignores=[]),'notebook-invoke','exec'),ns)
    processes=[];original=subprocess.Popen
    def started(*args,**kwargs):
        process=original(*args,**kwargs);processes.append(process);return process
    monkeypatch.setattr(subprocess,'Popen',started)
    return ns,processes,marker


FINITE="import sys,json\nsys.stderr.write('Chi tiết: Plan heartbeat fixture\\n');sys.stderr.flush()\nprint(json.dumps({'ok':True}))\n"


def test_heartbeat_visible_while_drive_log_write_is_blocked(tmp_path,monkeypatch):
    ns,processes,marker=notebook_invoke(tmp_path,monkeypatch,FINITE)
    original=Path.open;blocked=threading.Event();release=threading.Event();visible=threading.Event();errors=[];answers=[]
    class SlowLog:
        def __init__(self,stream):self.stream=stream
        def __enter__(self):return self
        def __exit__(self,*args):return self.stream.__exit__(*args)
        def __getattr__(self,name):return getattr(self.stream,name)
        def write(self,data):
            blocked.set()
            if not release.wait(5):raise RuntimeError('fixture Drive write timed out')
            return self.stream.write(data)
    def opened(path,*args,**kwargs):
        stream=original(path,*args,**kwargs)
        if path.is_relative_to(ns['LOG_DIR']) and path.name.endswith('.stderr.log') and ('w' in args[0] or 'x' in args[0]):return SlowLog(stream)
        return stream
    def display(message,**kwargs):
        if 'Plan heartbeat fixture' in message:visible.set()
    ns['print']=display;monkeypatch.setattr(Path,'open',opened)
    def work():
        try:answers.append(ns['invoke']('plan'))
        except BaseException as exc:errors.append(exc)
    worker=threading.Thread(target=work);worker.start()
    try:
        assert blocked.wait(3)
        assert visible.wait(0.3), 'Drive logging hid the live heartbeat'
        assert processes and all(p.poll() is not None for p in processes), 'Drive sync must occur after helper exit'
    finally:
        release.set();worker.join(8)
    assert not worker.is_alive() and not errors and answers==[{'ok':True}]
    assert marker.read_bytes()==b'old verified receipt fixture\n'


def test_normal_logs_are_complete_raw_and_checksummed(tmp_path,monkeypatch):
    program="import sys,json\nsys.stderr.buffer.write(b'non-progress \\xff\\nChi ti\\xe1\\xba\\xbft: Plan heartbeat raw\\n');sys.stderr.buffer.flush()\nprint(json.dumps({'ok':True}))\n"
    ns,processes,marker=notebook_invoke(tmp_path,monkeypatch,program)
    shown=[];ns['print']=lambda message,**kwargs:shown.append(message)
    assert ns['invoke']('plan')=={'ok':True}
    local=ns['LAST_LOG_DIR'];receipt=multi.audit.read(local/'receipt.json')
    assert receipt['return_code']==0 and receipt['exception_type'] is None
    assert (local/'stderr.log').read_bytes().startswith(b'non-progress \xff\n')
    assert any('heartbeat raw' in message for message in shown)
    complete=multi.audit.read(ns['LOG_DIR']/(local.name+'.logs_complete.json'))
    for name,h in complete['files'].items():assert multi.audit.sha(ns['LOG_DIR']/name)==h
    assert all(p.poll()==0 for p in processes)
    assert marker.read_bytes()==b'old verified receipt fixture\n'


def test_interrupt_reaps_helper_and_descendants_keeps_local_logs(tmp_path,monkeypatch):
    pid_file=tmp_path/'descendant.pid'
    program=("import subprocess,sys,time,os\nfrom pathlib import Path\n"
        "child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])\n"
        "Path(os.environ['M2_TEST_CHILD_PID']).write_text(str(child.pid))\n"
        "print('Chi tiết: Plan heartbeat interrupt',file=sys.stderr,flush=True)\n"
        "time.sleep(60)\n")
    ns,processes,marker=notebook_invoke(tmp_path,monkeypatch,program)
    ns['ENV']['M2_TEST_CHILD_PID']=str(pid_file)
    def stopped(message,**kwargs):
        if 'heartbeat interrupt' in message:raise KeyboardInterrupt('fixture Stop')
    ns['print']=stopped
    with pytest.raises(KeyboardInterrupt):ns['invoke']('plan')
    assert processes and all(p.poll() is not None for p in processes)
    assert not psutil.pid_exists(int(pid_file.read_text()))
    local=ns['LAST_LOG_DIR'];receipt=multi.audit.read(local/'receipt.json')
    assert receipt['interrupted'] and receipt['exception_type']=='KeyboardInterrupt'
    assert b'heartbeat interrupt' in (local/'stderr.log').read_bytes()
    assert not list(ns['LOG_DIR'].iterdir())  # Stop never waits for Drive logging
    assert marker.read_bytes()==b'old verified receipt fixture\n'
    # Explicit later retry syncs only logs; no parser, campaign migration or overwrite.
    multi.publish_command_logs(local,ns['LOG_DIR'])
    assert (ns['LOG_DIR']/(local.name+'.logs_complete.json')).is_file()


def test_drive_sync_failure_preserves_local_receipt_after_child_exit(tmp_path,monkeypatch):
    ns,processes,marker=notebook_invoke(tmp_path,monkeypatch,FINITE);original=Path.open
    def failed(path,*args,**kwargs):
        if path.is_relative_to(ns['LOG_DIR']) and args and ('w' in args[0] or 'x' in args[0]):raise OSError('fixture Drive unavailable')
        return original(path,*args,**kwargs)
    monkeypatch.setattr(Path,'open',failed)
    with pytest.raises(OSError,match='Drive unavailable'):ns['invoke']('plan')
    assert all(p.poll()==0 for p in processes)
    assert (ns['LAST_LOG_DIR']/'receipt.json').is_file()
    assert not list(ns['LOG_DIR'].glob('*.logs_complete.json'))
    assert marker.read_bytes()==b'old verified receipt fixture\n'


def test_local_log_write_failure_stops_child(tmp_path,monkeypatch):
    program="import sys,time\nprint('Chi tiết: Plan heartbeat diskfull',file=sys.stderr,flush=True)\ntime.sleep(60)\n"
    ns,processes,marker=notebook_invoke(tmp_path,monkeypatch,program);original=Path.open
    class Full:
        def __init__(self,stream):self.stream=stream
        def __enter__(self):return self
        def __exit__(self,*args):return self.stream.__exit__(*args)
        def __getattr__(self,name):return getattr(self.stream,name)
        def write(self,data):raise OSError('fixture local disk full')
    def opened(path,*args,**kwargs):
        stream=original(path,*args,**kwargs)
        if path.is_relative_to(ns['CONTROL']) and path.name=='stderr.log' and args and 'x' in args[0]:return Full(stream)
        return stream
    monkeypatch.setattr(Path,'open',opened)
    with pytest.raises(OSError,match='local disk full'):ns['invoke']('plan')
    assert processes and all(p.poll() is not None for p in processes)
    assert not list(ns['LOG_DIR'].iterdir())
    assert marker.read_bytes()==b'old verified receipt fixture\n'


@pytest.mark.parametrize('where',['local','drive'])
def test_log_corruption_is_rejected_without_overwrite(tmp_path,monkeypatch,where):
    ns,processes,marker=notebook_invoke(tmp_path,monkeypatch,FINITE)
    ns['invoke']('plan');local=ns['LAST_LOG_DIR']
    target=local/'stderr.log' if where=='local' else ns['LOG_DIR']/(local.name+'.stderr.log')
    target.write_bytes(b'corrupt test-owned log')
    before={p:p.read_bytes() for p in ns['LOG_DIR'].iterdir()}
    with pytest.raises(ValueError,match='checksum mismatch'):multi.publish_command_logs(local,ns['LOG_DIR'])
    assert all(p.read_bytes()==value for p,value in before.items())
    assert target.read_bytes()==b'corrupt test-owned log'
    assert marker.read_bytes()==b'old verified receipt fixture\n'


def test_notebook_rejects_old_helper_capability_before_invocation():
    from types import SimpleNamespace
    nb=nbformat.read(ROOT/'notebooks/m2/M2_MultiRun_Colab.ipynb',as_version=4)
    cell=next(c.source for c in nb.cells if c.get('id')=='setup')
    guard=next(n for n in ast.parse(cell).body if isinstance(n,ast.Assert) and 'run_logged_command' in ast.unparse(n.test))
    code=compile(ast.Module(body=[guard],type_ignores=[]),'candidate-tools-guard','exec')
    with pytest.raises(AssertionError,match='TOOLS_SHA'):exec(code,dict(export_helper=SimpleNamespace(WORKFLOW=multi.WORKFLOW)))
    exec(code,dict(export_helper=multi))


def test_missing_cleanup_dependency_fails_before_spawn(tmp_path,monkeypatch):
    import builtins
    ns,processes,marker=notebook_invoke(tmp_path,monkeypatch,FINITE)
    original=builtins.__import__
    def imported(name,*args,**kwargs):
        if name=='psutil':raise ModuleNotFoundError('fixture missing cleanup dependency')
        return original(name,*args,**kwargs)
    monkeypatch.setattr(builtins,'__import__',imported)
    with pytest.raises(ModuleNotFoundError,match='cleanup dependency'):ns['invoke']('plan')
    assert not processes and not list(ns['LOG_DIR'].iterdir())
    assert marker.read_bytes()==b'old verified receipt fixture\n'
