"""Focused eligibility regression derived from the local cohort 0124 manifest."""
import copy
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tarfile
from unittest.mock import Mock
import pytest
from tests.test_m2_multi_export import multi, cfg_for, make_archive, fast_native, ROOT
from tests.test_m2_final_external_bbl import pack_bbl
from src.bbl_handling import apply_bbl_source_policy

f=multi.flow;runner=multi.runner;audit=multi.audit
OLD_TOOLS='0b49b63aca646f14de745a4a4c4b57252adf31f7'


def no_tex_record(corpus):
    # Actual M1 shape: no TeX, retained_conversion_failed output.bbl, index_path set.
    paper=corpus/'2502-10541';source=paper/'v1';source.mkdir(parents=True)
    (source/'output.bbl').write_bytes(b'\\true retained BBL fixture, no TeX source\n')
    h=audit.sha(source/'output.bbl')
    policy=dict(policy_version='bbl-exception-v1',status='complete',index_path='2502-10541/v1/index.json',index_sha256='0'*64,
        items=[dict(bbl_path='output.bbl',bbl_sha256=h,status='retained_conversion_failed',reason='unsupported_entry_macro:true',source_evidence_path=None,derived_bib_path=None,derived_bib_sha256=None,entry_count=None)])
    rec=dict(status='no_tex_source',source_status='no_tex_source',files=['output.bbl'],file_checksums={'output.bbl':h},bbl_policy=policy)
    identity=dict(contract_version=2,arxiv_id='2502.10541',mssv='24120232')
    (paper/'manifest.json').write_bytes(runner.encoded(dict(identity,versions={'v1':rec})))
    (paper/'metadata.json').write_bytes(runner.encoded(identity))
    return paper,rec


def test_cohort0124_retained_bbl_without_tex_not_external_eligible(tmp_path):
    paper,rec=no_tex_record(tmp_path/'corpus');external=tmp_path/'external';external.mkdir()
    before={p:p.read_bytes() for p in paper.rglob('*') if p.is_file()}
    rows=runner.selection(paper.parent)
    assert runner.inspect_source(paper,1,rec)=='empty_no_tex'
    assert f.artifact_bindings(rows,external)=={}
    assert all(p.read_bytes()==data for p,data in before.items())
    assert rows[0][4]['status']=='no_tex_source' and len(rows)==1


@pytest.mark.parametrize('status',['no_tex_source','download_failed'])
def test_ineligible_records_never_reach_success_only_verifier(tmp_path,monkeypatch,status):
    from src.m2 import artifacts
    check=Mock(side_effect=AssertionError('ineligible BBL verifier call'))
    monkeypatch.setattr(artifacts,'verified_bbl_artifacts',check)
    rows=[('2502.10541','24120232',1,tmp_path,dict(status=status,bbl_policy=dict(index_path='2502-10541/v1/index.json')))]
    assert f.artifact_bindings(rows,tmp_path)=={};check.assert_not_called()


@pytest.mark.parametrize('policy',[False,[],1,'bad'])
def test_malformed_non_null_policy_still_rejected_for_ineligible_record(tmp_path,policy):
    rows=[('2502.10541','24120232',1,tmp_path,dict(status='no_tex_source',bbl_policy=policy))]
    with pytest.raises(ValueError,match='Malformed bbl_policy'):f.artifact_bindings(rows,tmp_path)


@pytest.mark.parametrize('damage',['source-hash','bbl-hash','wrong-version'])
def test_eligible_corruption_still_rejected(m2_external_bbl,tmp_path,damage):
    case=m2_external_bbl();external=tmp_path/'external';shutil.move(case['paper']/'bbl',external)
    if damage=='source-hash':(case['source']/'main.tex').write_text('corrupted source')
    elif damage=='bbl-hash':
        p=external/case['policy']['items'][0]['source_evidence_path'];p.write_bytes(p.read_bytes()+b'corrupt')
    else:
        p=external/case['policy']['index_path'];v=audit.read(p);v['version']='v2';p.write_bytes(runner.encoded(v))
        case['manifest']['versions']['v1']['bbl_policy']['index_sha256']=audit.sha(p)
        (case['paper']/'manifest.json').write_bytes(runner.encoded(case['manifest']))
    with pytest.raises(runner.ParseError):f.artifact_bindings(runner.selection(case['paper'].parent),external)


def test_old_campaign_and_new_mixed_cohort_export_resume(tmp_path,monkeypatch):
    cfg=cfg_for(tmp_path);monkeypatch.setattr(runner,'VersionExecutor',fast_native())
    archives=make_archive(tmp_path,123)
    # Actual immutable old helper/profile, using a tiny completed-cohort fixture.
    old_tools=tmp_path/'old-tools'
    subprocess.run(['git','-c','core.autocrlf=false','clone','--shared','--no-checkout',str(ROOT),str(old_tools)],check=True,capture_output=True)
    subprocess.run(['git','-c','safe.directory='+old_tools.as_posix(),'-C',str(old_tools),'checkout','--detach',OLD_TOOLS],check=True,capture_output=True)
    spec=importlib.util.spec_from_file_location('before_0124_multi',old_tools/'scripts/m2_multi_export.py')
    old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
    profile=Path(cfg['shared_output_root'])/cfg['student_id']/'profiles'/'old-multi'
    old.freeze(profile,tools_commit=OLD_TOOLS)
    old_cfg=dict(cfg,profile_dir=str(profile));native=old.native_config(old_cfg,123,123)
    p=old.flow.operate(native,'run');old_root=Path(p['campaign'])
    before={p:p.read_bytes() for p in old_root.rglob('*') if p.is_file()}
    cfg['source_campaigns']=[dict(campaign=str(old_root),profile_dir=str(profile/'native'))]
    # New cohort 0124: legitimate no-TeX record plus valid external BBL record.
    corpus=tmp_path/'mixed';no_tex_record(corpus)
    owner,ids=f.archive.expected_ids(124);aid=ids[0];paper=corpus/aid.replace('.','-');source=paper/'v1';source.mkdir(parents=True)
    (source/'main.tex').write_text(r'\documentclass{article}\begin{document}Verified $x=y$ \cite{k}.\bibliography{main}\end{document}')
    (source/'main.bbl').write_text(r'\refsection{0}\datalist[entry]{none}\entry{k}{article}{}\field{title}{Verified external evidence}\field{year}{2020}\endentry\enddatalist\endrefsection')
    external=tmp_path/'external124'
    files,policy=apply_bbl_source_policy(source,['main.tex','main.bbl'],artifact_root=external,mssv=owner,arxiv_id=aid,version='v1')
    identity=dict(contract_version=2,arxiv_id=aid,mssv=owner)
    rec=dict(status='success',files=files,file_checksums={n:audit.sha(source/n) for n in files},bbl_policy=policy)
    (paper/'manifest.json').write_bytes(runner.encoded(dict(identity,versions={'v1':rec})));(paper/'metadata.json').write_bytes(runner.encoded(identity))
    arc=archives/'cohort_0124_corpus.tar.gz'
    with tarfile.open(arc,'w:gz') as tar:
        for child in sorted(corpus.iterdir()):tar.add(child,arcname=child.name)
    h=audit.sha(arc)
    arc.with_name('cohort_0124_corpus.manifest.json').write_bytes(runner.encoded(dict(cohort_number=124,archive_filename=arc.name,archive_sha256=h,expected_ids=ids,expected_count=100,included_ids=sorted([aid,'2502.10541']),included_count=2,omitted_count=98)))
    arc.with_name(arc.name+'.sha256').write_text(h+'  '+arc.name+'\n')
    pack_bbl(external,archives,number=124)
    # Eligible binding behavior is identical to the old verifier.
    rows=runner.selection(corpus);eligible=[r for r in rows if r[4]['status']=='success']
    assert f.artifact_bindings(rows,external)==old.flow.artifact_bindings(eligible,external)
    cfg.update(run_start_cohort=124,run_end_cohort=124)
    plan=multi.plan(cfg);assert plan['pending']==[124]
    multi.run(cfg);cfg['run_campaigns']=[p['campaign'] for p in plan['plans']]
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('no reparse/export parser calls')))
    out=multi.build_export(cfg);s=multi.audit_export(out['report'],cfg)['summary']
    assert s['versions']==3 and s['statuses']=={'success':2,'empty_no_tex':1}
    usage=s['external_bbl_usage'][0];assert usage['status']=='CONSUMED'
    by_id={r['arxiv_id']:r for r in usage['versions']}
    assert by_id['2502.10541']['native_status']=='empty_no_tex' and by_id['2502.10541']['artifacts']=={}
    assert by_id[aid]['status']=='CONSUMED'
    assert all(p.read_bytes()==data for p,data in before.items())
    assert multi.run(cfg)['completed']==[124]
    assert all(p.read_bytes()==data for p,data in before.items())
