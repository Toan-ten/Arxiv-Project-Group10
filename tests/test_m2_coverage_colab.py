"""Live workflow safety, cold concurrency and native output contracts."""
import copy
import gzip
import json
from pathlib import Path
import tarfile
from unittest.mock import Mock
import pytest
from scripts import m2_coverage_colab as m
from src.m2 import runner

PROSE=('Scientific observations are preserved across independent experiments and conditions. '
       'We evaluate mathematical evidence and report all uncertain source regions explicitly. ')*8


def triplet(root,number=1,papers=2):
    owner,ids=m.archive.expected_ids(number);source=root/'fixture';source.mkdir()
    for i,aid in enumerate(ids[:papers]):
        p=source/aid.replace('.','-');p.mkdir();versions={}
        for v in (1,2):
            d=p/f'v{v}';d.mkdir()
            raw=r'\documentclass{article}\begin{document}\section{Evidence}'+PROSE+r' $x=y$ \cite{k}.'
            if v==2:raw+=r'\unknownscientific{Opaque scientific $z=1$}'+PROSE
            raw+=r'\bibliography{refs}\end{document}'
            (d/'main.tex').write_text(raw,encoding='utf-8')
            (d/'refs.bib').write_text('@article{k,title={Evidence},author={Doe, Jane},year={2024}}',encoding='utf-8')
            versions[f'v{v}']=dict(status='success',files=['main.tex','refs.bib'],file_checksums={n:m.filehash(d/n) for n in ['main.tex','refs.bib']},bbl_policy=None)
        value=dict(contract_version=2,arxiv_id=aid,mssv=owner,versions=versions)
        for name in ['manifest.json','metadata.json']:(p/name).write_bytes(m.encoded(value))
    archives=root/'archives';archives.mkdir();name=f'cohort_{number:04d}_corpus'
    with tarfile.open(archives/(name+'.tar.gz'),'w:gz') as t:
        for p in source.iterdir():t.add(p,arcname=p.name)
    digest=m.filehash(archives/(name+'.tar.gz'))
    (archives/(name+'.manifest.json')).write_bytes(m.encoded(dict(cohort_number=number,archive_filename=name+'.tar.gz',archive_sha256=digest,expected_ids=ids,expected_count=100,included_ids=ids[:papers],included_count=papers,omitted_count=100-papers)))
    (archives/(name+'.tar.gz.sha256')).write_text(digest+'  '+name+'.tar.gz',encoding='utf-8')
    return archives


@pytest.fixture
def cfg(tmp_path,monkeypatch):
    archives=triplet(tmp_path)
    # Unit tests exercise the real parser and gates; bounded spawn integration is
    # covered by the separate workers=1/2 test and real-source smoke.
    class InlineExecutor:
        def __init__(self,seconds):self.spent={}
        def __call__(self,version,fn,args):return fn(*args)
    monkeypatch.setattr(m,'VersionExecutor',InlineExecutor)
    monkeypatch.setattr(m,'call_with_timeout',lambda fn,args,seconds:fn(*args))
    return dict(student_id='24120010',start_cohort=1,end_cohort=1,workers=1,input_roots=[str(archives)],output_root=str(tmp_path/'output'),scratch_root=str(tmp_path/'scratch'),runtime_sha=m.PARSER_SHA,local_development=True,smoke_publications=1,parse_timeout_seconds=300)


def test_plan_no_durable_write_and_worker_count_identity(cfg):
    first=m.context(cfg);second=m.context(dict(cfg,workers=2))
    assert first['identity']==second['identity'] and first['campaign']==second['campaign']
    assert m.operate(cfg,'plan')['selected']==[1]
    assert not Path(cfg['output_root']).exists()


def test_fresh_resume_three_tables_partial_and_input_unchanged(cfg,monkeypatch):
    before={p.name:m.filehash(p) for p in Path(cfg['input_roots'][0]).iterdir()}
    result=m.operate(cfg,'run');assert result['versions']==4
    assert result['statuses']=={'strict_success':2,'partial_success':2}
    assert result['strict_success_rate']==.5 and result['body_export_coverage_rate']==1
    assert result['scope_complete'] and result['dataset_ready'] is False
    ctx=m.context(cfg);marker=ctx['campaign']/'completed/0001.json';old=marker.read_bytes()
    monkeypatch.setattr(m,'publication_worker',Mock(side_effect=AssertionError('Must not parse verified checkpoint')))
    assert m.operate(cfg,'resume')==result
    assert m.operate(cfg,'report')==result and marker.read_bytes()==old
    assert before=={p.name:m.filehash(p) for p in Path(cfg['input_roots'][0]).iterdir()}
    receipt=m.read(marker);assert all(receipt['rows'][k]>0 for k in runner.TABLE_COLUMNS)


def test_smoke_checkpoints_reused_without_false_cohort_completion(cfg,monkeypatch):
    m.operate(cfg,'smoke');ctx=m.context(cfg)
    assert not list((ctx['campaign']/'completed').glob('*.json'))
    original=m.publication_worker
    def only_missing(job):
        assert not job['path'].endswith('2508-07872');return original(job)
    monkeypatch.setattr(m,'publication_worker',only_missing)
    m.operate(cfg,'resume')
    assert m.read(ctx['campaign']/'completed/0001.json')['cache_reused']==1


def test_interruption_keeps_checkpoint_no_marker_and_resume(cfg,monkeypatch):
    original=m.publication_worker;counter=[0]
    def interrupted(job):
        counter[0]+=1
        if counter[0]==2:raise KeyboardInterrupt('test interrupted')
        return original(job)
    monkeypatch.setattr(m,'publication_worker',interrupted)
    with pytest.raises(KeyboardInterrupt):m.operate(cfg,'run')
    ctx=m.context(cfg);old=next((ctx['campaign']/'checkpoints').glob('*.gz')).read_bytes()
    assert not (ctx['campaign']/'completed/0001.json').exists()
    assert not (ctx['campaign']/'.coverage-first-writer.lock').exists()
    monkeypatch.setattr(m,'publication_worker',original);m.operate(cfg,'resume')
    assert old==next((ctx['campaign']/'checkpoints').glob('*.gz')).read_bytes()


@pytest.mark.parametrize('kind',['checkpoint','package','receipt'])
def test_corruption_rejected(cfg,kind):
    m.operate(cfg,'run');ctx=m.context(cfg)
    if kind=='checkpoint':
        marker=ctx['campaign']/'completed/0001.json'
        # Test-owned marker is moved, never production checkpoint evidence.
        marker.rename(marker.with_suffix('.saved'))
        p=next((ctx['campaign']/'checkpoints').glob('*.gz'));p.write_bytes(b'corrupt')
    elif kind=='package':
        p=next((ctx['campaign']/'packages').glob('*.zip'));p.write_bytes(b'corrupt')
    else:
        p=ctx['campaign']/'completed/0001.json';r=m.read(p);r['versions']+=1;p.write_bytes(m.encoded(r))
    with pytest.raises((ValueError,OSError,EOFError)):m.operate(cfg,'resume')


def test_lock_not_automatically_removed_and_exact_token_recovery(cfg):
    ctx=m.context(cfg);ctx['campaign'].mkdir(parents=True);p=ctx['campaign']/'.coverage-first-writer.lock'
    value=dict(token='stopped-fixture-owner',pid=-1);p.write_bytes(m.encoded(value));old=p.read_bytes()
    with pytest.raises(ValueError,match='Writer claim'):m.operate(cfg,'smoke')
    assert p.read_bytes()==old
    m.operate(dict(cfg,resume_lock_token=value['token']),'smoke')
    assert (ctx['campaign']/'retired-writer-stopped-fixture-owner.json').read_bytes()==old


@pytest.mark.parametrize('bad',[dict(student_id='24120035'),dict(workers=0),dict(start_cohort=0),dict(end_cohort=201)])
def test_config_negative_guards(cfg,bad):
    with pytest.raises(ValueError):m.context(dict(cfg,**bad))


def test_wrong_runtime_and_parser_are_rejected(cfg,monkeypatch):
    with pytest.raises(ValueError,match='immutable'):m.runtime(dict(cfg,local_development=False,runtime_sha='0'*40))
    monkeypatch.setattr(runner,'parser_fingerprint',lambda:'bad')
    with pytest.raises(ValueError,match='fingerprint'):m.runtime(cfg)


def test_missing_triplet_and_duplicate_root_fail(cfg):
    with pytest.raises(ValueError,match='Duplicate'):m.context(dict(cfg,input_roots=cfg['input_roots']*2))
    next(Path(cfg['input_roots'][0]).glob('*.sha256')).rename(Path(cfg['input_roots'][0])/'saved-checksum')
    with pytest.raises(ValueError,match='triplet'):m.context(cfg)


def test_group_report_checks_unique_cohorts_and_reaudits(cfg):
    m.operate(cfg,'run');ctx=m.context(cfg);g=dict(cfg,group_campaigns=[str(ctx['campaign'])])
    report=m.group_report(g);assert report['versions']==4 and not report['all_200_cohorts_complete']
    assert m.read(Path(report['durable_report'])/'benchmark_summary.json')==report
    assert (Path(report['durable_report'])/'REPORT_COMPLETE.json').exists()
    with pytest.raises(ValueError,match='unique'):m.group_report(dict(g,group_campaigns=g['group_campaigns']*2))


def test_checkpoint_paper_source_binding(cfg):
    m.operate(cfg,'run');ctx=m.context(cfg);p=next((ctx['campaign']/'checkpoints').glob('*.gz'))
    outer=json.loads(gzip.decompress(p.read_bytes()));identity=outer['payload']['identity']
    with pytest.raises(ValueError,match='publication'):m.checkpoint(p,identity,'wrong')
    with pytest.raises(ValueError,match='source'):m.checkpoint(p,identity,source_fingerprint='wrong')


def test_no_unconfirmed_or_large_cold_benchmark(cfg):
    with pytest.raises(ValueError,match='CONFIRM'):m.benchmark(cfg)
    with pytest.raises(ValueError,match='1-2'):m.benchmark(dict(cfg,confirm_cold_benchmark=True,end_cohort=3))


def test_real_spawn_workers_one_two_full_payload_equal(tmp_path):
    archives=triplet(tmp_path,papers=1)
    cfg=dict(student_id='24120010',start_cohort=1,end_cohort=1,workers=1,input_roots=[str(archives)],output_root=str(tmp_path/'output'),scratch_root=str(tmp_path/'scratch'),runtime_sha=m.PARSER_SHA,local_development=True,parse_timeout_seconds=300)
    results=[]
    for workers in (1,2):
        c=dict(cfg,workers=workers,output_root=str(tmp_path/f'output-{workers}'),scratch_root=str(tmp_path/f'scratch-{workers}'))
        m.operate(c,'run');ctx=m.context(c);results.append(m.read(ctx['campaign']/'completed/0001.json'))
    assert results[0]['table_payload_sha256']==results[1]['table_payload_sha256']
    assert results[0]['statuses']==results[1]['statuses']==dict(strict_success=1,partial_success=1)


def test_notebook_cpu_syntax_manual_actions_and_immutable_guard():
    import ast,nbformat
    nb=nbformat.read(m.REPO/'notebooks/m2/M2_CoverageFirst_Colab.ipynb',as_version=4);nbformat.validate(nb)
    code='\n'.join(c.source for c in nb.cells if c.cell_type=='code')
    for cell in nb.cells:
        if cell.cell_type=='code':ast.parse(cell.source)
    assert 'start_new_session=True' in code and 'os.killpg' in code
    assert 'RUN_EXPORT = False' in code and 'RUN_RESUME = False' in code
    assert 'local_development=False' in code and 'PARSER_FINGERPRINT' in code
    assert 'M2_CoverageFirst_Output' in code and 'M2_Group10_Output' not in code
    assert 'pyarrow==26.0.1' in code


def test_group_denominators_are_version_weighted_not_mean_of_rates(monkeypatch):
    ctx=dict(identity={'profile':{'runtime':'one'}},items={1:{},2:{}})
    receipt=dict(rows={'elements':4,'hierarchy':3,'bibtex':1},timings={})
    def completed(_,n):
        records=[dict(arxiv_id=f'paper-{n}',version=v,status=status) for v,status in enumerate(
            ['strict_success'] if n==1 else ['partial_success','failed','diagnostic_only'],1)]
        return receipt,records
    monkeypatch.setattr(m,'completed',completed)
    result,_=m.summarize([ctx])
    assert result['versions']==4 and result['strict_success_rate']==.25
    assert result['body_export_coverage_rate']==.5 and result['dataset_ready'] is False
    with pytest.raises(ValueError,match='Duplicate completed'):m.summarize([ctx,ctx])


def test_notebook_interrupt_signals_entire_group_and_preserves_local_log(tmp_path):
    import ast,nbformat,types,signal
    nb=nbformat.read(m.REPO/'notebooks/m2/M2_CoverageFirst_Colab.ipynb',as_version=4)
    cell=next(c.source for c in nb.cells if c.cell_type=='code' and 'def invoke(' in c.source)
    function=next(node for node in ast.parse(cell).body if isinstance(node,ast.FunctionDef) and node.name=='invoke')
    calls=[]
    class Events:
        def put(self,value):pass
        def get(self,timeout):raise KeyboardInterrupt('test stop')
    class Process:
        pid=1234;stdout=[]
        def wait(self,timeout=None):calls.append(('wait',timeout));return 0
    def killpg(pid,sig):
        calls.append(('signal',pid,sig))
        if sig==signal.SIGTERM:raise ProcessLookupError()
    ns=dict(pathlib=types.SimpleNamespace(Path=lambda _:tmp_path),json=json,sys=types.SimpleNamespace(executable='python'),
            queue=types.SimpleNamespace(Queue=Events,Empty=Exception),threading=types.SimpleNamespace(Thread=lambda **_:types.SimpleNamespace(start=lambda:None)),
            time=types.SimpleNamespace(monotonic=lambda:0,sleep=lambda s:calls.append(('sleep',s))),
            subprocess=types.SimpleNamespace(Popen=lambda *a,**k:Process(),PIPE=-1,STDOUT=-2),REPO=m.REPO,
            os=types.SimpleNamespace(killpg=killpg),signal=types.SimpleNamespace(SIGINT=signal.SIGINT,SIGTERM=signal.SIGTERM,SIGKILL=9))
    exec(compile(ast.Module(body=[function],type_ignores=[]),'invoke','exec'),ns)
    with pytest.raises(KeyboardInterrupt):ns['invoke']('plan',{'runtime_sha':'fixture'})
    assert ('signal',1234,signal.SIGINT) in calls and ('signal',1234,signal.SIGTERM) in calls
    assert ('wait',10) in calls and len(list(tmp_path.glob('*.log')))==1


def test_parallel_phase_intervals_are_not_added_as_serial_wall_time():
    assert m.active_seconds([(1,4),(2,3),(3,5),(8,10)])==6
    assert m.active_seconds([])==0
    with pytest.raises(ValueError):m.active_seconds([(2,1)])


def test_cold_benchmark_fresh_outputs_and_durable_summary(tmp_path):
    archives=triplet(tmp_path,papers=1)
    cfg=dict(student_id='24120010',start_cohort=1,end_cohort=1,workers=2,input_roots=[str(archives)],output_root=str(tmp_path/'output'),scratch_root=str(tmp_path/'scratch'),runtime_sha=m.PARSER_SHA,local_development=True,parse_timeout_seconds=300,confirm_cold_benchmark=True)
    result=m.benchmark(cfg)
    assert result['full_payload_equal'] and result['speedup']>0
    durable=Path(result['durable_comparison_path'])
    assert durable.is_relative_to(Path(cfg['output_root'])) and m.read(durable)==result
    for run in result['values']:
        assert all(r['cache_reused']==0 for r in run['receipts'])
        t=run['receipts'][0]['timings']
        assert t['parquet_export_seconds']>=0 and t['export_audit_seconds']>=0
        assert t['parsing_active_wall_seconds']>=0 and t['worker_audit_active_wall_seconds']>=0
