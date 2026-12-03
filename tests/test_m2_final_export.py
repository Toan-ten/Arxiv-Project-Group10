"""Offline native export, immutable receipts and streaming finalization contracts."""
import copy
import json
from pathlib import Path
import shutil
from unittest.mock import Mock, call
import nbformat
import pytest
import pyarrow as pa
import pyarrow.parquet as pq
from scripts import m2_final_export as flow, m2_b2_audit as audit, m2_b2_release as b2
from src.m2 import runner
from tests.test_m2_b2_workflow import fixture_archive


@pytest.fixture
def config(tmp_path,monkeypatch):
    monkeypatch.setattr(runner,"VersionExecutor",lambda seconds:lambda ver,fn,args:fn(*args))
    for n in (1,2):
        aid,path=fixture_archive(tmp_path,n,conflict=n==2)
        _,ids=flow.archive.expected_ids(n);h=audit.sha(path)
        path.with_name(path.name.removesuffix('.tar.gz')+'.manifest.json').write_bytes(runner.encoded(dict(
            archive_sha256=h,cohort_number=n,archive_filename=path.name,expected_ids=ids,
            expected_count=100,included_ids=[aid],included_count=1,omitted_count=99)))
        path.with_name(path.name+'.sha256').write_text(h+'  '+path.name+'\n',encoding='utf8')
    profile=tmp_path/'profile';flow.freeze(profile,local_development=True)
    return dict(profile_dir=str(profile),student_id='student-test',start_cohort=1,end_cohort=2,
        input_roots=[str(tmp_path/'archives')],output_root=str(tmp_path/'output'),scratch_root=str(tmp_path/'scratch'),
        allow_local_development=True,allow_partial_export=True)


def completed(config):
    result=flow.operate(config,'run');cfg=dict(config,campaign=result['campaign'])
    return result,cfg


def test_plan_read_only_and_real_native_export_resume_report_finalize(config,monkeypatch):
    plan=flow.operate(config,'plan')
    assert plan['pending']==[1,2] and not Path(config['output_root']).exists()
    before={p.name:audit.sha(p) for p in Path(config['input_roots'][0]).iterdir()}
    result,cfg=completed(config);root=Path(result['campaign']);s=result['summary']
    assert s['versions']==8 and s['publications']==2 and s['raw_body_success_versions']==4
    assert s['quarantined_body_versions']==2 and s['gate_accepted_body_versions']==2
    assert s['raw_body_success_fraction_all']==.5 and s['raw_body_success_fraction_eligible']==1
    assert s['gate_accepted_fraction_all']==.25 and not s['dataset_ready']
    assert s['bibliography_after_dedup']==s['tables']['bibtex'] and s['bibliography_before_dedup']>=s['bibliography_after_dedup']
    assert s['elements_before_dedup']>=s['elements_after_dedup']==s['tables']['elements']
    markers={p:p.read_bytes() for p in root.glob('completed/*.json')}
    assert len(markers)==2 and list(root.glob('results/*/*/native/*/data/elements/*.parquet'))
    assert len(list(root.glob('cohort_reports/*.json')))==2
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('no duplicate parse')))
    monkeypatch.setattr(flow.archive,'extract_archive',Mock(side_effect=AssertionError('no reextract')))
    assert flow.operate(cfg,'resume')==result
    assert flow.operate(cfg,'report')==result
    final=flow.operate(cfg,'finalize');out=Path(final['report'])
    for name,schema in audit.arrow_schemas().items():
        assert pq.read_schema(out/f'{name}.parquet')==schema
        assert pq.ParquetFile(out/f'{name}.parquet').metadata.num_rows==s['tables'][name]
    assert final['summary']['release_label']=='PARTIAL_WORKING_OUTPUT'
    assert any('x=y' in (r['content'] or '') for r in pq.read_table(out/'elements.parquet').to_pylist())
    assert all(p.read_bytes()==data for p,data in markers.items())
    assert before=={p.name:audit.sha(p) for p in Path(config['input_roots'][0]).iterdir()}
    assert flow.operate(cfg,'finalize')==final
    assert not list(out.parent.glob('.pending-*'))


def test_resume_after_scratch_loss_uses_verified_receipts(config,monkeypatch):
    result,cfg=completed(config)
    shutil.rmtree(config['scratch_root'])  # Test-owned temporary fixture only.
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('no reparse')))
    assert flow.operate(cfg,'resume')==result
    assert flow.operate(cfg,'finalize')['summary']['versions']==8


def test_interruption_preserves_completed_and_resumes(config,monkeypatch):
    original=flow.cohort_run
    def stop(ctx,n):
        if n==2:raise KeyboardInterrupt('fixture interruption')
        return original(ctx,n)
    monkeypatch.setattr(flow,'cohort_run',stop)
    with pytest.raises(KeyboardInterrupt):flow.operate(config,'run')
    root=Path(flow.operate(config,'plan')['campaign']);marker=root/'completed/0001.json';old=marker.read_bytes()
    partials=list(root.glob('reports/*/benchmark_summary.json'))
    assert audit.read(partials[0])['processing_status']=='PARTIAL'
    with pytest.raises(ValueError,match='all requested'):
        flow.operate(dict(config,campaign=str(root)),'finalize')
    monkeypatch.setattr(flow,'cohort_run',original)
    run=runner.run
    def only_second(corpus,*args,**kw):
        assert Path(corpus).name!='cohort_0001_corpus'
        return run(corpus,*args,**kw)
    monkeypatch.setattr(runner,'run',only_second)
    assert flow.operate(config,'resume')['summary']['versions']==8
    assert marker.read_bytes()==old


@pytest.mark.parametrize('part',['fingerprint','helper','commit','runtime','policy'])
def test_profile_mismatch_rejected_before_output(config,part):
    path=Path(config['profile_dir'])/'workflow.json';p=audit.read(path)
    if part=='fingerprint':p['parser_fingerprint']='0'*64
    elif part=='helper':p['helper_sha256']='0'*64
    elif part=='commit':p['parser_sha']='0'*40
    elif part=='runtime':p['runtime_files']['src/m2/parser.py']='0'*64
    else:p['bibliography_policy']='wrong'
    path.write_bytes(runner.encoded(p))
    with pytest.raises(ValueError):flow.operate(config,'plan')
    assert not Path(config['output_root']).exists()


@pytest.mark.parametrize('part',['archive','sidecar','manifest','missing','duplicate'])
def test_input_triplets_reject_corruption_missing_and_duplicates(config,tmp_path,part):
    root=Path(config['input_roots'][0]);name='cohort_0001_corpus'
    if part=='duplicate':
        duplicate=tmp_path/'duplicate';duplicate.mkdir()
        for p in root.glob(name+'*'):shutil.copyfile(p,duplicate/p.name)
        config['input_roots'].append(str(duplicate))
    elif part=='missing':(root/(name+'.manifest.json')).unlink()
    else:
        suffix={'archive':'.tar.gz','manifest':'.manifest.json','sidecar':'.tar.gz.sha256'}[part]
        p=root/(name+suffix);p.write_bytes(p.read_bytes()+b'tamper')
    with pytest.raises((ValueError,json.JSONDecodeError)):flow.operate(config,'plan')
    assert not Path(config['output_root']).exists()


@pytest.mark.parametrize('part',['parquet','checkpoint','metrics','marker','quality','input_receipt'])
def test_durable_tampering_cannot_resume(config,part):
    result,cfg=completed(config);root=Path(result['campaign'])
    if part=='parquet':p=next(root.glob('results/*/*/native/*/data/bibtex/*.parquet'))
    elif part=='checkpoint':p=next(root.glob('results/*/*/native/*/papers/*/result.json'))
    elif part=='metrics':p=next(root.glob('metrics/*.json'))
    elif part=='marker':p=next(root.glob('completed/*.json'))
    elif part=='input_receipt':p=next(root.glob('inputs/*.json'))
    else:p=next(root.glob('results/*/*/quality.json'))
    p.write_bytes(p.read_bytes()+b'tamper')
    with pytest.raises((ValueError,json.JSONDecodeError)):flow.operate(cfg,'resume')


def test_smoke_separate_all_siblings_and_cannot_finalize(config):
    config['end_cohort']=1
    smoke=flow.operate(config,'smoke');plan=flow.operate(config,'plan')
    assert smoke['campaign']!=plan['campaign'] and smoke['summary']['versions']==4
    with pytest.raises(ValueError):flow.operate(dict(config,campaign=smoke['campaign']),'finalize')


def test_strict_finalization_refuses_quarantine_and_omissions(config):
    _,cfg=completed(config);cfg['allow_partial_export']=False
    with pytest.raises(ValueError,match='Incomplete/uncertified'):flow.operate(cfg,'finalize')
    assert not list(Path(cfg['campaign']).glob('finalized/*/REPORT_COMPLETE.json'))


def test_wrong_version_bibliography_still_fails_native_gate(config,monkeypatch):
    original=runner.parse_versions
    def invalid(*a,**kw):
        payload=original(*a,**kw);payload['versions'][0]['bibliography_evidence']=[]
        return payload
    monkeypatch.setattr(runner,'parse_versions',invalid)
    with pytest.raises(ValueError,match='own.version'):flow.operate(config,'run')
    assert not list(Path(config['output_root']).rglob('completed/*.json'))


def test_rechecksummed_consolidated_value_change_rejected(config):
    _,cfg=completed(config);result=flow.operate(cfg,'finalize');root=Path(result['report']);p=root/'bibtex.parquet'
    t=pq.read_table(p);rows=t.to_pylist();rows[0]['year']=1999
    pq.write_table(pa.Table.from_pylist(rows,schema=t.schema),p,compression='zstd')
    checks=audit.read(root/'checksums.json');checks[p.name]=audit.sha(p)
    (root/'checksums.json').write_bytes(runner.encoded(checks))
    (root/'REPORT_COMPLETE.json').write_bytes(runner.encoded(dict(checksums_sha256=audit.sha(root/'checksums.json'))))
    with pytest.raises(ValueError,match='values differ'):flow.operate(cfg,'finalize')


def test_writer_lock_preserved(config):
    root=Path(flow.operate(config,'plan')['campaign']);root.mkdir(parents=True)
    with b2.writer(root):
        old=(root/'.b2-writer.lock').read_bytes()
        with pytest.raises(ValueError,match='writer lock'):flow.operate(config,'run')
        assert (root/'.b2-writer.lock').read_bytes()==old


def test_tools_release_cannot_use_uncommitted_or_blank_sha(tmp_path):
    pins=dict(expected_parser_sha=flow.parser_sha(),expected_parser_fingerprint=flow.parser_fp())
    with pytest.raises(ValueError,match='TOOLS_SHA'):flow.freeze(tmp_path/'p',**pins)
    with pytest.raises(ValueError):flow.freeze(tmp_path/'q','0'*40,**pins)


@pytest.mark.parametrize('pins',[{},dict(expected_parser_sha='0'*40),dict(expected_parser_fingerprint='0'*64),
                                 dict(expected_parser_sha='main',expected_parser_fingerprint='x')])
def test_release_freeze_requires_the_notebook_parser_pins(tmp_path,pins):
    full=dict(expected_parser_sha=flow.parser_sha(),expected_parser_fingerprint=flow.parser_fp())
    if pins:full.update(pins)
    else:full={}
    with pytest.raises(ValueError,match='parser runtime'):flow.freeze(tmp_path/'p','1'*40,**full)
    assert not (tmp_path/'p'/'workflow.json').exists()


def test_tolerant_profile_is_recorded_and_reaches_the_native_definition(config,tmp_path,monkeypatch):
    profile=tmp_path/'tolerant-profile'
    value=flow.freeze(profile,local_development=True,tolerant=True)
    assert value['tolerant'] is True and flow.tolerant_policy(value)=='adr-003-v1'
    with pytest.raises(ValueError,match='boolean'):flow.freeze(tmp_path/'bad',local_development=True,tolerant='yes')
    seen=[]
    original=runner.run
    def spy(*args,**kwargs):
        seen.append(kwargs.get('tolerant'));return original(*args,**kwargs)
    monkeypatch.setattr(runner,'run',spy)
    result=flow.operate(dict(config,profile_dir=str(profile)),'run')
    assert seen and all(value is True for value in seen)
    definitions=list(Path(result['campaign']).glob('results/*/*/native/*/definition.json'))
    assert definitions and all(json.loads(p.read_text())['unverified_constructs_policy']=='adr-003-v1' for p in definitions)
    strict=flow.operate(config,'run')
    assert strict['campaign']!=result['campaign']


def test_duplicate_publications_rejected_even_if_individually_audited(config,monkeypatch):
    _,cfg=completed(config);original=flow.inspect_cohort
    def duplicate(ctx,n):
        checked=original(ctx,n)
        if n==2:checked['papers']=['2508.07872']
        return checked
    monkeypatch.setattr(flow,'inspect_cohort',duplicate)
    with pytest.raises(ValueError,match='Duplicate publication'):flow.operate(cfg,'finalize')


def test_notebooks_validate_static_and_do_not_autorun_parser():
    import ast
    nb=nbformat.read(Path(flow.__file__).resolve().parents[1]/'notebooks/m2/M2_Colab.ipynb',as_version=4);nbformat.validate(nb)
    for cell in nb.cells:
        if cell.cell_type=='code':ast.parse(cell.source)
    config_source=next(c.source for c in nb.cells if c.id=='configuration')
    values={};exec(config_source,values)
    assert values['RUN_50_COHORTS'] is False and values['GROUP_FINALIZE'] is False and values['START_COHORT']==101 and values['END_COHORT']==150 and values['MEMBER_SLOT']==3
    import re as _re
    assert _re.fullmatch(r'[0-9a-f]{40}',values['PARSER_SHA']) and _re.fullmatch(r'[0-9a-f]{64}',values['PARSER_FINGERPRINT'])
    assert values['TOLERANT'] is True  # ADR-003 accepted: the group runs tolerant
    mount=next(c.source for c in nb.cells if c.id=='mount-profile')
    assert '"--parser-sha", PARSER_SHA, "--parser-fingerprint", PARSER_FINGERPRINT' in mount and '"--tolerant"' in mount
    assert values['ALLOW_PARTIAL_EXPORT'] is False
    # Both lifecycle states are explicit: an unpublished blank pin must fail Setup;
    # a published full SHA must identify the exact qualified helper Git blob.
    import re
    setup=next(c.source for c in nb.cells if c.id=='setup')
    gate=next(node for node in ast.parse(setup).body if isinstance(node,ast.Assert)
              and 're.fullmatch' in ast.unparse(node.test) and 'TOOLS_SHA' in ast.unparse(node.test))
    pin_guard=compile(ast.Module(body=[gate],type_ignores=[]),'<tools-pin-guard>','exec')
    for invalid in ('','main','1'*39,'G'*40):
        with pytest.raises(AssertionError):exec(pin_guard,dict(re=re,TOOLS_SHA=invalid))
    if values['TOOLS_SHA']:
        exec(pin_guard,dict(re=re,TOOLS_SHA=values['TOOLS_SHA']))
        flow.committed(Path(flow.__file__).resolve().parents[1],values['TOOLS_SHA'],
                       {flow.SELF:audit.sha(Path(flow.__file__))})


@pytest.mark.parametrize('start,end',[(0,1),(1,201),(2,1),(True,2)])
def test_config_range_negative_guard(config,start,end):
    config.update(start_cohort=start,end_cohort=end)
    with pytest.raises(ValueError,match='Cohort range'):flow.operate(config,'plan')
    assert not Path(config['output_root']).exists()


@pytest.mark.parametrize('value',['../member','member/name',''])
def test_member_path_negative_guard(config,value):
    config['student_id']=value
    with pytest.raises(ValueError,match='STUDENT_ID'):flow.operate(config,'plan')
    assert not Path(config['output_root']).exists()


def test_cpu_only_gate(config,monkeypatch):
    monkeypatch.setenv('COLAB_GPU','1')
    with pytest.raises(ValueError,match='CPU'):flow.operate(config,'plan')
    assert not Path(config['output_root']).exists()


def test_native_fingerprint_negative_guard(config,monkeypatch):
    monkeypatch.setattr(runner,'parser_fingerprint',lambda:'0'*64)
    with pytest.raises(ValueError,match='identity'):flow.operate(config,'plan')
    assert not Path(config['output_root']).exists()


def notebook_ui(tmp_path):
    """Only UI cells, mocked transport; not a claim of Linux/Colab execution."""
    import re
    nb=nbformat.reads(flow.git(Path(flow.__file__).resolve().parents[1],'show','739539ad9ad4a3a972c3a5a94170856ee1929230:notebooks/m2/M2_Colab.ipynb').decode('utf8'),as_version=4)
    cells={c.id:c.source for c in nb.cells if c.cell_type=='code'}
    ns={};exec(cells['configuration'],ns)
    ns.update(Path=Path,json=json,re=re,TOOLS_SHA='1'*40,SHARED_OUTPUT_ROOT=str(tmp_path/'drive'),export_helper=flow)
    ns['SETUP_IDENTITY']=(ns['PARSER_SHA'],ns['PARSER_FINGERPRINT'],ns['TOOLS_SHA'])
    profile=Path(ns['SHARED_OUTPUT_ROOT'])/ns['STUDENT_ID']/'profiles'/ns['TOOLS_SHA'];profile.mkdir(parents=True)
    (profile/'workflow.json').write_text('{}')  # UI-only scaffold, never passed to native verification.
    exec(cells['ui-actions'],ns)
    return ns,cells


def arm_ui(ns,name):
    ns.update(ACTION=name,ARMED_ACTION=name,REQUEST_TOKEN=object())


def test_combined_default_run_all_only_invokes_plan(tmp_path):
    ns,cells=notebook_ui(tmp_path)
    ns['invoke']=Mock(return_value=dict(campaign=str(tmp_path/'campaign'),completed=[],pending=[101]))
    for name in ('plan','smoke','run','resume','discover','report','finalize','group_finalize'):exec(cells[name],ns)
    assert ns['invoke'].call_args_list==[call('plan')]
    exec(cells['plan'],ns)
    assert ns['invoke'].call_count==1


def test_changing_action_without_configuration_rearm_is_rejected(tmp_path):
    ns,cells=notebook_ui(tmp_path);ns['ACTION']='RUN';ns['invoke']=Mock()
    with pytest.raises(AssertionError):exec(cells['run'],ns)
    ns['invoke'].assert_not_called()


def test_ui_config_reads_latest_values_and_rejects_changed_setup_sha(tmp_path):
    ns,_=notebook_ui(tmp_path)
    before=ns['request_config']()
    ns.update(STUDENT_ID='24120260',MEMBER_SLOT=4,START_COHORT=151,END_COHORT=200,ALLOW_PARTIAL_EXPORT=True)
    profile=Path(ns['SHARED_OUTPUT_ROOT'])/ns['STUDENT_ID']/'profiles'/ns['TOOLS_SHA'];profile.mkdir(parents=True)
    (profile/'workflow.json').write_text('{}')
    after=ns['request_config']()
    assert after['student_id']=='24120260' and after['start_cohort']==151 and after['end_cohort']==200
    assert after['allow_partial_export'] is True and before!=after
    ns['TOOLS_SHA']='2'*40
    with pytest.raises(AssertionError):ns['request_config']()


def test_smoke_never_autolaunches_run(tmp_path):
    ns,cells=notebook_ui(tmp_path);arm_ui(ns,'SMOKE')
    ns['invoke']=Mock(side_effect=[{},dict(report=str(tmp_path/'smoke'),summary=dict(scope='smoke'))])
    for name in ('plan','smoke','run','resume','report','finalize'):exec(cells[name],ns)
    assert [c.args[0] for c in ns['invoke'].call_args_list]==['plan','smoke']
    assert ns['LAST_SMOKE_REPORT']==str(tmp_path/'smoke')


def test_run_requires_matching_verified_smoke_and_does_not_auto_retry(tmp_path):
    ns,cells=notebook_ui(tmp_path);arm_ui(ns,'RUN');ns['runner']=runner
    ns['invoke']=Mock(return_value=dict(campaign=str(tmp_path/'native-wrong')))
    with pytest.raises(AssertionError):exec(cells['run'],ns)
    assert [c.args[0] for c in ns['invoke'].call_args_list]==['plan']
    exec(cells['run'],ns)
    assert ns['invoke'].call_count==1
    smoke=tmp_path/'smoke';smoke.mkdir();ns['SMOKE_REPORT']=str(smoke)
    definition=dict(scope='smoke',source='one')
    (smoke/'recipe.json').write_bytes(runner.encoded(dict(definition=definition)))
    ns['export_helper']=Mock();ns['export_helper'].verify_snapshot.return_value=dict(scope='smoke')
    arm_ui(ns,'RUN')
    with pytest.raises(AssertionError):exec(cells['run'],ns)
    assert not any(c.args[0]=='run' for c in ns['invoke'].call_args_list)
    definition['scope']='full';campaign=tmp_path/('native-'+runner.digest(runner.encoded(definition))[:20])
    ns['invoke']=Mock(side_effect=[dict(campaign=str(campaign)),dict(campaign=str(campaign),report='output')])
    arm_ui(ns,'RUN');exec(cells['run'],ns)
    assert [c.args[0] for c in ns['invoke'].call_args_list]==['plan','run']
    ns['export_helper'].verify_snapshot.assert_called()


@pytest.mark.parametrize('name',['RESUME','REPORT','FINALIZE'])
def test_explicit_campaign_required_not_last_campaign(tmp_path,name):
    ns,cells=notebook_ui(tmp_path);arm_ui(ns,name);ns['LAST_CAMPAIGN']=str(tmp_path);ns['invoke']=Mock()
    with pytest.raises(AssertionError):exec(cells[name.lower()],ns)
    ns['invoke'].assert_not_called()


def chosen_ui_campaign(ns,tmp_path):
    campaign=tmp_path/'campaign';campaign.mkdir();(campaign/'definition.json').write_text('{}')
    ns['CAMPAIGN']=str(campaign)
    return campaign


def test_resume_is_separate_from_run_and_finalize(tmp_path):
    ns,cells=notebook_ui(tmp_path);campaign=chosen_ui_campaign(ns,tmp_path);arm_ui(ns,'RESUME')
    ns['invoke']=Mock(return_value=dict(campaign=str(campaign)))
    for name in ('run','resume','report','finalize'):exec(cells[name],ns)
    assert [c.args[0] for c in ns['invoke'].call_args_list]==['plan','resume']


@pytest.mark.parametrize('complete,ready,partial',[(False,False,True),(True,False,False),(True,False,True),(True,True,False)])
def test_finalize_reaudits_one_explicit_campaign_and_preserves_partial_label(tmp_path,complete,ready,partial):
    ns,cells=notebook_ui(tmp_path);campaign=chosen_ui_campaign(ns,tmp_path);arm_ui(ns,'FINALIZE')
    ns['ALLOW_PARTIAL_EXPORT']=partial
    summary=dict(processing_status='COMPLETE' if complete else 'PARTIAL',dataset_ready=ready,
        release_label='FINAL' if ready else 'PARTIAL_WORKING_OUTPUT')
    ns['invoke']=Mock(return_value=dict(campaign=str(campaign),summary=summary))
    if complete and (ready or partial):
        exec(cells['finalize'],ns)
        assert [c.args[0] for c in ns['invoke'].call_args_list]==['report','finalize']
        assert ns['final']['summary']['dataset_ready'] is ready
    else:
        with pytest.raises(AssertionError):exec(cells['finalize'],ns)
        assert [c.args[0] for c in ns['invoke'].call_args_list]==['report']


def test_combined_ui_preserves_native_smoke_run_resume_report_finalize(config,tmp_path,monkeypatch):
    ns,cells=notebook_ui(tmp_path/'ui');ns.update(runner=runner,export_helper=flow)
    def native_transport(name):
        cfg=dict(config)
        if ns['CAMPAIGN']:cfg['campaign']=ns['CAMPAIGN']
        return flow.operate(cfg,name)
    ns['invoke']=native_transport
    arm_ui(ns,'SMOKE');exec(cells['smoke'],ns)
    arm_ui(ns,'RUN');exec(cells['run'],ns)
    ns['CAMPAIGN']=ns['LAST_CAMPAIGN']  # Operator's explicit choice.
    root=Path(ns['CAMPAIGN']);old={p:p.read_bytes() for p in root.glob('completed/*.json')}
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('verified cohorts must not parse again')))
    arm_ui(ns,'RESUME');exec(cells['resume'],ns)
    arm_ui(ns,'REPORT');exec(cells['report'],ns)
    assert ns['report']['summary']['versions']==8
    arm_ui(ns,'FINALIZE')
    with pytest.raises(AssertionError):exec(cells['finalize'],ns)
    ns['ALLOW_PARTIAL_EXPORT']=True
    config['allow_partial_export']=True  # Same explicit config sent through test transport.
    arm_ui(ns,'FINALIZE');exec(cells['finalize'],ns)
    summary=ns['final']['summary'];assert summary['release_label']=='PARTIAL_WORKING_OUTPUT' and not summary['dataset_ready']
    for name,schema in audit.arrow_schemas().items():
        path=Path(ns['final']['report'])/f'{name}.parquet'
        assert pq.read_schema(path)==schema and pq.ParquetFile(path).metadata.num_rows==summary['tables'][name]
    assert all(p.read_bytes()==data for p,data in old.items())
@pytest.mark.parametrize('slot,owner,start,end',[(1,'24120010',1,50),(2,'24120035',51,100),(3,'24120232',101,150),(4,'24120260',151,200)])
def test_verified_member_mapping(slot,owner,start,end,tmp_path):
    cfg=dict(member_slot=slot,student_id=owner,start_cohort=start,end_cohort=end,
        output_root=str(tmp_path),shared_output_root=str(tmp_path))
    assert flow.member_assignment(cfg)['member_slot']==slot
    for change in (dict(student_id='unknown'),dict(end_cohort=end-1),dict(member_slot=True),dict(start_cohort=start+1)):
        with pytest.raises(ValueError):flow.member_assignment(dict(cfg,**change))


def bbl_fixture(root,n):
    import io,tarfile
    name=f'cohort_{n:04d}_bbl_artifacts';path=root/(name+'.tar.gz');data=b'verified artifact bytes'
    with tarfile.open(path,'w:gz') as tar:
        info=tarfile.TarInfo('publication/v1/main.bbl');info.size=len(data);tar.addfile(info,io.BytesIO(data))
    h=audit.sha(path)
    (root/(name+'.manifest.json')).write_bytes(runner.encoded(dict(cohort_number=n,archive_filename=path.name,
        archive_sha256=h,files={'publication/v1/main.bbl':runner.digest(data)},file_count=1)))
    (root/(path.name+'.sha256')).write_text(h+'  '+path.name+'\n',encoding='utf8')
    return path


def test_bbl_triplet_verified_pending_native_consumption(config,monkeypatch):
    root=Path(config['input_roots'][0]);bbl_fixture(root,1)
    lock=root/'.cohort_0001_corpus.tar.gz.lock';lock.write_bytes(b'upstream lock metadata')
    old={p:p.read_bytes() for p in root.iterdir()}
    result=flow.operate(config,'plan');diagnostic=result['external_bbl_diagnostics'][0]
    assert diagnostic['status']=='VERIFIED_PENDING_NATIVE' and diagnostic['consumed'] is False
    assert all(p.read_bytes()==data for p,data in old.items())
    assert not Path(config['output_root']).exists()


@pytest.mark.parametrize('part',['missing','checksum','cohort','file_hash','unsafe_path'])
def test_bbl_triplet_negative_guards(config,part):
    import io,tarfile
    root=Path(config['input_roots'][0]);path=bbl_fixture(root,1);m=path.with_name('cohort_0001_bbl_artifacts.manifest.json')
    if part=='missing':m.unlink()
    elif part=='checksum':path.write_bytes(path.read_bytes()+b'tamper')
    elif part in ('cohort','file_hash'):
        value=audit.read(m)
        if part=='cohort':value['cohort_number']=2
        else:value['files']['publication/v1/main.bbl']='0'*64
        m.write_bytes(runner.encoded(value))
    else:
        with tarfile.open(path,'w:gz') as tar:
            info=tarfile.TarInfo('../outside.bbl');info.size=1;tar.addfile(info,io.BytesIO(b'x'))
        value=audit.read(m);value.update(archive_sha256=audit.sha(path),files={'../outside.bbl':runner.digest(b'x')})
        m.write_bytes(runner.encoded(value));path.with_name(path.name+'.sha256').write_text(audit.sha(path)+'  '+path.name+'\n')
    with pytest.raises((ValueError,runner.ParseError)):flow.operate(config,'plan')


def test_group_ui_requires_explicit_four_and_single_action(tmp_path):
    ns,cells=notebook_ui(tmp_path);arm_ui(ns,'GROUP_FINALIZE');ns['invoke']=Mock()
    with pytest.raises(AssertionError):exec(cells['group_finalize'],ns)
    ns['invoke'].assert_not_called()
    ns['MEMBER_SNAPSHOTS']=['a','b','c','d'];arm_ui(ns,'GROUP_FINALIZE')
    ns['invoke'].return_value=dict(report='GROUP_FINAL',summary=dict(dataset_ready=False))
    for name in ('plan','smoke','run','resume','report','finalize','group_finalize'):exec(cells[name],ns)
    assert ns['invoke'].call_args_list==[call('group_finalize')]


def test_shared_permission_failure_does_not_create_marker(config,monkeypatch):
    root=Path(config['output_root']);original=Path.mkdir
    def denied(path,*a,**kw):
        if path==root or path.is_relative_to(root):raise PermissionError('fixture denies output permission')
        return original(path,*a,**kw)
    monkeypatch.setattr(Path,'mkdir',denied)
    with pytest.raises(PermissionError):flow.operate(config,'run')
    assert not root.exists()


@pytest.fixture(scope='module')
def four_native_members(tmp_path_factory):
    """200 TINY synthetic archives, not the real 200-cohort benchmark. Real native APIs."""
    import tarfile
    root=tmp_path_factory.mktemp('four-members-native');shared=root/'shared'
    profile=None  # Each member has its own profile sibling to checkpoints.
    configs=[];results=[];previous=runner.VersionExecutor
    runner.VersionExecutor=lambda seconds:lambda ver,fn,args:fn(*args)
    try:
        for slot in range(1,5):
            start=1+50*(slot-1);end=start+49;owner,_=flow.archive.expected_ids(start)
            profile=shared/owner/'profiles'/'dev';flow.freeze(profile,local_development=True)
            archives=root/f'input-{slot}';archives.mkdir()
            for n in range(start,end+1):
                _,ids=flow.archive.expected_ids(n);aid=ids[0];paper=root/'sources'/aid.replace('.','-');source=paper/'v1';source.mkdir(parents=True)
                (source/'main.tex').write_text(r'\documentclass{article}\begin{document}\section{Test}Synthetic control $x=y$ \cite{k}.\bibliography{refs}\end{document}',encoding='utf8')
                (source/'refs.bib').write_text('@article{k,title={Synthetic reference},author={Doe, Jane},year={2024}}',encoding='utf8')
                source_files=['main.tex','refs.bib'];policy=None
                if n==start:
                    from src.bbl_handling import apply_bbl_source_policy
                    from tests.test_m2_final_external_bbl import pack_bbl
                    (source/'refs.bib').unlink()  # Only this generated test fixture.
                    (source/'main.bbl').write_text(r'\refsection{0}\datalist[entry]{none}\entry{k}{article}{}\field{title}{Synthetic reference}\field{year}{2024}\endentry\enddatalist\endrefsection',encoding='utf8')
                    artifact_root=root/f'artifacts-{slot}'
                    source_files,policy=apply_bbl_source_policy(source,['main.tex','main.bbl'],artifact_root=artifact_root,
                        mssv=owner,arxiv_id=aid,version='v1')
                    pack_bbl(artifact_root,archives,n)
                record=dict(status='success',files=source_files,file_checksums={x:audit.sha(source/x) for x in source_files})
                if policy:record['bbl_policy']=policy
                metadata=dict(contract_version=2,arxiv_id=aid,mssv=owner,versions=dict(v1=record))
                for filename in ('manifest.json','metadata.json'):(paper/filename).write_bytes(runner.encoded(metadata))
                path=archives/f'cohort_{n:04d}_corpus.tar.gz'
                with tarfile.open(path,'w:gz') as tar:tar.add(paper,arcname=paper.name)
                h=audit.sha(path)
                path.with_name(path.name.removesuffix('.tar.gz')+'.manifest.json').write_bytes(runner.encoded(dict(
                    archive_sha256=h,cohort_number=n,archive_filename=path.name,expected_ids=ids,expected_count=100,
                    included_ids=[aid],included_count=1,omitted_count=99,provenance_note='SYNTHETIC OFFLINE FIXTURE, not upstream M1')))
                path.with_name(path.name+'.sha256').write_text(h+'  '+path.name+'\n',encoding='utf8')
            cfg=dict(profile_dir=str(profile),student_id=owner,member_slot=slot,start_cohort=start,end_cohort=end,
                input_roots=[str(archives)],output_root=str(shared),shared_output_root=str(shared),scratch_root=str(root/'scratch'),
                allow_local_development=True,allow_partial_export=True)
            result=flow.operate(cfg,'run');cfg['campaign']=result['campaign']
            final=flow.operate(cfg,'finalize');configs.append(cfg);results.append(final)
    finally:runner.VersionExecutor=previous
    cfg=dict(configs[0],member_snapshots=[x['member_snapshot'] for x in results])
    return root,cfg,configs,results


def test_four_native_members_finalize_group_stream_resume_and_immutability(four_native_members,monkeypatch):
    root,cfg,configs,results=four_native_members
    markers={p:p.read_bytes() for p in Path(cfg['shared_output_root']).rglob('completed/*.json')};assert len(markers)==200
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('no group/resume parsing')))
    monkeypatch.setattr(pq,'read_table',Mock(side_effect=AssertionError('stream batches only')))
    before={p:audit.sha(p) for owner in configs for p in (Path(cfg['shared_output_root'])/owner['student_id']).rglob('*') if p.is_file()}
    group=flow.operate(cfg,'group_finalize');summary=group['summary']
    assert summary['versions']==summary['publications']==summary['raw_body_success_versions']==200
    for member in summary['members']:
        assert member['summary']['external_bbl_usage'][0]['status']=='CONSUMED'
        manifest=audit.read(Path(member['snapshot'])/'member_manifest.json')
        assert manifest['external_bbl_usage']==member['summary']['external_bbl_usage']
    assert summary['raw_body_success_fraction_all']==1 and summary['gate_accepted_body_versions']==200
    assert summary['omitted_publications']==19800 and not summary['dataset_ready']
    assert summary['release_label']=='PARTIAL_WORKING_OUTPUT' and summary['completed_cohorts']==list(range(1,201))
    assert all(audit.sha(p)==h for p,h in before.items())
    assert all(p.read_bytes()==data for p,data in markers.items())
    for name,schema in audit.arrow_schemas().items():
        assert pq.read_schema(Path(group['report'])/f'{name}.parquet')==schema
        assert pq.ParquetFile(Path(group['report'])/f'{name}.parquet').metadata.num_rows==sum(x['summary']['tables'][name] for x in results)
    assert flow.operate(cfg,'group_finalize')==group
    assert flow.operate(configs[0],'resume')['summary']['versions']==50
    assert flow.operate(configs[0],'finalize')['member_snapshot']==results[0]['member_snapshot']
    assert all(p.read_bytes()==data for p,data in markers.items())


@pytest.mark.parametrize('part',['missing_member','repeated_member','wrong_parser','checksum','schema','missing_receipt','overlap'])
def test_group_rejects_bad_member_evidence(four_native_members,monkeypatch,part):
    root,original,configs,results=four_native_members;cfg=copy.deepcopy(original);restore={}
    def write(path,data):restore[path]=path.read_bytes();path.write_bytes(data)
    def reseal(directory):
        checks=audit.read(directory/'checksums.json')
        for name in checks:checks[name]=audit.sha(directory/name)
        write(directory/'checksums.json',runner.encoded(checks))
        write(directory/'REPORT_COMPLETE.json',runner.encoded(dict(checksums_sha256=audit.sha(directory/'checksums.json'))))
    member=Path(cfg['member_snapshots'][0])
    try:
        if part=='missing_member':cfg['member_snapshots'].pop()
        elif part=='repeated_member':cfg['member_snapshots'][1]=cfg['member_snapshots'][0]
        elif part=='missing_receipt':
            marker=Path(configs[0]['campaign'])/'completed/0001.json';restore[marker]=marker.read_bytes();marker.unlink()
        elif part in ('wrong_parser','overlap'):
            path=member/'member_manifest.json';value=audit.read(path)
            if part=='wrong_parser':value['parser_sha']='0'*40
            else:value['assignment']['start_cohort']=2
            write(path,runner.encoded(value));reseal(member)
        elif part=='schema':
            path=member/'elements.parquet';restore[path]=path.read_bytes();pq.write_table(pa.table({'bad':[1]}),path);reseal(member)
        else:
            path=member/'bibtex.parquet';write(path,path.read_bytes()+b'corrupt')
        with pytest.raises((ValueError,FileNotFoundError,pa.ArrowInvalid)):flow.operate(cfg,'group_finalize')
    finally:
        for path,data in restore.items():path.write_bytes(data)


def test_group_rejects_duplicate_publication_after_individual_native_audit(four_native_members,monkeypatch):
    _,cfg,_,_=four_native_members;original=flow.audit_member
    def duplicate(path,config,**kw):
        result=original(path,config,**kw);result['publications'].add('fixture-duplicate');return result
    monkeypatch.setattr(flow,'audit_member',duplicate)
    with pytest.raises(ValueError,match='Duplicate publication'):flow.operate(cfg,'group_finalize')


def test_group_partial_requires_explicit_permission(four_native_members):
    _,cfg,_,_=four_native_members
    with pytest.raises(ValueError,match='explicit partial'):flow.operate(dict(cfg,allow_partial_export=False),'group_finalize')


def test_shared_profile_under_member_profiles_is_not_checkpoint_overlap(config,tmp_path):
    shared=tmp_path/"shared";profile=shared/"24120010"/"profiles"/"dev"
    shutil.copytree(config["profile_dir"],profile)
    cfg=dict(config,student_id="24120010",member_slot=1,start_cohort=1,end_cohort=50,
        shared_output_root=str(shared),output_root=str(shared),profile_dir=str(profile))
    definition=dict(workflow=flow.WORKFLOW,profile_sha256=audit.sha(profile/"workflow.json"),
        parser_sha=flow.parser_sha(),parser_fingerprint=flow.parser_fp(),student_id="24120010",
        start_cohort=1,end_cohort=50,scope="full",parse_timeout_seconds=300,
        archives=[dict(number=n) for n in range(1,51)],member_assignment=flow.member_assignment(cfg))
    root=shared/"24120010"/"checkpoints"/("native-"+runner.digest(runner.encoded(definition))[:20]);root.mkdir(parents=True)
    (root/"definition.json").write_bytes(runner.encoded(definition));cfg["campaign"]=str(root)
    assert flow.context(cfg,inputs=False)["root"]==root


@pytest.fixture
def sequential_config(config,tmp_path):
    profile=tmp_path/'sequential-profile'
    flow.freeze(profile,local_development=True,sequential=True)
    return dict(config,profile_dir=str(profile),workflow=flow.SEQUENTIAL_WORKFLOW)


def test_sequential_plan_run_without_smoke_and_restart_resume(sequential_config,monkeypatch,capsys):
    cfg=sequential_config
    plan=flow.operate(cfg,'plan')
    assert not plan['campaign_exists'] and plan['pending']==[1,2]
    result=flow.operate(cfg,'run')
    lines=capsys.readouterr().err
    assert 'Cohort 0001: OK' in lines and 'Cohort 0002: OK' in lines
    root=Path(result['campaign']);before={p:p.read_bytes() for p in root.glob('completed/*.json')}
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('no reparse')))
    restarted=flow.operate(dict(cfg),'plan')
    assert restarted['campaign_exists'] and restarted['completed']==[1,2]
    assert flow.operate(cfg,'resume')==result
    assert 'SKIPPED (verified)' in capsys.readouterr().err
    assert all(p.read_bytes()==v for p,v in before.items())
    final=flow.operate(dict(cfg,campaign=str(root)),'finalize')
    for n,schema in audit.arrow_schemas().items():assert pq.read_schema(Path(final['report'])/(n+'.parquet'))==schema


def test_sequential_workflow_cannot_mix_legacy_profile(config,sequential_config):
    with pytest.raises(ValueError,match='Workflow'):flow.operate(dict(config,workflow=flow.SEQUENTIAL_WORKFLOW),'plan')
    wrong=dict(sequential_config);wrong.pop('workflow')
    with pytest.raises(ValueError,match='Workflow'):flow.operate(wrong,'plan')
    with pytest.raises(ValueError,match='Smoke'):flow.operate(sequential_config,'smoke')


def test_sequential_ambiguous_matching_campaign_stops(sequential_config):
    cfg=sequential_config;ctx=flow.context(cfg);ctx['root'].mkdir(parents=True)
    (ctx['root']/'definition.json').write_bytes(runner.encoded(ctx['definition']))
    duplicate=ctx['root'].with_name('native-duplicate');duplicate.mkdir()
    (duplicate/'definition.json').write_bytes(runner.encoded(ctx['definition']))
    with pytest.raises(ValueError,match='Ambiguous.*native-'):flow.operate(cfg,'plan')
    # Explicit selection still verifies the canonical identity.
    assert flow.operate(dict(cfg,campaign=str(ctx['root'])),'plan')['campaign']==str(ctx['root'])


def test_sequential_lock_and_corrupt_receipt_stop(sequential_config):
    cfg=sequential_config;ctx=flow.context(cfg);ctx['root'].mkdir(parents=True)
    (ctx['root']/'definition.json').write_bytes(runner.encoded(ctx['definition']))
    lock=ctx['root']/'.b2-writer.lock';lock.write_bytes(b'fixture-active')
    with pytest.raises(ValueError,match='writer lock'):flow.operate(cfg,'plan')
    assert lock.read_bytes()==b'fixture-active'
    lock.unlink()  # Only test-owned lock, never production data.
    flow.operate(cfg,'run');p=ctx['root']/'completed/0001.json';p.write_bytes(b'corrupt')
    with pytest.raises(ValueError):flow.operate(cfg,'plan')


def test_sequential_durable_diagnostic_on_interruption(sequential_config,monkeypatch,capsys):
    original=flow.cohort_run
    def stop(ctx,n):
        if n==2:raise RuntimeError('fixture storage interruption')
        return original(ctx,n)
    monkeypatch.setattr(flow,'cohort_run',stop)
    with pytest.raises(RuntimeError,match='storage interruption'):flow.operate(sequential_config,'run')
    ctx=flow.context(sequential_config);events=list(ctx['root'].glob('events/*/error.json'))
    assert len(events)==1
    event=audit.read(events[0]);assert event['cohort']==2 and event['exception_type']=='RuntimeError'
    assert 'fixture storage interruption' in events[0].with_name('traceback.txt').read_text()
    assert not (ctx['root']/'completed/0002.json').exists()
    assert 'Cohort 0002: ERROR' in capsys.readouterr().err
    partial=next(ctx['root'].glob('reports/*/benchmark_summary.json'))
    assert audit.read(partial)['processing_status']=='PARTIAL'
    monkeypatch.setattr(flow,'cohort_run',original)
    assert flow.operate(sequential_config,'resume')['summary']['versions']==8


def test_sequential_progress_follows_durable_receipt(sequential_config,monkeypatch):
    original=flow.progress;seen=[]
    def check(ctx,n,status):
        assert (ctx['root']/f'completed/{n:04d}.json').is_file()
        assert (ctx['root']/f'cohort_reports/{n:04d}.json').is_file()
        flow.inspect_cohort(ctx,n)
        seen.append((n,status));original(ctx,n,status)
    monkeypatch.setattr(flow,'progress',check)
    flow.operate(sequential_config,'run')
    assert seen==[(1,'OK'),(2,'OK')]


def sequential_ui(tmp_path):
    import re
    nb=nbformat.read(Path(flow.__file__).resolve().parents[1]/'notebooks/m2/M2_Colab.ipynb',as_version=4)
    cells={c.id:c.source for c in nb.cells if c.cell_type=='code'}
    ns={};exec(cells['configuration'],ns)
    ns.update(Path=Path,json=json,export_helper=flow,SESSION_CAMPAIGN='',TOOLS_SHA='1'*40,
              SHARED_OUTPUT_ROOT=str(tmp_path/'shared'),PROFILE=tmp_path/'profile')
    ns['SESSION_CONFIGURATION']=tuple(ns[k] for k in ('STUDENT_ID','MEMBER_SLOT','START_COHORT','END_COHORT',
        'INPUT_ROOT','SHARED_OUTPUT_ROOT','PARSER_SHA','PARSER_FINGERPRINT','TOOLS_SHA','TOLERANT'))
    import ast
    defs=[n for n in ast.parse(cells['mount-profile']).body if isinstance(n,ast.FunctionDef)]
    exec(compile(ast.Module(body=defs,type_ignores=[]),'<notebook-functions>','exec'),ns)
    return ns,cells


def test_sequential_notebook_default_run_all_is_safe(tmp_path):
    ns,cells=sequential_ui(tmp_path)
    assert not {'ACTION','SMOKE_REPORT','ARMED_ACTION','REQUEST_TOKEN'} & ns.keys()
    assert set(cells)=={'configuration','setup','mount-profile','plan','run-resume','report','finalize','group_finalize'}
    ns['invoke']=Mock(return_value=dict(campaign=str(tmp_path/'not-created'),cohorts=list(range(101,151)),completed=[],pending=list(range(101,151))))
    for name in ('plan','run-resume','report','finalize','group_finalize'):exec(cells[name],ns)
    assert ns['invoke'].call_args_list==[call('plan')]


def test_sequential_ui_plan_run_resume_report_finalize_native(sequential_config,tmp_path,monkeypatch):
    cfg=sequential_config;ns,cells=sequential_ui(tmp_path)
    def transport(name):
        value=dict(cfg)
        if ns['SESSION_CAMPAIGN']:
            value['planned_campaign']=ns['SESSION_CAMPAIGN']
            if (Path(ns['SESSION_CAMPAIGN'])/'definition.json').is_file():value['campaign']=ns['SESSION_CAMPAIGN']
        value['allow_partial_export']=ns['ALLOW_PARTIAL_EXPORT']
        return flow.operate(value,name)
    ns.update(invoke=transport,RUN_50_COHORTS=True,START_COHORT=cfg['start_cohort'],END_COHORT=cfg['end_cohort'])
    exec(cells['plan'],ns);exec(cells['run-resume'],ns)
    root=Path(ns['SESSION_CAMPAIGN']);before={p:p.read_bytes() for p in root.glob('completed/*.json')}
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('no reparse')))
    # Simulate a new kernel: configuration/functions reconstructed, no in-memory campaign selection.
    restarted,cells=sequential_ui(tmp_path);restarted.update(invoke=transport,RUN_50_COHORTS=True,START_COHORT=cfg['start_cohort'],END_COHORT=cfg['end_cohort'])
    ns=restarted
    exec(cells['plan'],ns);exec(cells['run-resume'],ns);exec(cells['report'],ns)
    with pytest.raises(AssertionError,match='PARTIAL_EXPORT'):exec(cells['finalize'],ns)
    ns['ALLOW_PARTIAL_EXPORT']=True;exec(cells['finalize'],ns)
    assert ns['final']['summary']['processing_status']=='COMPLETE' and not ns['final']['summary']['dataset_ready']
    assert ns['final']['summary']['workflow']==flow.SEQUENTIAL_WORKFLOW
    assert all(p.read_bytes()==v for p,v in before.items())


def test_sequential_ui_finalize_missing_receipts_and_group_authorization(tmp_path):
    ns,cells=sequential_ui(tmp_path);ns.update(RUN_50_COHORTS=True,SESSION_CAMPAIGN='selected',ALLOW_PARTIAL_EXPORT=True)
    ns['invoke']=Mock(return_value=dict(summary=dict(processing_status='PARTIAL',dataset_ready=False)))
    with pytest.raises(AssertionError,match='Chưa đủ 50 cohort'):exec(cells['finalize'],ns)
    assert ns['invoke'].call_args_list==[call('report')]
    ns['invoke'].reset_mock();exec(cells['group_finalize'],ns);ns['invoke'].assert_not_called()
    ns['GROUP_FINALIZE']=True
    with pytest.raises(AssertionError):exec(cells['group_finalize'],ns)
    ns['MEMBER_SNAPSHOTS']=['one','two','three','four']
    ns['invoke'].return_value=dict(report='GROUP_FINAL',summary=dict(dataset_ready=False))
    exec(cells['group_finalize'],ns);assert ns['invoke'].call_args_list==[call('group_finalize')]


def test_sequential_ui_rejects_stale_session_configuration(tmp_path):
    ns,_=sequential_ui(tmp_path)
    cfg=ns['request_config']();assert cfg['workflow']==flow.SEQUENTIAL_WORKFLOW
    assert 'campaign' not in cfg
    ns['SESSION_CAMPAIGN']='verified-path';assert ns['request_config']()['planned_campaign']=='verified-path'
    assert 'campaign' not in ns['request_config']()
    ns['STUDENT_ID']='24120260'
    with pytest.raises(AssertionError,match='Cấu hình đã đổi'):ns['request_config']()


@pytest.mark.parametrize('part',['missing','changed-input','old-workflow','renamed'])
def test_sequential_explicit_stale_campaign_rejected(sequential_config,part):
    cfg=sequential_config;ctx=flow.context(cfg);root=ctx['root']
    if part!='missing':
        root.mkdir(parents=True);definition=copy.deepcopy(ctx['definition'])
        if part=='changed-input':definition['archives'][0]['sha256']='0'*64
        elif part=='old-workflow':definition['workflow']=flow.WORKFLOW
        (root/'definition.json').write_bytes(runner.encoded(definition))
        if part=='renamed':
            other=root.with_name('native-renamed');root.rename(other);root=other
    with pytest.raises(ValueError):flow.operate(dict(cfg,campaign=str(root)),'plan')


def test_sequential_native_cache_after_pre_marker_interruption(sequential_config,monkeypatch):
    cfg=sequential_config;cfg['end_cohort']=1;original=b2.publish
    def interrupted(path,data):
        if path.parent.name=='metrics':raise RuntimeError('interrupted before outer completion marker')
        return original(path,data)
    monkeypatch.setattr(b2,'publish',interrupted)
    with pytest.raises(RuntimeError,match='outer completion'):flow.operate(cfg,'run')
    ctx=flow.context(cfg);root=ctx['root']
    assert list(root.glob('results/*/*/processed.json')) and not list(root.glob('completed/*.json'))
    before={p:p.read_bytes() for p in root.glob('results/*/*/native/*/papers/*/result.json')}
    monkeypatch.setattr(b2,'publish',original)
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('use audited native processed cache')))
    flow.operate(cfg,'resume')
    assert (root/'completed/0001.json').is_file() and all(p.read_bytes()==v for p,v in before.items())


def test_sequential_member_group_native_contract(four_native_members,tmp_path,monkeypatch):
    # Reuse synthetic 200 tiny archives, not the real 200-cohort corpus.
    root,_,legacy_configs,_=four_native_members
    shared=tmp_path/'v3-shared';configs=[];snapshots=[]
    # Existing fixture restores executor after creation. Keep this offline native check in process.
    monkeypatch.setattr(runner,'VersionExecutor',lambda seconds:lambda ver,fn,args:fn(*args))
    for old in legacy_configs:
        owner=old['student_id'];profile=shared/owner/'profiles'/'v3'
        flow.freeze(profile,local_development=True,sequential=True)
        cfg={k:v for k,v in old.items() if k!='campaign'}
        cfg.update(profile_dir=str(profile),workflow=flow.SEQUENTIAL_WORKFLOW,output_root=str(shared),
                   shared_output_root=str(shared),scratch_root=str(tmp_path/'v3-scratch'))
        flow.operate(cfg,'plan');result=flow.operate(cfg,'run');cfg['campaign']=result['campaign']
        member=flow.operate(cfg,'finalize');snapshots.append(member['member_snapshot']);configs.append(cfg)
    cfg=dict(configs[0],member_snapshots=snapshots)
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('no finalize/re-resume parse')))
    group=flow.operate(cfg,'group_finalize')
    assert group['summary']['versions']==200 and not group['summary']['dataset_ready']
    for member in group['summary']['members']:assert member['summary']['workflow']==flow.SEQUENTIAL_WORKFLOW
    assert flow.operate(configs[0],'resume')['summary']['versions']==50
    for name,schema in audit.arrow_schemas().items():assert pq.read_schema(Path(group['report'])/(name+'.parquet'))==schema


def test_sequential_plan_identity_cannot_drift_before_fresh_run(sequential_config):
    cfg=sequential_config;plan=flow.operate(cfg,'plan')
    with pytest.raises(ValueError,match='verified Plan'):
        flow.operate(dict(cfg,planned_campaign=plan['campaign']+'-wrong'),'run')
    assert not Path(plan['campaign']).exists()


def test_sequential_ui_streams_progress_and_keeps_full_logs(tmp_path,capsys):
    import io,types,uuid,sys
    ns,_=sequential_ui(tmp_path)
    logs=tmp_path/'logs';logs.mkdir()
    expected=dict(campaign='exact',summary={'raw_body_success_versions':1})
    def process(command,**kw):
        assert command[2:6]==['-X','utf8','-B',str(tmp_path/'helper.py')]
        kw['stdout'].write(json.dumps(expected));kw['stdout'].flush()
        class Child:
            stderr=io.StringIO('publication detail hidden\nCohort 0101: OK\nCohort 0102: SKIPPED (verified)\n')
            def __enter__(self):return self
            def __exit__(self,*a):pass
            def wait(self):return 0
        return Child()
    ns.update(CFG=tmp_path/'config.json',LOG_DIR=logs,uuid=uuid,sys=sys,HELPER=tmp_path/'helper.py',RUNTIME=tmp_path,
              ENV={},subprocess=types.SimpleNamespace(Popen=process,PIPE=-1))
    assert ns['invoke']('run')==expected
    output=capsys.readouterr().out
    assert 'Cohort 0101: OK' in output and 'SKIPPED (verified)' in output
    assert 'publication detail hidden' not in output and 'raw_body_success_versions' not in output
    assert 'publication detail hidden' in next(logs.glob('*.stderr.log')).read_text()
    assert json.loads(next(logs.glob('*.stdout.json')).read_text())==expected


def test_sequential_notebook_rejects_published_legacy_helper():
    import ast,types
    nb=nbformat.read(Path(flow.__file__).resolve().parents[1]/'notebooks/m2/M2_Colab.ipynb',as_version=4)
    setup=next(c.source for c in nb.cells if c.id=='setup')
    gate=next(n for n in ast.parse(setup).body if isinstance(n,ast.Assert) and 'SEQUENTIAL_WORKFLOW' in ast.unparse(n))
    compiled=compile(ast.Module(body=[gate],type_ignores=[]),'<workflow-version-guard>','exec')
    with pytest.raises(AssertionError):exec(compiled,dict(export_helper=types.SimpleNamespace()))
    exec(compiled,dict(export_helper=flow))
