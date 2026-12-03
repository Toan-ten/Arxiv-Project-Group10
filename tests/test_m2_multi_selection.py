"""Explicit source selection and existence preflight; test-owned local campaigns only."""
import copy
import hashlib
from pathlib import Path
from unittest.mock import Mock
import pytest
from tests.test_m2_multi_export import multi, f, runner, audit, cfg_for, make_archive, fast_native


def source_bytes(root):
    return {p.relative_to(root).as_posix():audit.sha(p) for p in root.rglob('*') if p.is_file()}


@pytest.fixture
def selected_source(tmp_path,monkeypatch):
    cfg=cfg_for(tmp_path,slot=1)
    for n in range(17,23):make_archive(tmp_path,n)
    monkeypatch.setattr(runner,'VersionExecutor',fast_native())
    native=multi.native_config(cfg,17,22);ctx=f.context(native)
    ctx['root'].mkdir(parents=True)
    f.b2.publish(ctx['root']/'definition.json',runner.encoded(ctx['definition']))
    for n in (17,18,22):
        with f.b2.writer(ctx['root']):f.cohort_run(ctx,n)
    marker=audit.read(ctx['root']/'completed/0018.json')
    processed=audit.read(ctx['root']/marker['processed'])
    attempt=Path(processed['attempt_path']);saved=attempt.read_bytes();attempt.unlink()
    # A preserved lock is a source observation, never permission to modify this campaign.
    (ctx['root']/'.b2-writer.lock').write_bytes(b'fixture-old-writer\n')
    cfg.update(run_start_cohort=18,run_end_cohort=22,source_campaigns=[dict(
        campaign=str(ctx['root']),profile_dir=native['profile_dir'],include_cohorts=[17,22],
        exclusion_reasons={'18':'MISSING_REQUIRED_ATTEMPT: '+attempt.name})])
    return cfg,ctx,attempt,saved


def test_explicit_selection_excludes_broken_receipt_without_reading_it(selected_source,monkeypatch):
    cfg,ctx,_,_=selected_source;before=source_bytes(ctx['root'])
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('source selection must not parse')))
    opened=Path.open
    def protected(path,*args,**kwargs):
        if path.is_relative_to(ctx['root']) and ('0018' in path.parts or '0018.json'==path.name):
            raise AssertionError('unselected cohort content read')
        return opened(path,*args,**kwargs)
    monkeypatch.setattr(Path,'open',protected)
    result=multi.plan(cfg)
    assert result['pending']==[18,19,20,21]
    assert result['already_verified']==[22]
    selection=result['sources'][0]['source_selection']
    assert selection['include_cohorts']==[17,22]
    assert selection['exclusion_reasons']==cfg['source_campaigns'][0]['exclusion_reasons']
    monkeypatch.setattr(Path,'open',opened)
    assert source_bytes(ctx['root'])==before


def test_dependency_preflight_checks_all_selected_before_content_audit(selected_source,monkeypatch):
    cfg,ctx,_,_=selected_source
    c=audit.read(ctx['root']/'completed/0022.json');proc=audit.read(ctx['root']/c['processed'])
    missing=Path(proc['attempt_path']);missing.unlink()
    heavy=Mock(side_effect=AssertionError('heavy audit began before preflight finished'))
    monkeypatch.setattr(multi,'checked_cohort',heavy)
    with pytest.raises(ValueError,match=r'Cohort 0022.*dependency.*'+missing.name):multi.plan(cfg)
    heavy.assert_not_called()


@pytest.mark.parametrize('selection',[None,[],[True],[17,17],[16],[23],['17'],[17,19]])
def test_invalid_or_missing_selected_receipt_rejected(selected_source,selection):
    cfg,_,_,_=selected_source;cfg=copy.deepcopy(cfg)
    cfg['source_campaigns'][0].update(include_cohorts=selection,exclusion_reasons={})
    with pytest.raises(ValueError,match='[Ss]elect|include_cohorts'):multi.plan(cfg)


@pytest.mark.parametrize('reasons',[[],{'17':'selected cohort cannot be excluded'},{'18':''},{'90':'outside source scope'}])
def test_exclusion_reasons_are_validated(selected_source,reasons):
    cfg,_,_,_=selected_source;cfg=copy.deepcopy(cfg)
    cfg['source_campaigns'][0]['exclusion_reasons']=reasons
    with pytest.raises(ValueError,match='exclusion'):multi.plan(cfg)


def test_string_source_still_audits_every_receipt(selected_source,monkeypatch):
    cfg,ctx,attempt,saved=selected_source
    # Restore a test-owned artifact; no production receipt is created or changed.
    attempt.write_bytes(saved);cfg['source_campaigns']=[str(ctx['root'])]
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('audit must not parse')))
    result=multi.plan(cfg)
    assert set(result['sources'][0]['cohorts'])=={'17','18','22'}
    assert 'source_selection' not in result['sources'][0]
    assert result['pending']==[19,20,21]


def test_selecting_missing_attempt_still_fails(selected_source):
    cfg,_,_,_=selected_source;cfg=copy.deepcopy(cfg)
    cfg['source_campaigns'][0].update(include_cohorts=[17,18,22],exclusion_reasons={})
    with pytest.raises(ValueError,match='Cohort 0018.*dependency'):multi.plan(cfg)


def test_selected_checksum_damage_is_not_filtered_out(selected_source):
    cfg,ctx,_,_=selected_source
    paper=next((ctx['root']/'results/0017').glob('b2-*/native/run-*/papers/*/result.json'))
    paper.write_bytes(paper.read_bytes()+b'\n');before=source_bytes(ctx['root'])
    with pytest.raises(ValueError,match='checksum'):multi.plan(cfg)
    assert source_bytes(ctx['root'])==before


def test_duplicate_source_or_cohort_rejected_before_content_audit(selected_source,monkeypatch):
    cfg,_,_,_=selected_source;cfg=copy.deepcopy(cfg);cfg['source_campaigns']*=2
    heavy=Mock(side_effect=AssertionError('must reject duplicate first'))
    monkeypatch.setattr(multi,'checked_cohort',heavy)
    with pytest.raises(ValueError,match='Duplicate source campaign'):multi.plan(cfg)
    heavy.assert_not_called()


def test_run_report_consolidate_and_reaudit_share_selection(selected_source,monkeypatch):
    cfg,ctx,_,_=selected_source;before=source_bytes(ctx['root']);parse=runner.run;seen=[]
    def only_pending(corpus,*args,**kwargs):
        n=int(Path(corpus).name.split('_')[1]);seen.append(n)
        assert n in {18,19,20,21}
        return parse(corpus,*args,**kwargs)
    monkeypatch.setattr(runner,'run',only_pending)
    plan=multi.plan(cfg);assert multi.run(dict(cfg,planned_run_identity=plan['plan_identity']))['pending']==[]
    assert seen==[18,19,20,21]
    cfg['run_campaigns']=[s['campaign'] for s in plan['plans']]
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('export must not parse')))
    report=multi.operate(cfg,'report')
    assert report['summary']['included_cohorts']==list(range(17,23))
    assert not list(Path(report['report']).glob('*.parquet'))
    exported=multi.operate(cfg,'consolidate');checked=multi.audit_export(exported['report'],cfg)
    assert checked['summary']['versions']==6
    assert checked['summary']['included_cohorts']==list(range(17,23))
    assert checked['manifest']['recipe']['sources'][0]['source_selection']['include_cohorts']==[17,22]
    assert not checked['summary']['dataset_ready']
    assert source_bytes(ctx['root'])==before
    # Frozen snapshot selection, not a later mutable notebook configuration, governs its audit.
    changed=copy.deepcopy(cfg);changed['source_campaigns'][0]['include_cohorts']=[17]
    assert multi.audit_export(exported['report'],changed)['summary']['versions']==6
    multi.run(cfg)  # valid new native checkpoints are reused; runner.run is forbidden above
    assert source_bytes(ctx['root'])==before


def test_frozen_explicit_selection_missing_marker_rejected(selected_source,monkeypatch):
    cfg,ctx,_,_=selected_source
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('must not parse')))
    exported=multi.build_export(cfg)
    (ctx['root']/'completed/0022.json').unlink()
    with pytest.raises(ValueError,match='[Ss]elect|receipt'):multi.audit_export(exported['report'],cfg)


def test_khoi_38_plus_12_boundaries_and_string_new_sources(tmp_path,monkeypatch):
    cfg=cfg_for(tmp_path,slot=1);cfg.update(run_start_cohort=18,run_end_cohort=50)
    selected=[*range(1,18),*range(22,43)]
    native=Mock(side_effect=lambda cfg,action:dict(campaign=f"new-{cfg['start_cohort']}-{cfg['end_cohort']}",
        completed=[],pending=list(range(cfg['start_cohort'],cfg['end_cohort']+1)),campaign_exists=False))
    monkeypatch.setattr(multi,'verify',lambda cfg:{})
    monkeypatch.setattr(multi,'sources',lambda *a,**kw:({n:{} for n in selected},[]))
    monkeypatch.setattr(multi,'native_config',lambda cfg,start,end:dict(start_cohort=start,end_cohort=end))
    monkeypatch.setattr(f,'operate',native)
    result=multi.plan(cfg)
    assert [(x['start'],x['end']) for x in result['plans']]==[(18,21),(43,50)]
    assert result['pending']==[*range(18,22),*range(43,51)]
    assert len(selected)==38 and len(result['pending'])==12
    assert result['already_verified']==list(range(22,43))
    assert len(set(selected)|set(result['pending']))==50


def test_duplicate_cohort_across_distinct_campaigns_is_rejected(selected_source,monkeypatch):
    cfg,_,_,_=selected_source
    native=multi.native_config(cfg,17,17);ctx=f.context(native);ctx['root'].mkdir(parents=True)
    f.b2.publish(ctx['root']/'definition.json',runner.encoded(ctx['definition']))
    with f.b2.writer(ctx['root']):f.cohort_run(ctx,17)
    cfg=copy.deepcopy(cfg)
    cfg['source_campaigns'].append(dict(campaign=str(ctx['root']),profile_dir=native['profile_dir'],include_cohorts=[17]))
    heavy=Mock(side_effect=AssertionError('duplicate must fail before audit'))
    monkeypatch.setattr(multi,'checked_cohort',heavy)
    with pytest.raises(ValueError,match='Duplicate/conflicting cohort 0017'):multi.plan(cfg)
    heavy.assert_not_called()


def test_previous_published_helper_identity_is_preserved():
    old='568bcef21018eabebf7be113bc6aa674adee28b2'
    raw=f.git(Path(multi.__file__).resolve().parents[1],'show',old+':'+f.SELF)
    assert hashlib.sha256(raw).hexdigest()==multi.APPROVED[old]


def test_khoi_exact_native_38_old_plus_12_new_export(tmp_path,monkeypatch):
    # 50 tiny, test-owned publications, not any production corpus/campaign.
    cfg=cfg_for(tmp_path,slot=1);monkeypatch.setattr(runner,'VersionExecutor',fast_native())
    for n in range(1,51):make_archive(tmp_path,n)
    native=multi.native_config(cfg,1,50);ctx=f.context(native);ctx['root'].mkdir(parents=True)
    f.b2.publish(ctx['root']/'definition.json',runner.encoded(ctx['definition']))
    included=[*range(1,18),*range(22,43)]
    for n in sorted([*included,18]):
        with f.b2.writer(ctx['root']):f.cohort_run(ctx,n)
    marker=audit.read(ctx['root']/'completed/0018.json');proc=audit.read(ctx['root']/marker['processed'])
    missing=Path(proc['attempt_path']);missing.unlink()
    (ctx['root']/'.b2-writer.lock').write_bytes(b'preserved-fixture-lock')
    old=source_bytes(ctx['root'])
    cfg.update(run_start_cohort=18,run_end_cohort=50,source_campaigns=[dict(campaign=str(ctx['root']),
        profile_dir=native['profile_dir'],include_cohorts=included,
        exclusion_reasons={'18':'MISSING_REQUIRED_ATTEMPT: '+missing.name})])
    plan=multi.plan(cfg)
    assert [(p['start'],p['end']) for p in plan['plans']]==[(18,21),(43,50)]
    assert len(plan['sources'][0]['cohorts'])==38 and len(plan['pending'])==12
    parse=runner.run;seen=[]
    def pending_only(corpus,*a,**kw):
        n=int(Path(corpus).name.split('_')[1]);seen.append(n)
        assert n in plan['pending']
        return parse(corpus,*a,**kw)
    monkeypatch.setattr(runner,'run',pending_only)
    multi.run(dict(cfg,planned_run_identity=plan['plan_identity']))
    assert seen==plan['pending']
    cfg['run_campaigns']=[p['campaign'] for p in plan['plans']]
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('exports must never parse')))
    report=multi.operate(cfg,'report');assert report['summary']['included_cohorts']==list(range(1,51))
    exported=multi.build_export(cfg);verified=multi.audit_export(exported['report'],cfg)
    assert verified['summary']['versions']==verified['summary']['publications']==50
    assert verified['summary']['included_cohorts']==list(range(1,51))
    assert verified['summary']['missing_cohorts']==[]
    assert verified['summary']['processing_status']=='COMPLETE'
    assert verified['summary']['release_label']=='PARTIAL_WORKING_OUTPUT'  # fixture omits 99 IDs per cohort
    for name,schema in audit.arrow_schemas().items():
        import pyarrow.parquet as pq
        assert pq.read_schema(Path(exported['report'])/(name+'.parquet'))==schema
    assert source_bytes(ctx['root'])==old and not missing.exists()


def test_notebook_requires_selection_capable_helper():
    import ast
    import nbformat
    from types import SimpleNamespace
    root=Path(multi.__file__).resolve().parents[1]
    nb=nbformat.read(root/'notebooks/m2/M2_MultiRun_Colab.ipynb',as_version=4);nbformat.validate(nb)
    setup=next(c.source for c in nb.cells if c.id=='setup')
    guard=next(n for n in ast.parse(setup).body if isinstance(n,ast.Assert) and 'preflight_cohort' in ast.unparse(n))
    code=compile(ast.Module(body=[guard],type_ignores=[]),'selection-capability-guard','exec')
    with pytest.raises(AssertionError,match='TOOLS_SHA'):exec(code,{'export_helper':SimpleNamespace()})
    exec(code,{'export_helper':multi})
