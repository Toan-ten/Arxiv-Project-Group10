"""Windows B2 archive/batch/report qualification; network and real data writes forbidden."""
import copy
import io
import json
from pathlib import Path
import tarfile
from unittest.mock import Mock
import pytest
from scripts import m2_b2_release as b2, m2_b2_audit as audit
from scripts import m2_b2_workflow as flow
from src.m2 import runner


def fixture_archive(root, number, *, conflict=False, unsafe=None):
    aid=f"2508.{7872+(number-1)*100:05d}";paper=root/f"fixture-{number}"/aid.replace(".","-")
    paper.mkdir(parents=True)
    versions={}
    for v in (1,2):
        source=paper/f"v{v}";source.mkdir()
        # conflict=True: v2 also carries a hand-written reference list in the body,
        # which still needs review (ADR-006 settles field conflicts by rule instead).
        body=(r"Preserved $x=y$.\section*{References}Doe, J. 2025. Evidence." if conflict and v==2
              else r"Preserved $x=y$ \cite{k}.\bibliography{refs}")
        (source/"main.tex").write_text(r"\documentclass{article}\begin{document}\section{Evidence}"
            +body+r"\end{document}",encoding="utf8")
        (source/"refs.bib").write_text("@article{k,title={Evidence},author={Doe, Jane},year={2024}}",encoding="utf8")
        versions[f"v{v}"]=dict(status="success",files=["main.tex","refs.bib"],
            file_checksums={n:audit.sha(source/n) for n in ["main.tex","refs.bib"]})
    versions.update(v3=dict(status="no_tex_source"),v4=dict(status="timeout"))
    for n in ["metadata.json","manifest.json"]:
        (paper/n).write_bytes(runner.encoded(dict(contract_version=2,arxiv_id=aid,mssv="24120010",versions=versions)))
    archives=root/"archives";archives.mkdir(exist_ok=True)
    path=archives/f"cohort_{number:04d}_corpus.tar.gz"
    with tarfile.open(path,"w:gz") as t:
        t.add(paper,arcname=paper.name)
        if unsafe:
            m=tarfile.TarInfo(unsafe);m.size=1;t.addfile(m,io.BytesIO(b"x"))
    return aid,path


@pytest.fixture
def config(tmp_path,monkeypatch):
    monkeypatch.setattr(runner,"VersionExecutor",lambda seconds:lambda ver,func,args:func(*args))
    fixture_archive(tmp_path,1);fixture_archive(tmp_path,2,conflict=True)
    parser_manifest=tmp_path/"parser.json";b2.freeze(b2.REPO,parser_manifest)
    workflow=tmp_path/"workflow.json";flow.freeze(workflow,parser_manifest)
    catalog=tmp_path/"catalog.json";flow.catalog(tmp_path/"archives",[1,2],catalog)
    return dict(archive_root=str(tmp_path/"archives"),catalog=str(catalog),parser_manifest=str(parser_manifest),
        workflow_manifest=str(workflow),output_root=str(tmp_path/"output"),scratch_root=str(tmp_path/"scratch"),
        cohorts=[dict(number=1),dict(number=2)],batch_size=2,allow_experimental=True)


def test_plan_is_read_only_and_runtime_chain_is_pinned(config):
    plan=flow.operate(config,"plan")
    assert plan["cohorts"]==[1,2] and plan["parser_fingerprint"]==b2.fingerprint(b2.REPO)
    assert not Path(config["output_root"]).exists() and not Path(config["scratch_root"]).exists()
    p=Path(config["workflow_manifest"]);data=audit.read(p);data["helper_sha256"]="0"*64;p.write_bytes(runner.encoded(data))
    with pytest.raises(ValueError,match="workflow bytes"):flow.operate(config,"plan")


def test_archive_batch_report_resume_and_no_parser_for_report(config,monkeypatch):
    before={str(p):audit.sha(p) for p in Path(config["archive_root"]).iterdir()}
    result=flow.operate(config,"run");root=Path(result["campaign"])
    assert result["completed_cohorts"]==[1,2]
    report=Path(result["aggregate_report"]);summary=audit.read(report/"benchmark_summary.json")
    assert summary["processing_status"]=="COMPLETE" and summary["versions"]==8 and summary["papers"]==2
    assert summary["statuses"]==dict(success=4,empty_no_tex=2,source_unavailable=2)
    assert summary["selected_expected_publications"]==200
    assert sum(len(x["omitted_ids"]) for x in summary["archive_coverage"].values())==198
    assert not summary["dataset_ready"] and summary["unresolved_publications"]==["2508.07972"]
    assert not list((root/"reports").rglob("READY.json"))
    hashes={str(p):audit.sha(p) for p in root.rglob("*") if p.is_file()}
    monkeypatch.setattr(runner,"run",Mock(side_effect=AssertionError("no duplicate native invocation")))
    monkeypatch.setattr(flow,"extract_archive",Mock(side_effect=AssertionError("do not re-extract")))
    assert flow.operate(config,"run")==result
    flow.operate(config,"report")
    assert hashes=={str(p):audit.sha(p) for p in root.rglob("*") if p.is_file()}
    assert before=={str(p):audit.sha(p) for p in Path(config["archive_root"]).iterdir()}


def test_mid_batch_interrupt_keeps_completed_and_resumes(config,monkeypatch):
    original=b2.execute
    def stop(corpus,*a,**kw):
        if Path(corpus).name=="cohort_0002_corpus":raise KeyboardInterrupt("simulated stop")
        return original(corpus,*a,**kw)
    monkeypatch.setattr(b2,"execute",stop)
    with pytest.raises(KeyboardInterrupt):flow.operate(config,"run")
    completed=list(Path(config["output_root"]).rglob("completed/0001.json"));assert len(completed)==1
    old=completed[0].read_bytes()
    summaries=[audit.read(p) for p in Path(config["output_root"]).rglob("benchmark_summary.json")]
    assert summaries and all(s["processing_status"]=="PARTIAL" and s["versions"]==4 for s in summaries)
    snapshots={str(p):p.read_bytes() for p in Path(config["output_root"]).rglob("REPORT_COMPLETE.json")}
    monkeypatch.setattr(b2,"execute",original)
    original_run=runner.run
    def only_second(corpus,*a,**kw):
        assert Path(corpus).name!="cohort_0001_corpus"
        return original_run(corpus,*a,**kw)
    monkeypatch.setattr(runner,"run",only_second)
    result=flow.operate(config,"run")
    assert result["completed_cohorts"]==[1,2] and completed[0].read_bytes()==old
    assert all(Path(p).read_bytes()==b for p,b in snapshots.items())


@pytest.mark.parametrize("what",["archive","catalog","parser_manifest","workflow_manifest","parquet","report","input","marker"])
def test_corruption_cannot_be_skipped(config,what):
    if what in {"parquet","report","input","marker"}:result=flow.operate(config,"run")
    if what=="archive":target=next(Path(config["archive_root"]).glob("*.tar.gz"))
    elif what in {"catalog","parser_manifest","workflow_manifest"}:target=Path(config[what])
    elif what=="parquet":target=next(Path(result["campaign"]).glob("results/*/*/native/*/data/bibtex/*.parquet"))
    elif what=="report":target=Path(result["aggregate_report"])/"paper_results.csv"
    elif what=="input":target=next(Path(config["scratch_root"]).rglob("v1/refs.bib"))
    else:target=next(Path(result["campaign"]).glob("completed/*.json"))
    with target.open("ab") as stream:stream.write(b"tamper")
    with pytest.raises((ValueError,runner.ParseError)):flow.operate(config,"run")


@pytest.mark.parametrize("path",["../outside.tex","C:/outside.tex","a\\evil.tex","/outside.tex","2508-07872/../../evil"])
def test_unsafe_archive_never_reaches_parser(tmp_path,path,monkeypatch):
    _,archive=fixture_archive(tmp_path,1,unsafe=path)
    monkeypatch.setattr(runner,"run",Mock(side_effect=AssertionError("must not parse unsafe input")))
    with pytest.raises(ValueError):flow.extract_archive(archive,tmp_path/"stage")
    assert not (tmp_path/"outside.tex").exists()


def test_wrong_publication_or_cohort_is_not_accepted(config):
    config["cohorts"]=[dict(number=1,papers=["2508.07972"])]
    with pytest.raises(ValueError,match="publication"):flow.operate(config,"run")


def test_report_never_parses_uncompleted_cohort(config,monkeypatch):
    monkeypatch.setattr(runner,"run",Mock(side_effect=AssertionError("report must not parse")))
    result=flow.operate(config,"report")
    s=audit.read(Path(result["aggregate_report"])/"benchmark_summary.json")
    assert s["processing_status"]=="PARTIAL" and s["versions"]==0 and s["success_rate_versions"] is None


def test_resize_does_not_change_campaign_or_verified_outputs(config,monkeypatch):
    config["batch_size"]=1;result=flow.operate(config,"run")
    old={str(p):audit.sha(p) for p in Path(result["campaign"]).glob("completed/*.json")}
    config["batch_size"]=2
    monkeypatch.setattr(runner,"run",Mock(side_effect=AssertionError("no reparse on resize")))
    resumed=flow.operate(config,"run")
    assert resumed["campaign"]==result["campaign"]
    assert old=={str(p):audit.sha(p) for p in Path(result["campaign"]).glob("completed/*.json")}



def test_rechecksummed_report_value_change_still_rejected(config):
    import pyarrow as pa
    import pyarrow.parquet as pq
    result=flow.operate(config,"run");root=Path(result["aggregate_report"])
    path=root/"data/bibtex/part-00000.parquet";table=pq.read_table(path);rows=table.to_pylist()
    rows[0]["year"]=1999;pq.write_table(pa.Table.from_pylist(rows,schema=table.schema),path,compression="zstd")
    checks=audit.read(root/"report_checksums.json");checks["data/bibtex/part-00000.parquet"]=audit.sha(path)
    (root/"report_checksums.json").write_bytes(runner.encoded(checks))
    (root/"REPORT_COMPLETE.json").write_bytes(runner.encoded(dict(report_checksums_sha256=audit.sha(root/"report_checksums.json"))))
    with pytest.raises(ValueError,match="differs from verified native rows"):flow.operate(config,"report")


def test_partial_triplet_and_mismatched_server_sha_are_rejected(config):
    root=Path(config["archive_root"]);manifest=root/"cohort_0001_corpus.manifest.json"
    manifest.write_text("{}")
    with pytest.raises(ValueError,match="Incomplete M1 triplet"):
        flow.catalog(root,[1],root.parent/"bad-catalog.json")
    (root/"cohort_0001_corpus.tar.gz.sha256").write_text("0"*64+"  cohort_0001_corpus.tar.gz")
    flow.catalog(root,[1],root.parent/"bad-catalog.json")
    config["catalog"]=str(root.parent/"bad-catalog.json");config["cohorts"]=[dict(number=1)]
    with pytest.raises(ValueError,match="triplet identity"):flow.operate(config,"plan")


def test_native_checkpoint_survives_report_publish_interruption(config,monkeypatch):
    original=Path.rename;stopped=False
    def interrupted(self,target):
        nonlocal stopped
        if self.name.startswith(".staging-") and not stopped:
            stopped=True;raise OSError("simulated report rename interruption")
        return original(self,target)
    monkeypatch.setattr(Path,"rename",interrupted)
    with pytest.raises(OSError):flow.operate(config,"run")
    markers={str(p):p.read_bytes() for p in Path(config["output_root"]).rglob("completed/*.json")}
    assert len(markers)==2
    monkeypatch.setattr(Path,"rename",original)
    monkeypatch.setattr(runner,"run",Mock(side_effect=AssertionError("report failure must not reparse")))
    result=flow.operate(config,"run")
    assert result["completed_cohorts"]==[1,2] and all(Path(p).read_bytes()==v for p,v in markers.items())



def test_no_baseline_runtime_helpers_imported():
    import ast
    tree=ast.parse((b2.REPO/flow.SELF).read_text())
    imports=[ast.dump(n) for n in ast.walk(tree) if isinstance(n,(ast.Import,ast.ImportFrom))]
    assert not any("m2_colab_" in n or "m2_parser_candidate" in n for n in imports)



def test_complete_clear_cohort_can_publish_ready(config,tmp_path):
    _,ids=flow.expected_ids(1)
    base=tmp_path/"full-archive-input";base.mkdir()
    first=Path(config["archive_root"]).parent/"fixture-1"/ids[0].replace(".","-")
    import shutil
    shutil.copytree(first,base/first.name)
    for aid in ids:
        paper=base/aid.replace(".","-");paper.mkdir(exist_ok=True)
        if aid==ids[0]:
            value=audit.read(paper/"manifest.json");value["versions"].pop("v4")
        else:value=dict(contract_version=2,arxiv_id=aid,mssv="24120010",versions={"v1":dict(status="no_tex_source")})
        for name in ["manifest.json","metadata.json"]:(paper/name).write_bytes(runner.encoded(value))
    archive=Path(config["archive_root"])/"cohort_0001_corpus.tar.gz"
    with tarfile.open(archive,"w:gz") as t:
        for paper in sorted(base.iterdir()):t.add(paper,arcname=paper.name)
    new_catalog=tmp_path/"full-catalog.json";flow.catalog(config["archive_root"],[1],new_catalog)
    config["catalog"]=str(new_catalog);config["cohorts"]=[dict(number=1)]
    result=flow.operate(config,"run");report=Path(result["aggregate_report"])
    summary=audit.read(report/"benchmark_summary.json")
    assert summary["dataset_ready"] and (report/"READY.json").is_file()
    assert summary["papers"]==100 and summary["versions"]==102
    assert summary["statuses"]==dict(success=2,empty_no_tex=100)
    assert summary["archive_coverage"]["1"]["omitted_ids"]==[]


def test_tar_symlink_and_duplicate_are_rejected(tmp_path):
    for kind in ["symlink","duplicate"]:
        archive=tmp_path/(kind+".tar.gz")
        with tarfile.open(archive,"w:gz") as t:
            member=tarfile.TarInfo("2508-07872")
            if kind=="symlink":member.type=tarfile.SYMTYPE;member.linkname="../../outside";t.addfile(member)
            else:
                member.type=tarfile.DIRTYPE;t.addfile(member);t.addfile(member)
        with pytest.raises(ValueError,match="Link/special/duplicate"):
            flow.extract_archive(archive,tmp_path/(kind+"-stage"))
