"""Candidate external BBL contracts; no production corpus or network writes."""
import copy
import io
import json
from pathlib import Path
import shutil
import tarfile
from unittest.mock import Mock
import pytest
import pyarrow.parquet as pq
from scripts import m2_final_export as flow, m2_b2_release as b2, m2_b2_audit as audit
from src.m2 import runner


def pack_bbl(root,archive_dir,number=1):
    path=archive_dir/f'cohort_{number:04d}_bbl_artifacts.tar.gz';files={}
    with tarfile.open(path,'w:gz') as tar:
        for file in sorted(root.rglob('*')):
            if file.is_file():
                name=file.relative_to(root).as_posix();tar.add(file,arcname=name);files[name]=audit.sha(file)
    h=audit.sha(path)
    path.with_name(path.name.removesuffix('.tar.gz')+'.manifest.json').write_bytes(runner.encoded(dict(
        cohort_number=number,archive_filename=path.name,archive_sha256=h,files=files,file_count=len(files))))
    path.with_name(path.name+'.sha256').write_text(h+'  '+path.name+'\n',encoding='utf8')
    return path


def corpus_triplet(paper,archives,number=1):
    owner,ids=flow.archive.expected_ids(number);manifest=audit.read(paper/'manifest.json');aid=manifest['arxiv_id']
    path=archives/f'cohort_{number:04d}_corpus.tar.gz'
    with tarfile.open(path,'w:gz') as tar:tar.add(paper,arcname=paper.name)
    h=audit.sha(path)
    path.with_name(path.name.removesuffix('.tar.gz')+'.manifest.json').write_bytes(runner.encoded(dict(
        archive_sha256=h,cohort_number=number,archive_filename=path.name,expected_ids=ids,expected_count=100,
        included_ids=[aid],included_count=1,omitted_count=99,provenance_note='SYNTHETIC OFFLINE FIXTURE')))
    path.with_name(path.name+'.sha256').write_text(h+'  '+path.name+'\n',encoding='utf8')
    return path


@pytest.fixture
def external_case(m2_external_bbl,tmp_path,monkeypatch):
    monkeypatch.setattr(runner,'VersionExecutor',lambda seconds:lambda ver,fn,args:fn(*args))
    case=m2_external_bbl(aid='2508.07872');archives=tmp_path/'archives';archives.mkdir()
    profile=tmp_path/'profile';flow.freeze(profile,local_development=True)
    cfg=dict(profile_dir=str(profile),student_id='fixture',start_cohort=1,end_cohort=1,input_roots=[str(archives)],
        output_root=str(tmp_path/'output'),scratch_root=str(tmp_path/'scratch'),allow_local_development=True,allow_partial_export=True)
    return case,archives,cfg


def prepare(external_case):
    case,archives,cfg=external_case
    external=archives.parent/'external';shutil.move(case['paper']/'bbl',external)
    corpus_triplet(case['paper'],archives);pack_bbl(external,archives)
    return case,external,cfg


def test_actual_native_consumption_fresh_resume_and_three_tables(external_case,monkeypatch):
    case,external,cfg=prepare(external_case);observed=[]
    parse=runner.parse_versions
    def traced(aid,sources,**kw):
        assert kw['artifact_root'].is_dir();observed.append((aid,kw['artifact_root']))
        return parse(aid,sources,**kw)
    monkeypatch.setattr(runner,'parse_versions',traced)
    result=flow.operate(cfg,'run');cfg=dict(cfg,campaign=result['campaign']);usage=result['summary']['external_bbl_usage'][0]
    assert observed and usage['status']=='CONSUMED' and usage['consumed_files']
    checkpoint=next(Path(cfg['campaign']).glob('results/*/*/native/*/papers/*/result.json'))
    evidence=audit.read(checkpoint)['payload']['versions'][0]['bibliography_evidence'][0]
    assert evidence['source_file'] in usage['consumed_files']
    assert evidence['source_provenance']['sha256']==usage['identity']['files'][evidence['source_file']]
    assert result['summary']['statuses']=={'success':1}
    final=flow.operate(cfg,'finalize');out=Path(final['report'])
    rows=pq.read_table(out/'bibtex.parquet').to_pylist()
    assert [(r['citation_key'],r['title'],r['year']) for r in rows]==[('k','Verified evidence',2020)]
    for name,schema in audit.arrow_schemas().items():assert pq.read_schema(out/f'{name}.parquet')==schema
    markers={p:p.read_bytes() for p in Path(cfg['campaign']).glob('completed/*.json')}
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('no reparse')))
    assert flow.operate(cfg,'resume')==result
    assert flow.operate(cfg,'finalize')==final
    assert all(p.read_bytes()==data for p,data in markers.items())


@pytest.mark.parametrize('field,value',[('arxiv_id','2508.99999'),('version','v2'),('mssv','24120232')])
def test_cross_publication_version_and_owner_index_rejected(external_case,field,value):
    case,archives,cfg=external_case;index=case['paper']/'bbl'/case['policy']['index_path'];data=audit.read(index)
    data[field]=value;index.write_bytes(runner.encoded(data));case['policy']['index_sha256']=audit.sha(index)
    (case['paper']/'manifest.json').write_bytes(runner.encoded(case['manifest']))
    prepare(external_case)
    with pytest.raises(runner.ParseError):flow.operate(cfg,'run')
    assert not list(Path(cfg['output_root']).rglob('completed/*.json'))


def test_corrupt_bbl_file_rejected_even_with_valid_archive_checksums(external_case):
    case,archives,cfg=external_case;case['artifact'].write_bytes(case['artifact'].read_bytes().replace(b'2020',b'2099'))
    prepare(external_case)
    with pytest.raises(runner.ParseError,match='checksum'):flow.operate(cfg,'run')
    assert not list(Path(cfg['output_root']).rglob('completed/*.json'))


def test_missing_recorded_external_evidence_stays_visible(external_case):
    case,external,cfg=prepare(external_case)
    for p in Path(cfg['input_roots'][0]).glob('*bbl_artifacts*'):p.unlink()  # Test-owned files only.
    result=flow.operate(cfg,'run')
    assert result['summary']['statuses']=={'parse_error':1}
    assert result['summary']['tables']['bibtex']==0
    errors=list(Path(result['report']).glob('m2_errors.csv'))[0].read_text(encoding='utf8')
    assert 'BBL' in errors and not result['summary']['dataset_ready']


def test_bbl_hash_change_cannot_reuse_existing_campaign(external_case):
    case,external,cfg=prepare(external_case);result=flow.operate(cfg,'run');cfg['campaign']=result['campaign']
    old={p:p.read_bytes() for p in Path(cfg['campaign']).glob('completed/*.json')}
    # Legitimate extra verified metadata changes the archive/content identity, not science.
    (external/'extra.json').write_text('{"note":"changed identity"}')
    pack_bbl(external,Path(cfg['input_roots'][0]))
    with pytest.raises(ValueError,match='campaign differs'):flow.operate(cfg,'resume')
    assert all(p.read_bytes()==data for p,data in old.items())


def test_staging_streams_no_archive_read_bytes_and_enforces_size_budget(external_case,monkeypatch,tmp_path):
    _,external,cfg=prepare(external_case);original=Path.read_bytes
    def bounded(path):
        if str(path).endswith('.tar.gz'):raise AssertionError('archive must stream')
        return original(path)
    monkeypatch.setattr(Path,'read_bytes',bounded)
    value=flow.bbl_input(Path(cfg['input_roots'][0]),1,destination=tmp_path/'staged')
    assert value['status']=='VERIFIED_PENDING_NATIVE'
    monkeypatch.setattr(flow,'BBL_MAX_FILE_BYTES',4)
    with pytest.raises(ValueError,match='budget'):flow.bbl_input(Path(cfg['input_roots'][0]),1)


def test_frozen_b2_contract_remains_without_external_argument(external_case,tmp_path):
    import inspect
    case,external,cfg=prepare(external_case)
    assert 'bbl_artifacts' not in inspect.signature(b2.execute).parameters
    baseline=b2.execute(case['paper'].parent,tmp_path/'legacy',Path(cfg['profile_dir'])/'parser.json',allow_experimental=True)
    assert baseline['statuses']=={'parse_error':1}
    assert baseline['tables']['bibtex']==0


def test_native_partial_cache_is_reused_by_adapter(external_case,monkeypatch):
    case,external,cfg=prepare(external_case);identity=flow.bbl_input(Path(cfg['input_roots'][0]),1)
    output=Path(cfg['output_root']);profile=Path(cfg['profile_dir'])/'parser.json'
    native=runner.run;calls=[]
    def interrupted(*args,**kwargs):
        result=native(*args,**kwargs);calls.append(result);raise KeyboardInterrupt('after native output, before receipt')
    monkeypatch.setattr(runner,'run',interrupted)
    with pytest.raises(KeyboardInterrupt):flow.execute_external(case['paper'].parent,output,profile,
        artifact_root=external,artifact_identity=identity,allow_experimental=True)
    def cached(*args,**kwargs):
        result=native(*args,**kwargs);assert result['cached_papers']==1;return result
    monkeypatch.setattr(runner,'run',cached)
    result=flow.execute_external(case['paper'].parent,output,profile,artifact_root=external,artifact_identity=identity,allow_experimental=True)
    assert result['native_verified'] and result['statuses']=={'success':1}


@pytest.mark.parametrize("policy_form",["absent","null"])
def test_verified_but_unused_artifact_does_not_claim_consumption(external_case,policy_form):
    case,archives,cfg=external_case;source=case["source"]
    (source/"refs.bib").write_text("@article{k,title={Local bibliography},year={2023}}",encoding="utf8")
    rec=case["manifest"]["versions"]["v1"];rec.pop("bbl_policy")
    if policy_form=="null":rec["bbl_policy"]=None
    rec["files"].append("refs.bib");rec["file_checksums"]["refs.bib"]=audit.sha(source/"refs.bib")
    (case["paper"]/"manifest.json").write_bytes(runner.encoded(case["manifest"]))
    prepare(external_case);result=flow.operate(cfg,"run")
    usage=result["summary"]["external_bbl_usage"][0]
    assert usage["status"]=="VERIFIED_UNUSED_OR_REJECTED" and not usage["consumed_files"]
    assert result["summary"]["statuses"]=={"success":1}
    final=flow.operate(dict(cfg,campaign=result["campaign"]),"finalize")
    assert pq.read_table(Path(final["report"])/"bibtex.parquet").to_pylist()[0]["title"]=="Local bibliography"


def test_native_staging_mutation_rejected_before_runner(external_case,monkeypatch):
    case,external,cfg=prepare(external_case);identity=flow.bbl_input(Path(cfg["input_roots"][0]),1)
    (external/"unexpected.bbl").write_text("unverified data")
    monkeypatch.setattr(runner,"run",Mock(side_effect=AssertionError("must reject before native")))
    with pytest.raises(ValueError,match="Staged BBL identity"):
        flow.execute_external(case["paper"].parent,Path(cfg["output_root"]),Path(cfg["profile_dir"])/"parser.json",
            artifact_root=external,artifact_identity=identity,allow_experimental=True)
    runner.run.assert_not_called()


def test_mixed_null_and_valid_policy_keeps_both_versions_and_own_evidence(external_case,monkeypatch):
    case,archives,cfg=external_case;source=case['paper']/'v2'
    shutil.copytree(case['source'],source)
    (source/'refs.bib').write_text('@article{k,title={Local second version evidence},year={2023}}',encoding='utf8')
    files=sorted(p.relative_to(source).as_posix() for p in source.rglob('*') if p.is_file())
    case['manifest']['versions']['v2']=dict(status='success',files=files,
        file_checksums={n:audit.sha(source/n) for n in files},bbl_policy=None)
    (case['paper']/'manifest.json').write_bytes(runner.encoded(case['manifest']))
    _,external,cfg=prepare(external_case)
    before=copy.deepcopy(case['manifest'])
    bindings=flow.artifact_bindings(runner.selection(case['paper'].parent),external)
    assert set(bindings)=={case['aid']+'v1'} and bindings[case['aid']+'v1']
    assert audit.read(case['paper']/'manifest.json')==before
    result=flow.operate(cfg,'run');cfg=dict(cfg,campaign=result['campaign'])
    assert result['summary']['versions']==2 and result['summary']['statuses']=={'success':2}
    usage=result['summary']['external_bbl_usage'][0]
    by_version={r['version']:r for r in usage['versions']}
    assert by_version[1]['status']=='CONSUMED' and by_version[2]['status']=='UNUSED_OR_REJECTED'
    assert by_version[2]['artifacts']=={} and not by_version[2]['consumed_files']
    checked=flow.inspect_cohort(flow.context(cfg),1)
    records={r['version']:r for r in checked['records']}
    assert records[1]['bibliography_evidence'][0]['title']=='Verified evidence'
    assert records[2]['bibliography_evidence'][0]['title']=='Local second version evidence'
    final=flow.operate(cfg,'finalize')
    for name,schema in audit.arrow_schemas().items():assert pq.read_schema(Path(final['report'])/f'{name}.parquet')==schema
    markers={p:p.read_bytes() for p in Path(cfg['campaign']).glob('completed/*.json')}
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('no reparse')))
    assert flow.operate(cfg,'resume')==result
    assert all(p.read_bytes()==data for p,data in markers.items())


@pytest.mark.parametrize('policy',[False,0,1,'',[],['bad'],'invalid'])
def test_non_null_malformed_policy_is_explicitly_rejected(policy,tmp_path):
    rows=[('2508.07872','24120010',1,tmp_path,dict(bbl_policy=policy))]
    with pytest.raises(ValueError,match='Malformed bbl_policy.*2508.07872v1'):
        flow.artifact_bindings(rows,tmp_path)


def test_absent_null_or_empty_policy_does_not_fabricate_bindings(tmp_path,monkeypatch):
    from src.m2 import artifacts
    check=Mock(side_effect=AssertionError('no external binding claimed'))
    monkeypatch.setattr(artifacts,'verified_bbl_artifacts',check)
    rows=[('2508.07872','24120010',i,tmp_path,record) for i,record in enumerate(
        [{},{'bbl_policy':None},{'bbl_policy':{}}],1)]
    assert flow.artifact_bindings(rows,tmp_path)=={}
    check.assert_not_called()
