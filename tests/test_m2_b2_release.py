"""B2-only release gates: structural audit is distinct from metadata adjudication."""
import copy
import json
from pathlib import Path
from unittest.mock import Mock
import pytest
from src.m2 import runner
from scripts import m2_b2_release as b2
from scripts import m2_b2_audit as audit

@pytest.fixture
def environment(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "VersionExecutor", lambda seconds: lambda ver, func, args: func(*args))
    corpus = tmp_path / "corpus"
    for v, year in [(1, 2024), (2, 2024)]:
        source = corpus / "2508-00001" / f"v{v}"
        source.mkdir(parents=True)
        (source / "main.tex").write_text(r"\documentclass{article}\begin{document}\section{Science}"
            r"Visible $x=y$ \cite{k}.\bibliography{refs}\end{document}", encoding="utf8")
        (source / "refs.bib").write_text("@article{k,title={Evidence},author={Doe, Jane},year={"+str(year)+"}}", encoding="utf8")
    paper=corpus/"2508-00001"
    versions={f"v{v}":dict(status="success", files=["main.tex","refs.bib"],
        file_checksums={n:audit.sha(paper/f"v{v}"/n) for n in ["main.tex","refs.bib"]}) for v in [1,2]}
    for filename in ["manifest.json","metadata.json"]:
        (paper/filename).write_bytes(runner.encoded(dict(contract_version=2,arxiv_id="2508.00001",mssv="24120010",versions=versions)))
    manifest=tmp_path/"b2.json"
    b2.freeze(Path(__file__).resolve().parents[1],manifest)
    return corpus,tmp_path/"output",manifest

def test_positive_resume_reaudits_without_parser_or_native_rerun(environment,monkeypatch):
    corpus,out,manifest=environment
    result=b2.execute(corpus,out,manifest,allow_experimental=True)
    assert result["native_verified"] and result["release_ready"]
    root=Path(result["campaign"])
    before={str(p):p.read_bytes() for p in root.rglob("*") if p.is_file()}
    monkeypatch.setattr(runner,"run",Mock(side_effect=AssertionError("completed must re-audit, not rerun")))
    assert b2.execute(corpus,out,manifest,allow_experimental=True)==result
    assert before=={str(p):p.read_bytes() for p in root.rglob("*") if p.is_file()}

@pytest.mark.parametrize("mutation",["source","helper","fingerprint","base","reuse","status","inventory"])
def test_manifest_cannot_be_relaxed(environment,mutation):
    _,_,path=environment; m=audit.read(path)
    if mutation=="source": m["source_files"]["src/m2/parser.py"]="0"*64
    elif mutation=="helper": m["helper_files"]["scripts/m2_b2_release.py"]="0"*64
    elif mutation=="fingerprint": m["parser_fingerprint"]="0"*64
    elif mutation=="base": m["base_commit"]="0"*40
    elif mutation=="reuse": m["allow_a_checkpoint_reuse"]=True
    elif mutation=="status": m["status"]="production"
    else: m["source_files"].pop("src/m2/runner.py")
    path.write_bytes(runner.encoded(m))
    with pytest.raises(ValueError): b2.verify(path,allow_experimental=True)

def test_no_implicit_production_or_gpu(environment,monkeypatch):
    corpus,out,manifest=environment
    with pytest.raises(ValueError,match="experimental"): b2.execute(corpus,out,manifest)
    monkeypatch.setenv("COLAB_GPU","1")
    with pytest.raises(ValueError,match="CPU"): b2.execute(corpus,out,manifest,allow_experimental=True)
    assert not out.exists()

def native(environment):
    corpus,out,manifest=environment
    result=b2.execute(corpus,out,manifest,allow_experimental=True)
    marker=audit.read(Path(result["campaign"])/"processed.json")
    return result,marker,corpus,out,manifest

@pytest.mark.parametrize("mutation,message",[
    ("provenance","Run provenance mismatch"),("value","Attempt differs from checkpoints"),
    ("checkpoint","Paper checkpoint checksum mismatch"),("parquet","Parquet checksum mismatch"),
    ("own_version","Citation lacks bibliography evidence in its own version"),
    ("alias","Citation lacks bibliography evidence in its own version"),
    ("selection","selection"),("foreign_parser","parser"),("dimension_value","Attempt differs from checkpoints")])
def test_strict_native_guards_not_hidden_by_b2_identity(environment,mutation,message):
    result,marker,corpus,_,manifest=native(environment)
    attempt=audit.read(Path(marker["attempt_path"]));root=Path(attempt["run_root"])
    if mutation=="provenance": attempt["provenance"]["git_commit"]="0"*40
    elif mutation=="foreign_parser": attempt["provenance"]["parser_fingerprint"]="a"*64
    elif mutation=="value": attempt["versions_detail"][0]["root"]="wrong.tex"
    elif mutation=="dimension_value": attempt["versions_detail"][0]["layout_metadata"]=[{"dimensions":[["width","99pt"]]}]
    elif mutation=="selection":
        rows=runner.selection(corpus)[:1]
        with pytest.raises(ValueError,match=message): b2.audit_native(attempt,rows,manifest,allow_experimental=True)
        return
    elif mutation=="parquet":
        with (root/"data/elements/part-00000.parquet").open("ab") as f: f.write(b"bad")
    else:
        path=root/"papers/2508-00001/result.json";env=audit.read(path)
        if mutation=="checkpoint": env["sha256"]="0"*64
        else:
            record=env["payload"]["versions"][0]
            if mutation=="own_version": record["bibliography_evidence"]=[]
            else: record["citation_aliases"]={"k":"foreign_key"}
            env["sha256"]=runner.digest(runner.encoded(env["payload"]))
        path.write_bytes(runner.encoded(env))
    with pytest.raises(ValueError,match=message): b2.audit_native(attempt,runner.selection(corpus),manifest,allow_experimental=True)

@pytest.mark.parametrize("part",["checkpoint","parquet","quality","attempt","processed"])
def test_completed_tamper_is_not_skipped(environment,part):
    result,marker,corpus,out,manifest=native(environment);root=Path(result["campaign"])
    target={"checkpoint":Path(marker["attempt_path"]).parent.parent/"papers/2508-00001/result.json",
        "parquet":Path(marker["attempt_path"]).parent.parent/"data/bibtex/part-00000.parquet",
        "quality":root/"quality.json","attempt":Path(marker["attempt_path"]),"processed":root/"processed.json"}[part]
    if part=="processed":
        saved=audit.read(target);saved["result"]["release_ready"]=False;target.write_bytes(runner.encoded(saved))
    else:
        with target.open("ab") as f:f.write(b"tamper")
    with pytest.raises((ValueError,runner.ParseError)): b2.execute(corpus,out,manifest,allow_experimental=True)

def test_interrupt_before_marker_resumes_verified_native_cache(environment,monkeypatch):
    corpus,out,manifest=environment; original=b2.publish
    def interrupted(path,data):
        if Path(path).name=="processed.json": raise KeyboardInterrupt()
        return original(path,data)
    monkeypatch.setattr(b2,"publish",interrupted)
    with pytest.raises(KeyboardInterrupt): b2.execute(corpus,out,manifest,allow_experimental=True)
    assert not list(out.rglob("processed.json"))
    checkpoints={str(p):p.read_bytes() for p in out.rglob("papers/*/result.json")}
    assert checkpoints
    monkeypatch.setattr(b2,"publish",original)
    monkeypatch.setattr(runner,"parse_versions",Mock(side_effect=AssertionError("valid native cache must be reused")))
    result=b2.execute(corpus,out,manifest,allow_experimental=True)
    assert result["release_ready"] and checkpoints=={str(p):p.read_bytes() for p in out.rglob("papers/*/result.json")}

def test_stale_lock_foreign_campaign_and_overlaps_refused(environment):
    corpus,out,manifest=environment
    out.mkdir();(out/"benchmark.json").write_text("{}")
    with pytest.raises(ValueError,match="foreign"):b2.execute(corpus,out,manifest,allow_experimental=True)
    with pytest.raises(ValueError,match="overlap"):b2.execute(corpus,corpus/"output",manifest,allow_experimental=True)
    (out/"benchmark.json").unlink()
    result=b2.execute(corpus,out,manifest,allow_experimental=True)
    lock=Path(result["campaign"])/".b2-writer.lock";lock.write_text("interrupted")
    with pytest.raises(ValueError,match="lock"):b2.execute(corpus,out,manifest,allow_experimental=True)
    assert lock.read_text()=="interrupted"

def test_conflicting_metadata_is_not_certified_and_source_provenance_retained(environment):
    corpus,out,manifest=environment;source=corpus/"2508-00001/v2/refs.bib"
    source.write_text(source.read_text().replace("2024","2025"),encoding="utf8")
    paper=source.parent.parent
    for name in ["manifest.json","metadata.json"]:
        data=audit.read(paper/name);data["versions"]["v2"]["file_checksums"]["refs.bib"]=audit.sha(source)
        (paper/name).write_bytes(runner.encoded(data))
    result=b2.execute(corpus,out,manifest,allow_experimental=True)
    assert result["native_verified"] and not result["release_ready"]
    assert result["quality_status"]=="UNRESOLVED" and result["uncertified_success_versions"]==2
    root=Path(result["campaign"]);assert not (root/"READY.json").exists()
    quality=audit.read(root/"quality.json");issue=next(i for i in quality["issues"] if i["field"]=="year")
    assert {x["value"] for x in issue["evidence"]}=={2024,2025}
    assert all(x["source"] and x["raw_sha256"] and x["fields"] for x in issue["evidence"])
    before=(root/"quality.json").read_bytes()
    assert b2.execute(corpus,out,manifest,allow_experimental=True)==result and (root/"quality.json").read_bytes()==before

def test_policy_checks_venue_not_present_in_official_schema(environment):
    from src.m2.parser import parse_versions
    corpus,_,_=environment
    for version,venue in [(1,"Venue A"),(2,"Venue B")]:
        (corpus/"2508-00001"/f"v{version}"/"refs.bib").write_text(
            "@inproceedings{k,title={Evidence},author={Doe, Jane},year={2024},booktitle={"+venue+"}}",encoding="utf8")
    payload=parse_versions("2508.00001",[(2,corpus/"2508-00001/v2"),(1,corpus/"2508-00001/v1")])
    before=copy.deepcopy(payload)
    result=b2.bibliography_policy([payload])
    assert any(i["field"]=="booktitle" for i in result["issues"]) and payload==before
    reverse=copy.deepcopy(payload);reverse["versions"].reverse()
    assert b2.bibliography_policy([reverse])==result

def test_auditor_invariant_body_matches_frozen_strict_audit():
    import ast,inspect
    from scripts import m2_colab_recovery as old
    ours=ast.parse(inspect.getsource(audit.audit_attempt)).body[0]
    theirs=ast.parse(inspect.getsource(old.audit_attempt)).body[0]
    assert ast.dump(ours,include_attributes=False)==ast.dump(theirs,include_attributes=False)


def test_distinct_work_and_release_evidence_is_not_invented_conflict(tmp_path):
    from src.m2.parser import parse_versions
    sources=[]
    for v,doi,release,year in [(1,"10.1234/first","1.3.1",2022),(2,"10.1234/second","1.3.3",2025)]:
        root=tmp_path/f"v{v}";root.mkdir()
        (root/"main.tex").write_text(r"\documentclass{article}\begin{document}Use \cite{k}.\bibliography{r}\end{document}",encoding="utf8")
        (root/"r.bib").write_text("@manual{k,title={Software},author={Doe, Jane},doi={"+doi+"},year={"+str(year)+"},note={R package version "+release+"}}",encoding="utf8")
        sources.append((v,root))
    payload=parse_versions("2508.00001",sources)
    assert all(r["status"]=="success" for r in payload["versions"])
    assert len(payload["bibtex"])==2 and b2.bibliography_policy([payload])["status"]=="CLEAR"


def test_b2_does_not_load_a_runtime_helpers():
    import ast
    for name in ["m2_b2_release.py","m2_b2_audit.py"]:
        tree=ast.parse((Path(__file__).resolve().parents[1]/"scripts"/name).read_text())
        imports=[ast.dump(n) for n in ast.walk(tree) if isinstance(n,(ast.Import,ast.ImportFrom))]
        assert not any("m2_colab_" in n or "m2_parser_candidate" in n for n in imports)


def test_ready_tamper_is_rejected_after_full_reaudit(environment):
    result,_,corpus,out,manifest=native(environment)
    ready=Path(result["campaign"])/"READY.json";ready.write_text("{}")
    with pytest.raises(ValueError,match="Existing B2 evidence differs"):
        b2.execute(corpus,out,manifest,allow_experimental=True)


def test_retryable_timeout_never_creates_completion_and_can_resume(environment,monkeypatch):
    corpus,out,manifest=environment
    def deadline(*args):raise TimeoutError("simulated transient deadline")
    monkeypatch.setattr(runner,"VersionExecutor",lambda seconds:deadline)
    with pytest.raises(ValueError,match="Partial/foreign publication"):
        b2.execute(corpus,out,manifest,allow_experimental=True)
    assert not list(out.rglob("processed.json")) and not list(out.rglob("READY.json"))
    assert not list(out.rglob("papers/*/result.json"))
    assert list(out.rglob("partial/*.json"))
    monkeypatch.setattr(runner,"VersionExecutor",lambda seconds:lambda ver,func,args:func(*args))
    assert b2.execute(corpus,out,manifest,allow_experimental=True)["release_ready"]


def test_m3_consumes_only_the_verified_b2_native_tables(environment):
    import pyarrow.parquet as pq
    from src.m3.corpus import load_bibtex,join_publications
    result,receipt,_,_,_=native(environment)
    assert result["release_ready"]
    attempt=audit.read(receipt["attempt_path"]);data=Path(attempt["run_root"])/"data"
    entries=load_bibtex(str(data))
    assert entries==pq.read_table(data/"bibtex/part-00000.parquet").to_pylist()
    assert len(entries)==1 and entries[0]["citation_key"]=="k"
    assert join_publications([],entries)["2508.00001"]==(entries,[])
