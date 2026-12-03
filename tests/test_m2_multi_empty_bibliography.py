"""Cohort 0087: literal empty bibitem is a source defect, not a missing alias."""
import copy
from unittest.mock import Mock
import pytest
from tests.test_m2_multi_export import multi, cfg_for, make_archive, fast_native
from src.m2.parser import parse_versions


def source_payload(tmp_path):
    root=tmp_path/'v1';root.mkdir()
    # Minimal source-derived reproduction: arXiv_version.tex:3478, 2507.20303v1.
    (root/'arXiv_version.tex').write_text(
        r'\documentclass{article}\begin{document}Scientific $x=y$ \cite{HaiHed}.'
        r'\begin{thebibliography}{9}\bibitem{}'
        r'\bibitem{HaiHed}Haimi, A., Hedenmalm, H. The polyanalytic Ginibre ensembles. 2013.'
        r'\end{thebibliography}\end{document}')
    value=parse_versions('2507.20303',[(1,root)])
    assert value['versions'][0]['status']=='success'
    assert value['versions'][0]['citation_aliases']['']==''
    return value


def test_cohort0087_empty_bibitem_is_quarantined_without_payload_rewrite(tmp_path):
    p=source_payload(tmp_path);before=copy.deepcopy(p)
    with pytest.raises(ValueError,match='Missing own-version'):multi.b2.bibliography_policy([p])
    q=multi.flow.b2.bibliography_policy([p])
    assert q['status']=='UNRESOLVED' and q['unresolved_publications']==['2507.20303']
    assert q['native_success_versions']==q['uncertified_success_versions']==1
    assert any(i.get('reason_code')=='EMPTY_BIBLIOGRAPHY_PLACEHOLDER' for i in q['issues'])
    assert p==before
    assert multi.flow.b2.verify.__code__.co_code==multi.b2.verify.__code__.co_code
    assert multi.flow.b2.REPO==multi.b2.REPO  # immutable source verifier unchanged


@pytest.mark.parametrize('damage',['missing','null','wrong-target','missing-export','nonempty-raw','nonempty-field','other-version'])
def test_empty_key_adapter_does_not_hide_real_integrity_errors(tmp_path,damage):
    p=source_payload(tmp_path);v=p['versions'][0]
    if damage=='missing':del v['citation_aliases']['']
    elif damage=='null':v['citation_aliases']['']=None
    elif damage=='wrong-target':v['citation_aliases']['']='invented'
    elif damage=='missing-export':p['bibtex']=[e for e in p['bibtex'] if e['citation_key']!='']
    elif damage=='nonempty-raw':next(e for e in v['bibliography_evidence'] if e['key']=='')['raw']='Scientific reference'
    elif damage=='nonempty-field':next(e for e in v['bibliography_evidence'] if e['key']=='')['fields']={'note':'Scientific reference'}
    else:
        v2=copy.deepcopy(v);v2['version']=2;p['versions'].append(v2);del v['citation_aliases']['']
    with pytest.raises(ValueError):multi.flow.b2.bibliography_policy([p])


def test_projected_alias_and_regular_conflict_guards_preserved(tmp_path):
    p=source_payload(tmp_path);v=p['versions'][0]
    v['bibliography_evidence']=[e for e in v['bibliography_evidence'] if e['key']]
    del v['citation_aliases'][''];p['bibtex']=[e for e in p['bibtex'] if e['citation_key']]
    assert multi.flow.b2.bibliography_policy([p])==multi.b2.bibliography_policy([p])
    v['bibliography_scope_evidence']=copy.deepcopy(v['bibliography_evidence'])
    v['bibliography_scope_evidence'][0]['projected_key']='missing-scope'
    with pytest.raises(ValueError,match='Missing own-version'):multi.flow.b2.bibliography_policy([p])


def test_empty_placeholder_native_run_resume_and_consolidated_schemas(tmp_path,monkeypatch):
    f=multi.flow;runner=multi.runner;audit=multi.audit
    cfg=cfg_for(tmp_path,slot=2);cfg.update(run_start_cohort=87,run_end_cohort=87)
    archives=make_archive(tmp_path,87)
    # Repack only test-owned source with the literal empty bibitem reproduction.
    import tarfile
    corpus=tmp_path/'source';paper=next(corpus.iterdir());tex=paper/'v1/main.tex'
    tex.write_text(r'\documentclass{article}\begin{document}Scientific $x=y$ \cite{k}.'
        r'\begin{thebibliography}{9}\bibitem{}\bibitem{k}Jane Doe. Evidence. 2024.'
        r'\end{thebibliography}\end{document}')
    (paper/'v1/refs.bib').unlink()
    meta=audit.read(paper/'manifest.json');meta['versions']['v1'].update(files=['main.tex'],file_checksums={'main.tex':audit.sha(tex)})
    for n in ('manifest.json','metadata.json'):(paper/n).write_bytes(runner.encoded(meta))
    arc=archives/'cohort_0087_corpus.tar.gz'
    with tarfile.open(arc,'w:gz') as t:t.add(paper,arcname=paper.name)
    manifest=arc.with_name('cohort_0087_corpus.manifest.json');m=audit.read(manifest);m['archive_sha256']=audit.sha(arc);manifest.write_bytes(runner.encoded(m))
    arc.with_name(arc.name+'.sha256').write_text(audit.sha(arc)+'  '+arc.name+'\n')
    monkeypatch.setattr(runner,'VersionExecutor',fast_native())
    plan=multi.plan(cfg);multi.run(cfg);cfg['run_campaigns']=[p['campaign'] for p in plan['plans']]
    root=multi.Path(cfg['run_campaigns'][0]);before={p:p.read_bytes() for p in root.rglob('*') if p.is_file()}
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('verified cohort must not reparse')))
    assert multi.run(cfg)['completed']==[87]
    out=multi.build_export(cfg);checked=multi.audit_export(out['report'],cfg)
    assert checked['summary']['statuses']=={'success':1}
    assert checked['summary']['dataset_ready'] is False
    assert all(p.read_bytes()==data for p,data in before.items())
    import pyarrow.parquet as pq
    for n,schema in audit.arrow_schemas().items():assert pq.read_schema(multi.Path(out['report'])/(n+'.parquet'))==schema



def test_original_fbd_campaign_is_reaudited_read_only_with_new_subset(tmp_path,monkeypatch):
    import importlib.util
    import subprocess
    from tests.test_m2_multi_export import ROOT
    f=multi.flow;runner=multi.runner;audit=multi.audit
    cfg=cfg_for(tmp_path,slot=2);make_archive(tmp_path,86);make_archive(tmp_path,87)
    old_sha="fbd7df5d1dac54a82efbeb293e72b57592e8896f"
    tools=tmp_path/"old-tools"
    subprocess.run(["git","-c","core.autocrlf=false","clone","--shared","--no-checkout",str(ROOT),str(tools)],check=True,capture_output=True)
    subprocess.run(["git","-c","safe.directory="+tools.as_posix(),"-C",str(tools),"checkout","--detach",old_sha],check=True,capture_output=True)
    spec=importlib.util.spec_from_file_location("original_fbd_helper",tools/"scripts/m2_final_export.py")
    old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
    profile=multi.Path(cfg["shared_output_root"])/cfg["student_id"]/"profiles"/"original-fbd"
    old.freeze(profile,old_sha,sequential=True)
    monkeypatch.setattr(runner,"VersionExecutor",fast_native())
    # The original shared helper requires the full official range in campaign identity.
    # Materialize tiny triplets but run exactly one cohort, modelling a partial old campaign.
    for n in range(51,101):
        if n not in (86,87):make_archive(tmp_path,n)
    native=multi.native_config(cfg,51,100);native["profile_dir"]=str(profile)
    native.update(output_root=cfg["shared_output_root"],shared_output_root=cfg["shared_output_root"],member_slot=2)
    ctx=old.context(native);root=ctx["root"];root.mkdir(parents=True)
    with old.b2.writer(root):
        old.b2.publish(root/"definition.json",runner.encoded(ctx["definition"]))
        old.cohort_run(ctx,86)
    before={p:p.read_bytes() for p in root.rglob("*") if p.is_file()}
    cfg.update(source_campaigns=[dict(campaign=str(root),profile_dir=str(profile))],run_start_cohort=87,run_end_cohort=87,
        local_write_root=str(tmp_path/"local-output"))
    plan=multi.plan(cfg);assert plan["pending"]==[87]
    multi.run(cfg);cfg["run_campaigns"]=[p["campaign"] for p in plan["plans"]]
    monkeypatch.setattr(runner,"run",Mock(side_effect=AssertionError("completed sources must not reparse")))
    out=multi.build_export(cfg);checked=multi.audit_export(out["report"],cfg)
    assert checked["summary"]["included_cohorts"]==[86,87]
    assert all(p.read_bytes()==data for p,data in before.items())
    marker=root/"completed/0086.json";original=marker.read_bytes()
    marker.write_bytes(b"corrupt test-owned receipt")
    with pytest.raises((ValueError,KeyError)):multi.build_export(cfg)
    marker.write_bytes(original)
    assert all(p.read_bytes()==data for p,data in before.items())
