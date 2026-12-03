"""Small offline multi-run native fixtures; no Drive or real full-corpus benchmark."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import tarfile
from unittest.mock import Mock
import nbformat
import pyarrow.parquet as pq
import pytest
from scripts import m2_b2_audit as audit
from src.m2 import runner

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('m2_multi_test',ROOT/'scripts/m2_multi_export.py')
multi=importlib.util.module_from_spec(spec);spec.loader.exec_module(multi)
f=multi.flow


def make_archive(root,n):
    owner,ids=f.archive.expected_ids(n);aid=ids[0]
    source=root/'source'/aid.replace('.','-')/'v1';source.mkdir(parents=True)
    (source/'main.tex').write_text(r'\documentclass{article}\begin{document}\section{Result}Real fixture $x=y$ \cite{k}.\bibliography{refs}\end{document}',encoding='utf8')
    (source/'refs.bib').write_text('@article{k,title={Evidence},author={Doe, Jane},year={2024}}',encoding='utf8')
    files=['main.tex','refs.bib'];meta=dict(contract_version=2,arxiv_id=aid,mssv=owner,
        versions=dict(v1=dict(status='success',files=files,file_checksums={n:audit.sha(source/n) for n in files},bbl_policy=None)))
    for name in ('manifest.json','metadata.json'):(source.parent/name).write_bytes(runner.encoded(meta))
    archives=root/'archives';archives.mkdir(exist_ok=True)
    path=archives/f'cohort_{n:04d}_corpus.tar.gz'
    with tarfile.open(path,'w:gz') as tar:tar.add(source.parent,arcname=source.parent.name)
    h=audit.sha(path)
    path.with_name(path.name.removesuffix('.tar.gz')+'.manifest.json').write_bytes(runner.encoded(dict(
        cohort_number=n,archive_filename=path.name,archive_sha256=h,expected_ids=ids,expected_count=100,
        included_ids=[aid],included_count=1,omitted_count=99)))
    path.with_name(path.name+'.sha256').write_text(h+'  '+path.name+'\n',encoding='utf8')
    return archives


def cfg_for(root,slot=3):
    start,end=1+50*(slot-1),50*slot;owner,_=f.archive.expected_ids(start)
    shared=root/'shared';shared.mkdir(exist_ok=True)
    profile=shared/owner/'profiles'/'multi-test';multi.freeze(profile,local_development=True)
    return dict(student_id=owner,member_slot=slot,shared_output_root=str(shared),profile_dir=str(profile),
        input_roots=[str(root/'archives')],scratch_root=str(root/'scratch'),run_start_cohort=start,
        run_end_cohort=end,source_campaigns=[],run_campaigns=[],allow_local_development=True,allow_partial_export=True)


def fast_native():return lambda seconds:lambda version,fn,args:fn(*args)


@pytest.fixture(scope='module')
def staged_exports(tmp_path_factory):
    root=tmp_path_factory.mktemp('multi-staged');cfg=cfg_for(root)
    previous=runner.VersionExecutor;runner.VersionExecutor=fast_native()
    try:
        for n in range(101,151):make_archive(root,n)
        native=multi.native_config(cfg,101,150);ctx=f.context(native);ctx['root'].mkdir(parents=True)
        f.b2.publish(ctx['root']/'definition.json',runner.encoded(ctx['definition']))
        cfg['source_campaigns']=[dict(campaign=str(ctx['root']),profile_dir=native['profile_dir'])]
        snapshots={}
        for n in range(101,151):
            with f.b2.writer(ctx['root']):f.cohort_run(ctx,n)
            count=n-100
            if count in (5,29,40,50):snapshots[count]=multi.build_export(cfg)
        return root,cfg,snapshots
    finally:runner.VersionExecutor=previous


@pytest.mark.parametrize('count',[5,29,40,50])
def test_partial_export_all_required_sizes_and_frozen_snapshot(staged_exports,count,monkeypatch):
    root,cfg,snapshots=staged_exports;result=snapshots[count]
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('consolidation/audit must not parse')))
    before={p:audit.sha(p) for p in (root/'shared').rglob('*') if p.is_file()}
    checked=multi.audit_export(result['report'],cfg);s=checked['summary']
    assert len(s['included_cohorts'])==count and len(s['missing_cohorts'])==50-count
    assert s['publications']==s['versions']==s['raw_body_success_versions']==count
    assert s['release_label']=='PARTIAL_WORKING_OUTPUT' and not s['dataset_ready']
    assert s['processing_status']==('COMPLETE' if count==50 else 'PARTIAL')
    for name,schema in audit.arrow_schemas().items():assert pq.read_schema(Path(result['report'])/f'{name}.parquet')==schema
    assert all(audit.sha(p)==h for p,h in before.items())


def test_subset_plan_skips_earlier_campaign_and_rejects_other_member(staged_exports):
    _,cfg,_=staged_exports
    p=multi.plan(dict(cfg,run_start_cohort=130,run_end_cohort=150))
    assert p['already_verified']==list(range(130,151)) and not p['plans'] and not p['pending']
    with pytest.raises(ValueError,match='official'):multi.plan(dict(cfg,run_start_cohort=100))
    with pytest.raises(ValueError):multi.member(dict(cfg,student_id='24120035'))


@pytest.mark.parametrize('part',['duplicate','profile','checksum','owner','unknown-helper'])
def test_negative_provenance_and_duplicate_rejected(staged_exports,part):
    _,original,_=staged_exports;cfg=copy.deepcopy(original);restore={}
    try:
        if part=='duplicate':cfg['source_campaigns']*=2
        elif part=='owner':cfg['student_id']='24120010'
        elif part=='checksum':
            root=Path(cfg['source_campaigns'][0]['campaign']);p=root/'completed/0101.json';restore[p]=p.read_bytes();p.write_bytes(b'corrupt')
        else:
            p=Path(cfg['source_campaigns'][0]['profile_dir'])/'workflow.json';restore[p]=p.read_bytes();value=audit.read(p)
            if part=='profile':value['parser_fingerprint']='0'*64
            else:value['helper_sha256']='0'*64
            p.write_bytes(runner.encoded(value))
        with pytest.raises((ValueError,KeyError)):multi.build_export(cfg)
    finally:
        for p,data in restore.items():p.write_bytes(data)


def test_rechecksummed_export_value_corruption_rejected(staged_exports):
    _,cfg,snapshots=staged_exports;root=Path(snapshots[5]['report']);p=root/'bibtex.parquet'
    restore={q:q.read_bytes() for q in (p,root/'checksums.json',root/'REPORT_COMPLETE.json')}
    try:
        table=pq.read_table(p);rows=table.to_pylist();rows[0]['year']=1999
        import pyarrow as pa
        pq.write_table(pa.Table.from_pylist(rows,schema=table.schema),p)
        checks=audit.read(root/'checksums.json');checks[p.name]=audit.sha(p)
        (root/'checksums.json').write_bytes(runner.encoded(checks))
        (root/'REPORT_COMPLETE.json').write_bytes(runner.encoded(dict(checksums_sha256=audit.sha(root/'checksums.json'))))
        with pytest.raises(ValueError,match='Parquet'):multi.audit_export(root,cfg)
    finally:
        for q,data in restore.items():q.write_bytes(data)


def test_missing_receipts_never_report_ready_and_partial_opt_in(staged_exports):
    _,cfg,_=staged_exports
    with pytest.raises(ValueError,match='Partial'):multi.build_export(dict(cfg,allow_partial_export=False))
    cfg=dict(cfg,run_start_cohort=130,run_end_cohort=150)
    report=multi.operate(cfg,'report');assert report['summary']['versions']==50
    assert not list(Path(report['report']).glob('*.parquet'))


def test_error_0130_preserves_29_then_new_subset_and_legacy_helper(tmp_path,monkeypatch):
    cfg=cfg_for(tmp_path);monkeypatch.setattr(runner,'VersionExecutor',fast_native())
    for n in range(101,151):make_archive(tmp_path,n)
    # Run the actual published ef helper bytes; no fake hashes or rewritten identities.
    import subprocess
    old_root=tmp_path/'old-tools'
    subprocess.run(['git','-c','core.autocrlf=false','clone','--shared','--no-checkout',str(ROOT),str(old_root)],check=True,capture_output=True)
    subprocess.run(['git','-c','safe.directory='+old_root.as_posix(),'-C',str(old_root),'checkout','--detach','ef949d52c3b9a7aa25ec106abb3d8c2a27743d1c'],check=True,capture_output=True)
    old_path=old_root/'scripts/m2_final_export.py'
    s=importlib.util.spec_from_file_location('old_ef_production_fixture',old_path)
    old=importlib.util.module_from_spec(s);s.loader.exec_module(old)
    old_profile=Path(cfg['shared_output_root'])/cfg['student_id']/'profiles'/'old-ef'
    old.freeze(old_profile,tools_commit="ef949d52c3b9a7aa25ec106abb3d8c2a27743d1c",sequential=True)
    native=multi.native_config(cfg,101,150);native['profile_dir']=str(old_profile)
    native.update(member_slot=3,shared_output_root=cfg['shared_output_root'],output_root=cfg['shared_output_root'])
    original=old.cohort_run
    def stop(ctx,n):
        if n==130:raise RuntimeError('fixture storage failure at 0130')
        return original(ctx,n)
    monkeypatch.setattr(old,'cohort_run',stop)
    with pytest.raises(RuntimeError,match='0130'):old.operate(native,'run')
    root=Path(old.operate(native,'plan')['campaign']);markers={p:p.read_bytes() for p in root.glob('completed/*.json')}
    assert len(markers)==29 and not (root/'completed/0130.json').exists()
    cfg['source_campaigns']=[dict(campaign=str(root),profile_dir=str(old_profile))]
    report=multi.operate(cfg,'report');assert report['summary']['versions']==29 and report['summary']['workflow_failures']
    old_bytes={p:audit.sha(p) for p in root.rglob('*') if p.is_file()}
    cfg.update(run_start_cohort=130,run_end_cohort=150)
    p=multi.plan(cfg);assert p['pending']==list(range(130,151))
    parse=runner.run;seen=[]
    def only_missing(corpus,*a,**kw):
        n=int(Path(corpus).name.split('_')[1]);assert n>=130;seen.append(n)
        return parse(corpus,*a,**kw)
    monkeypatch.setattr(runner,'run',only_missing)
    multi.run(dict(cfg,planned_run_identity=p['plan_identity']))
    assert seen==list(range(130,151))
    cfg['run_campaigns']=[x['campaign'] for x in p['plans']]
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('no consolidation parse')))
    result=multi.build_export(cfg);assert result['summary']['versions']==50
    assert multi.audit_export(result['report'],cfg)['summary']['completed_cohorts']==list(range(101,151))
    assert all(audit.sha(p)==h for p,h in old_bytes.items()) and all(p.read_bytes()==data for p,data in markers.items())
    # Resume the new subset only; no parser calls, original campaigns still untouched.
    multi.run(cfg)
    assert all(audit.sha(p)==h for p,h in old_bytes.items())
    # An active older session may subsequently complete 0130. The frozen 29+21 export
    # remains valid, while a NEW selection of both now-overlapping sources must fail.
    monkeypatch.setattr(runner,'run',parse)
    ctx=old.context(native)
    with old.b2.writer(ctx['root']):original(ctx,130)
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('snapshot audit never parses')))
    assert multi.audit_export(result['report'],cfg)['summary']['versions']==50
    with pytest.raises(ValueError,match='Duplicate/conflicting cohort'):multi.build_export(cfg)



def test_new_subset_resume_after_interruption_and_shortcut(tmp_path,monkeypatch):
    cfg=cfg_for(tmp_path);monkeypatch.setattr(runner,'VersionExecutor',fast_native())
    for n in (130,131):make_archive(tmp_path,n)
    cfg.update(run_start_cohort=130,run_end_cohort=131)
    original=f.cohort_run
    def stop(ctx,n):
        if n==131:raise RuntimeError('fixture interruption')
        return original(ctx,n)
    monkeypatch.setattr(f,'cohort_run',stop);p=multi.plan(cfg)
    cfg['run_campaigns']=[x['campaign'] for x in p['plans']]
    with pytest.raises(RuntimeError):multi.run(cfg)
    report=multi.operate(cfg,'report');assert report['summary']['completed_cohorts']==[130]
    monkeypatch.setattr(f,'cohort_run',original)
    assert multi.run(cfg)['completed']==[130,131]
    alias=tmp_path/'shortcut'
    # Windows junction, like a resolved Drive shortcut, does not need symlink privilege.
    import subprocess
    r=subprocess.run(['cmd','/c','mklink','/J',str(alias),cfg['shared_output_root']],capture_output=True)
    assert r.returncode==0,r.stderr
    assert multi.member(dict(cfg,shared_output_root=str(alias)))[1]==Path(cfg['shared_output_root']).resolve()


def test_notebook_static_and_default_run_all():
    import ast
    nb=nbformat.read(ROOT/'notebooks/m2/M2_MultiRun_Colab.ipynb',as_version=4);nbformat.validate(nb)
    cells={c.id:c.source for c in nb.cells if c.cell_type=='code'}
    for c in cells.values():ast.parse(c)
    ns={};exec(cells['configuration'],ns)
    assert not ns['RUN_50_COHORTS'] and not ns['EXPORT_VERIFIED_COHORTS'] and not ns['GROUP_FINALIZE']
    ns.update(invoke=Mock(),SESSION_RUN_CAMPAIGNS=[],SESSION_PLAN=None,Path=Path)
    for name in ('run-resume','report','consolidate','group_finalize'):exec(cells[name],ns)
    ns['invoke'].assert_not_called()
    assert ns['PARSER_SHA']==f.PARSER_SHA and ns['PARSER_FINGERPRINT']==f.PARSER_FP



def test_external_bbl_consumption_and_provenance_in_consolidated_export(tmp_path,monkeypatch,m2_external_bbl):
    from tests.test_m2_final_external_bbl import corpus_triplet,pack_bbl
    cfg=cfg_for(tmp_path,slot=1);cfg.update(run_start_cohort=1,run_end_cohort=1)
    monkeypatch.setattr(runner,'VersionExecutor',fast_native())
    case=m2_external_bbl(aid='2508.07872');archives=tmp_path/'archives';archives.mkdir(exist_ok=True)
    external=tmp_path/'external';shutil.move(case['paper']/'bbl',external)
    corpus_triplet(case['paper'],archives);pack_bbl(external,archives)
    p=multi.plan(cfg);multi.run(cfg);cfg['run_campaigns']=[s['campaign'] for s in p['plans']]
    before={p:audit.sha(p) for p in Path(cfg['run_campaigns'][0]).rglob('*') if p.is_file()}
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('export does not parse')))
    out=multi.build_export(cfg);s=multi.audit_export(out['report'],cfg)['summary']
    assert s['external_bbl_usage'][0]['status']=='CONSUMED'
    assert s['external_bbl_usage'][0]['consumed_files']
    assert s['statuses']=={'success':1} and s['included_cohorts']==[1]
    assert all(audit.sha(p)==h for p,h in before.items())


def test_group_accepts_four_partial_exports_with_actual_coverage(tmp_path,monkeypatch):
    monkeypatch.setattr(runner,'VersionExecutor',fast_native());configs=[];exports=[]
    for slot in range(1,5):
        n=1+50*(slot-1);make_archive(tmp_path,n);cfg=cfg_for(tmp_path,slot)
        cfg.update(run_start_cohort=n,run_end_cohort=n)
        p=multi.plan(cfg);multi.run(cfg);cfg['run_campaigns']=[s['campaign'] for s in p['plans']]
        exports.append(multi.build_export(cfg)['report']);configs.append(cfg)
    cfg=dict(configs[0],member_snapshots=exports)
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('group must not parse')))
    before={p:audit.sha(p) for p in (tmp_path/'shared').rglob('*') if p.is_file()}
    result=multi.group_export(cfg);s=result['summary']
    assert s['included_cohorts']==[1,51,101,151] and len(s['missing_cohorts'])==196
    assert s['versions']==s['publications']==4 and not s['dataset_ready']
    assert s['release_label']=='PARTIAL_WORKING_OUTPUT'
    assert all(audit.sha(p)==h for p,h in before.items())
    for name,schema in audit.arrow_schemas().items():assert pq.read_schema(Path(result['report'])/f'{name}.parquet')==schema
    assert multi.group_export(cfg)==result
    with pytest.raises(ValueError,match='partial'):multi.group_export(dict(cfg,allow_partial_export=False))
    with pytest.raises(ValueError):multi.group_export(dict(cfg,member_snapshots=[exports[0]]*4))


def test_unknown_published_tools_rejected_not_relabelled(tmp_path):
    cfg=cfg_for(tmp_path)
    # Foreign source profile must be separate from the current verified exporter.
    original=Path(cfg['profile_dir'])/'native';foreign=tmp_path/'foreign-profile'
    shutil.copytree(original,foreign);p=foreign/'workflow.json'
    value=audit.read(p);value.update(identity_kind='IMMUTABLE_TOOLS_CHECKOUT',tools_commit='0'*40)
    p.write_bytes(runner.encoded(value));before={q:q.read_bytes() for q in foreign.iterdir() if q.is_file()}
    assert multi.verify(cfg)['identity_kind']=='LOCAL_DEVELOPMENT'
    with pytest.raises(ValueError,match='Unqualified'):multi.historical_profile(foreign,cfg)
    assert all(q.read_bytes()==data for q,data in before.items())


def test_snapshot_recipe_helper_and_denominator_tampering_rejected(staged_exports):
    _,cfg,snapshots=staged_exports;root=Path(snapshots[29]['report'])
    paths=[root/'benchmark_summary.json',root/'checksums.json',root/'REPORT_COMPLETE.json']
    restore={p:p.read_bytes() for p in paths}
    try:
        s=audit.read(paths[0]);s['raw_body_success_fraction_all']=.1;paths[0].write_bytes(runner.encoded(s))
        checks=audit.read(paths[1]);checks[paths[0].name]=audit.sha(paths[0]);paths[1].write_bytes(runner.encoded(checks))
        paths[2].write_bytes(runner.encoded(dict(checksums_sha256=audit.sha(paths[1]))))
        with pytest.raises(ValueError,match='metrics'):multi.audit_export(root,cfg)
    finally:
        for p,data in restore.items():p.write_bytes(data)


def test_notebook_report_after_failed_run_preserves_selected_campaigns(tmp_path):
    import ast
    nb=nbformat.read(ROOT/'notebooks/m2/M2_MultiRun_Colab.ipynb',as_version=4)
    cells={c.id:c.source for c in nb.cells if c.cell_type=='code'}
    ns={};exec(cells['configuration'],ns)
    actual=tmp_path/'started';actual.mkdir();(actual/'definition.json').write_text('{}')
    future=tmp_path/'not-started';inventory=tmp_path/'inventory.json';inventory.write_text('{}')
    ns.update(Path=Path,PROFILE=tmp_path/'profile',LOCAL_BASE=tmp_path/'local',SESSION_PLAN=None,SESSION_RUN_CAMPAIGNS=[],
        INVENTORY_REVIEWED=True,INVENTORY_REPORT=inventory,PUBLICATION_FOLDER_ID='selected-parent',publish_local=Mock(),STORE=Mock(),DRIVE_OBJECTS=Mock(),json=json,
        RUN_START_COHORT=130,RUN_END_COHORT=131,
        SESSION_CONFIGURATION=tuple(ns[k] for k in ('STUDENT_ID','MEMBER_SLOT','START_COHORT','END_COHORT','INPUT_ROOT','SHARED_OUTPUT_ROOT','PARSER_SHA','PARSER_FINGERPRINT','TOOLS_SHA')))
    fn=next(x for x in ast.parse(cells['mount-profile']).body if isinstance(x,ast.FunctionDef) and x.name=='request_config')
    exec(compile(ast.Module(body=[fn],type_ignores=[]),'notebook-request','exec'),ns)
    selected=[]
    def invoke(name,value=None):
        value=value or ns['request_config'](name);selected.append((name,copy.deepcopy(value)))
        if name=='plan':
            plans=[dict(campaign=str(actual),start=130,end=130,pending=[130]),dict(campaign=str(future),start=131,end=131,pending=[131])]
            if value['run_end_cohort']==130:plans=plans[:1]
            return dict(plans=plans,sources=[],completed=[],pending=[130,131],plan_identity='reviewed-plan-'+str(value['run_end_cohort']))
        if name=='run':raise RuntimeError('fixture interruption')
        return dict(summary=dict(included_cohorts=[130]),report='durable-report')
    ns['invoke']=invoke;exec(cells['plan'],ns);ns['RUN_50_COHORTS']=True
    with pytest.raises(RuntimeError,match='interruption'):exec(cells['run-resume'],ns)
    exec(cells['report'],ns)
    assert selected[-1][0]=='report' and selected[-1][1]['run_campaigns']==[str(actual)]
    assert selected[-2][1]['planned_run_identity']=='reviewed-plan-130'
    ns['publish_local'].assert_not_called()  # failed cohort never published as verified
    ns['RUN_CAMPAIGNS']=[str(future)]
    assert ns['request_config']('report')['run_campaigns']==[str(future)]  # explicit bad paths never silently removed
