"""B2-only archive -> publication-complete selection -> audit -> immutable reports.

No A/Round1 helpers, migration or checkpoint reuse. Local catalogs are explicit
byte pins, not a claim that an upstream M1 checksum/manifest was available.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile
import uuid

from scripts import m2_b2_release as b2, m2_b2_audit as audit
from src.m2 import runner

WORKFLOW = "b2-archive-batch-report-v1"
SELF = "scripts/m2_b2_workflow.py"
RANGES = "config/group10_id_ranges.json"


def freeze(path, parser_manifest):
    candidate=b2.verify(parser_manifest,allow_experimental=True)
    value=dict(format_version=1,workflow=WORKFLOW,status="experimental_windows_candidate",
        helper_sha256=audit.sha(b2.REPO/SELF),parser_manifest_sha256=audit.sha(parser_manifest),
        parser_fingerprint=candidate["parser_fingerprint"],ranges_sha256=audit.sha(b2.REPO/RANGES))
    b2.publish(Path(path),runner.encoded(value))
    return value


def verify(config):
    candidate=b2.verify(config["parser_manifest"],allow_experimental=config.get("allow_experimental",False))
    value=audit.read(config["workflow_manifest"])
    expected=dict(format_version=1,workflow=WORKFLOW,status="experimental_windows_candidate",
        helper_sha256=audit.sha(b2.REPO/SELF),parser_manifest_sha256=audit.sha(config["parser_manifest"]),
        parser_fingerprint=candidate["parser_fingerprint"],ranges_sha256=audit.sha(b2.REPO/RANGES))
    if value!=expected:raise ValueError("B2 workflow bytes/identity differ; explicit qualification required")
    return candidate


def no_links(path):
    path=Path(path)
    if any(p.is_symlink() or getattr(p,"is_junction",lambda:False)() for p in [path,*path.parents]):
        raise ValueError(f"Symlink/junction is not allowed in this Windows input/output profile: {path}")
    return path.resolve()


def safe(root,name):
    relative=PurePosixPath(name)
    if (not name or relative.is_absolute() or "\\" in name or ":" in name
            or any(p in {".",".."} or p.endswith(("."," ")) for p in relative.parts)):
        raise ValueError(f"Unsafe archive/catalog path: {name}")
    result=no_links(Path(root).joinpath(*relative.parts))
    if not result.is_relative_to(Path(root).resolve()):raise ValueError(f"Path outside input root: {name}")
    return result


def expected_ids(number):
    if type(number) is not int or not 1<=number<=200:raise ValueError("Cohort number must be 1..200")
    member=audit.read(b2.REPO/RANGES)["members"][(number-1)//50]
    if member["start_month"]!=member["end_month"] or member["end_id"]-member["start_id"]!=4999:
        raise ValueError("Unsupported Group 10 range configuration")
    start=member["start_id"]+((number-1)%50)*100
    prefix=member["start_month"].replace("-","")[2:]
    return member["mssv"],[f"{prefix}.{n:05d}" for n in range(start,start+100)]


def catalog(archive_root,numbers,path):
    root=no_links(archive_root);items=[]
    if len(set(numbers))!=len(numbers):raise ValueError("Duplicate cohort in catalog")
    for number in sorted(numbers):
        expected_ids(number)
        name=f"cohort_{number:04d}_corpus";archive=safe(root,name+".tar.gz")
        if not archive.is_file():raise ValueError(f"Missing archive: {archive}")
        manifest=root/(name+".manifest.json");sidecar=root/(name+".tar.gz.sha256")
        if manifest.exists()!=sidecar.exists():raise ValueError(f"Incomplete M1 triplet: {manifest}, {sidecar}")
        files={p.name:audit.sha(no_links(p)) for p in (manifest,sidecar) if p.exists()}
        items.append(dict(number=number,archive=archive.name,sha256=audit.sha(archive),sidecars=files,
            checksum_authority="M1_triplet" if files else "explicit_local_catalog_only"))
    result=dict(format_version=1,items=items)
    b2.publish(Path(path),runner.encoded(result))
    return result


def archive_item(root,item):
    number=item["number"];owner,ids=expected_ids(number)
    name=f"cohort_{number:04d}_corpus";archive=safe(root,item["archive"])
    if archive.name!=name+".tar.gz" or not re.fullmatch(r"[0-9a-f]{64}",item["sha256"]):
        raise ValueError("Wrong archive/cohort catalog identity")
    if not archive.is_file() or audit.sha(archive)!=item["sha256"]:raise ValueError(f"Archive checksum mismatch: {archive}")
    files=item.get("sidecars",{})
    authority="M1_triplet" if files else "explicit_local_catalog_only"
    if item.get("checksum_authority")!=authority:raise ValueError("Wrong archive checksum authority")
    if files:
        if set(files)!={name+".manifest.json",name+".tar.gz.sha256"}:raise ValueError("Incomplete M1 triplet")
        for file,h in files.items():
            p=safe(root,file)
            if not p.is_file() or audit.sha(p)!=h:raise ValueError(f"M1 sidecar checksum mismatch: {p}")
        manifest=audit.read(root/(name+".manifest.json"))
        sha_parts=(root/(name+".tar.gz.sha256")).read_text(encoding="utf-8-sig").strip().split()
        included=manifest.get("included_ids")
        if (sha_parts not in ([item["sha256"],archive.name],[item["sha256"],"*"+archive.name])
                or manifest.get("archive_sha256")!=item["sha256"] or manifest.get("cohort_number")!=number
                or manifest.get("archive_filename")!=archive.name or manifest.get("expected_ids")!=ids
                or manifest.get("expected_count")!=100 or not isinstance(included,list)
                or not all(isinstance(a,str) for a in included) or len(included)!=len(set(included))
                or not set(included)<=set(ids) or manifest.get("included_count")!=len(included)
                or manifest.get("omitted_count")!=100-len(included)):
            raise ValueError("M1 triplet identity/coverage differs")
    else:
        # Do not silently ignore new sidecars that were not pinned in the catalog.
        if any((root/(name+suffix)).exists() for suffix in (".manifest.json",".tar.gz.sha256")):
            raise ValueError("Uncatalogued M1 sidecar; create an explicit new catalog")
    return archive,owner,ids


def extract_archive(archive,stage):
    """Only regular files/directories, bounded, portable paths; never tar.extract."""
    stage=Path(stage);stage.mkdir(parents=True,exist_ok=False)
    seen=set();total=0
    with tarfile.open(archive,"r:gz") as stream:
        for member in stream:
            portable=PurePosixPath(member.name)
            if not portable.parts:raise ValueError("Empty archive member")
            path=safe(stage,member.name)
            key=portable.as_posix().casefold()
            if key in seen or not (member.isdir() or member.isfile()):
                raise ValueError(f"Link/special/duplicate archive member: {member.name}")
            seen.add(key);total+=member.size
            if len(seen)>500000 or total>20*1024**3:raise ValueError("Archive extraction budget exceeded")
            if member.isdir():path.mkdir(parents=True,exist_ok=True)
            else:
                path.parent.mkdir(parents=True,exist_ok=True)
                if shutil.disk_usage(path.parent).free < member.size+100*1024**2:raise ValueError("Insufficient scratch disk")
                with stream.extractfile(member) as source,path.open("xb") as output:shutil.copyfileobj(source,output)


def validate_corpus(corpus,number,item,archive_root):
    rows=runner.selection(corpus);owner,expected=expected_ids(number)
    dirs=sorted(p for p in corpus.iterdir() if p.is_dir());ids=[]
    for directory in dirs:
        info=audit.read(directory/"manifest.json");aid=info["arxiv_id"];ids.append(aid)
        if directory.name!=aid.replace(".","-") or aid not in expected or info["mssv"]!=owner:
            raise ValueError("Wrong publication/cohort/MSSV in archive")
    if len(ids)!=len(set(ids)) or set(ids)!={a for a,_,_,_,_ in rows}:
        raise ValueError("Duplicate or zero-version publication in archive")
    if any(a not in ids or student!=owner for a,student,_,_,_ in rows):raise ValueError("Wrong source owner")
    if item["sidecars"] and set(ids)!=set(audit.read(archive_root/f"cohort_{number:04d}_corpus.manifest.json")["included_ids"]):
        raise ValueError("Archive publication inventory differs from M1 sidecar")
    for _,_,version,directory,record in rows:audit.inspect_input(directory,version,record,runner)
    return dict(input_fingerprint=runner.source_fingerprint(corpus)[0],publications=ids,
                versions=len(rows),omitted_ids=[a for a in expected if a not in ids])


def materialize(ctx,spec,*,existing_only=False):
    number=spec["number"];item=ctx["items"][number]
    archive,_,_=archive_item(ctx["archives"],item)
    target=ctx["scratch"]/f"cohort_{number:04d}_corpus"
    receipt=ctx["root"]/"inputs"/f"{number:04d}.json"
    if target.exists():
        if not receipt.exists():raise ValueError("Unverified extracted input; preserve and review")
        actual=validate_corpus(target,number,item,ctx["archives"])
    else:
        if existing_only:raise ValueError("Report requires verified scratch input; run to restore it without reusing foreign cache")
        ctx["scratch"].mkdir(parents=True,exist_ok=True)
        stage=ctx["scratch"]/(target.name+".extract-"+uuid.uuid4().hex)
        extract_archive(archive,stage)
        actual=validate_corpus(stage,number,item,ctx["archives"])
        # Publish receipt before rename: either side of an interruption is recoverable.
        b2.publish(receipt,runner.encoded(dict(archive=item,**actual)))
        stage.rename(target)
    expected=dict(archive=item,**actual)
    if audit.read(receipt)!=expected:raise ValueError("Extracted input differs from pinned M1 receipt")
    return target,actual


def context(config):
    candidate=verify(config)
    size=config["batch_size"]
    if type(size) is not int or not 1<=size<=50:raise ValueError("batch_size must be 1..50")
    specs=config["cohorts"]
    if not isinstance(specs,list) or not specs:raise ValueError("No cohorts selected")
    normalized=[]
    for spec in specs:
        if set(spec)-{"number","papers"} or "number" not in spec:raise ValueError("Invalid cohort scope")
        _,ids=expected_ids(spec["number"]);papers=spec.get("papers")
        if papers is not None and (not isinstance(papers,list) or not papers or not all(isinstance(a,str) for a in papers)
                or len(papers)!=len(set(papers)) or not set(papers)<=set(ids)):
            raise ValueError("Invalid publication selection for cohort")
        normalized.append(dict(number=spec["number"],papers=sorted(papers) if papers is not None else None))
    normalized.sort(key=lambda x:x["number"])
    if len({s["number"] for s in normalized})!=len(normalized):raise ValueError("Duplicate cohort scope")
    archives=no_links(config["archive_root"]);output=no_links(config["output_root"]);scratch=no_links(config["scratch_root"])
    protected=[archives,output,scratch,b2.REPO]
    if any(a.is_relative_to(b) or b.is_relative_to(a) for i,a in enumerate(protected) for b in protected[i+1:]):
        raise ValueError("B2 archive/output/scratch/code paths must not overlap")
    for path in [output,scratch]:
        if any((path/n).exists() for n in ("benchmark.json","campaign.json","definition.json","processed.json")):
            raise ValueError("Foreign A/native campaign cannot be used as B2 workflow root")
    saved=audit.read(config["catalog"])
    if saved.get("format_version")!=1 or not isinstance(saved.get("items"),list):raise ValueError("Unsupported archive catalog")
    items={}
    for item in saved["items"]:
        if item["number"] in items:raise ValueError("Duplicate cohort catalog")
        items[item["number"]]=item
    for spec in normalized:
        if spec["number"] not in items:raise ValueError(f"Missing catalog cohort {spec['number']:04d}")
        archive_item(archives,items[spec["number"]])
    identity=dict(workflow=WORKFLOW,workflow_manifest_sha256=audit.sha(config["workflow_manifest"]),
        parser_manifest_sha256=audit.sha(config["parser_manifest"]),parser_fingerprint=candidate["parser_fingerprint"],
        catalog_sha256=audit.sha(config["catalog"]),archive_root=str(archives),scratch_root=str(scratch),scope=normalized)
    name="b2wf-"+runner.digest(runner.encoded(identity))[:20]
    root=output/name;scoped_scratch=scratch/name
    for p in [root,scoped_scratch]:
        no_links(p)
        if p.exists() and any(x.is_symlink() or getattr(x,"is_junction",lambda:False)() for x in p.rglob("*")):
            raise ValueError("Link inside B2 workflow artifacts")
    return dict(root=root,scratch=scoped_scratch,archives=archives,identity=identity,
                specs=normalized,items=items,candidate=candidate,config=config)


def cohort(ctx,spec,*,existing_only=False):
    number=spec["number"];marker=ctx["root"]/"completed"/f"{number:04d}.json"
    if existing_only and not marker.exists():return None
    corpus,inventory=materialize(ctx,spec,existing_only=existing_only)
    rows=runner.selection(corpus)
    if spec["papers"] is not None:
        if not set(spec["papers"])<=set(inventory["publications"]):raise ValueError("Selected publication missing from archive")
        rows=[r for r in rows if r[0] in spec["papers"]]
    selection=[dict(arxiv_id=a,version=f"v{v}") for a,_,v,_,_ in rows]
    if marker.exists():
        prior=audit.read(marker);processed=b2.protected_path(prior["b2_processed"],ctx["root"])
        if not processed.is_file() or audit.sha(processed)!=prior["b2_processed_sha256"]:
            raise ValueError("Completed B2 checkpoint changed or missing; never reparse it silently")
    result=b2.execute(corpus,ctx["root"]/"results"/f"{number:04d}",ctx["config"]["parser_manifest"],
                      selected_versions=selection,allow_experimental=ctx["config"].get("allow_experimental",False))
    processed=Path(result["campaign"])/"processed.json";receipt=audit.read(processed)
    attempt=audit.read(receipt["attempt_path"])
    value=dict(number=number,scope=spec,input_receipt_sha256=audit.sha(ctx["root"]/"inputs"/f"{number:04d}.json"),
        b2_processed=str(processed),b2_processed_sha256=audit.sha(processed),result=result,
        native_root=attempt["run_root"],native_wall_seconds=attempt["wall_seconds"],
        native_peak_rss_kib_linux=attempt["peak_rss_kib_linux"],
        full_cohort_scope=spec["papers"] is None and not inventory["omitted_ids"],
        archive_publications=inventory["publications"],omitted_ids=inventory["omitted_ids"],
        selected_publications=sorted({r[0] for r in rows}))
    b2.publish(marker,runner.encoded(value))
    if verify(ctx["config"])!=ctx["candidate"]:raise ValueError("B2 runtime changed during cohort")
    return value


def csv_bytes(rows,fields):
    stream=io.StringIO(newline="");writer=csv.DictWriter(stream,fieldnames=fields,extrasaction="ignore")
    writer.writeheader();writer.writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


def inspect_report(path,recipe,summary):
    checksums=audit.read(path/"report_checksums.json")
    marker=audit.read(path/"REPORT_COMPLETE.json")
    if marker!={"report_checksums_sha256":audit.sha(path/"report_checksums.json")}:
        raise ValueError("Report completion marker differs")
    if audit.read(path/"recipe.json")!=recipe or audit.read(path/"benchmark_summary.json")!=summary:
        raise ValueError("Report provenance/scope/summary differs")
    required={"recipe.json","benchmark_summary.json","benchmark_summary.csv","version_results.csv",
        "paper_results.csv","m2_errors.csv","error_statistics.csv","quality.json"}
    required.update(f"data/{n}/part-00000.parquet" for n in runner.TABLE_COLUMNS)
    if set(checksums)!=required:raise ValueError("Report checksum inventory differs")
    expected=required|{"report_checksums.json","REPORT_COMPLETE.json"}
    if summary["dataset_ready"]:expected.add("READY.json")
    actual={p.relative_to(path).as_posix() for p in path.rglob("*") if p.is_file()}
    if actual!=expected:raise ValueError("Unexpected/missing report artifact")
    for name,h in checksums.items():
        if audit.sha(b2.protected_path(path/name,path))!=h:raise ValueError(f"Report checksum mismatch: {name}")
    if summary["dataset_ready"] and audit.read(path/"READY.json")!={"report_complete_sha256":audit.sha(path/"REPORT_COMPLETE.json")}:
        raise ValueError("Dataset READY differs")


def validate_export(path,roots):
    """Rebind even a checksummed report to verified native rows on Resume."""
    import pyarrow.parquet as pq
    for name,schema in audit.arrow_schemas().items():
        target=path/"data"/name/"part-00000.parquet"
        if pq.read_schema(target)!=schema:raise ValueError("Batch export schema differs")
        expected=hashlib.sha256();actual=hashlib.sha256()
        for native in roots:
            for batch in pq.ParquetFile(native/"data"/name/"part-00000.parquet").iter_batches():
                for row in batch.to_pylist():expected.update(runner.encoded(row))
        for batch in pq.ParquetFile(target).iter_batches():
            for row in batch.to_pylist():actual.update(runner.encoded(row))
        if actual.digest()!=expected.digest():raise ValueError("Batch export differs from verified native rows")


def snapshot(ctx,requested,verified,label,stop_reason=None):
    import pyarrow.parquet as pq
    if verify(ctx["config"])!=ctx["candidate"]:raise ValueError("B2 runtime changed before report")
    numbers=[s["number"] for s in requested];done=[verified[n] for n in numbers if n in verified]
    versions=[];papers=[];quality=[];roots=[]
    for row in done:
        receipt=audit.read(row["b2_processed"]);attempt=audit.read(receipt["attempt_path"])
        native=Path(row["native_root"]);roots.append(native)
        q=audit.read(Path(row["result"]["campaign"])/"quality.json")
        quality.extend(dict(cohort=row["number"],**issue) for issue in q["issues"])
        unresolved=set(q["unresolved_publications"]);grouped=defaultdict(list)
        for record in attempt["versions_detail"]:
            r={k:record.get(k) for k in ["arxiv_id","version","status","root","error","error_origin","bibliography_status"]}
            r.update(cohort=row["number"],bibliography_quality="UNRESOLVED" if r["arxiv_id"] in unresolved else "CLEAR")
            r["acceptance_status"]=("RAW_SUCCESS_QUARANTINED" if r["arxiv_id"] in unresolved else
                "AUDIT_AND_QUALITY_GATES_PASSED") if r["status"]=="success" else (
                "EMPTY_NO_TEX" if r["status"]=="empty_no_tex" else "NOT_PARSED")
            versions.append(r);grouped[r["arxiv_id"]].append(r)
        for aid,recs in grouped.items():
            counts=Counter(r["status"] for r in recs)
            papers.append(dict(cohort=row["number"],arxiv_id=aid,versions=len(recs),success=counts["success"],
                gate_accepted_success=sum(r["acceptance_status"]=="AUDIT_AND_QUALITY_GATES_PASSED" for r in recs),
                quarantined_success=sum(r["acceptance_status"]=="RAW_SUCCESS_QUARANTINED" for r in recs),
                parse_error=counts["parse_error"],all_versions_processed=all(r["status"] in {"success","empty_no_tex"} for r in recs),
                any_success=bool(counts["success"]),bibliography_quality="UNRESOLVED" if aid in unresolved else "CLEAR"))
    versions.sort(key=lambda r:(r["cohort"],r["arxiv_id"],r["version"]))
    papers.sort(key=lambda r:(r["cohort"],r["arxiv_id"]))
    statuses=dict(Counter(r["status"] for r in versions));count=len(versions);eligible=statuses.get("success",0)+statuses.get("parse_error",0)
    complete=len(done)==len(requested) and stop_reason is None
    all_ok=all(p["all_versions_processed"] for p in papers)
    summary=dict(workflow=WORKFLOW,parser_fingerprint=ctx["candidate"]["parser_fingerprint"],parser_base_commit=ctx["candidate"]["base_commit"],
        production_release_commit=None,experimental=True,requested_cohorts=numbers,completed_cohorts=[r["number"] for r in done],
        processing_status="COMPLETE" if complete else "PARTIAL",stop_reason=stop_reason,papers=len(papers),versions=count,statuses=statuses,
        raw_success_versions=statuses.get("success",0),
        gate_accepted_success_versions=sum(r["acceptance_status"]=="AUDIT_AND_QUALITY_GATES_PASSED" for r in versions),
        quarantined_success_versions=sum(r["acceptance_status"]=="RAW_SUCCESS_QUARANTINED" for r in versions),
        acceptance_definition="strict native audit plus publication quality CLEAR; not an exhaustive human semantic review",
        success_rate_definition="raw parser success; includes quarantined versions; not accepted recovery",
        parquet_use="working_unfiltered_not_a_certified_release",
        eligible_versions=eligible,success_rate_versions=statuses.get("success",0)/count if count else None,
        success_rate_eligible=statuses.get("success",0)/eligible if eligible else None,
        success_rate_papers=sum(p["all_versions_processed"] for p in papers)/len(papers) if papers else None,
        paper_success_definition="all selected publication versions success or empty_no_tex",
        parse_error_rate=statuses.get("parse_error",0)/count if count else None,
        empty_no_tex_rate=statuses.get("empty_no_tex",0)/count if count else None,
        unresolved_publications=sorted({i["arxiv_id"] for i in quality}),
        coverage_scope="full_cohorts" if all(s["papers"] is None for s in requested) else "explicit_publication_subset_all_versions",
        selected_expected_publications=sum(100 if s["papers"] is None else len(s["papers"]) for s in requested),
        archive_coverage={str(r["number"]):dict(included_publications=len(r["archive_publications"]),
            omitted_ids=r["omitted_ids"],selected_publications=r["selected_publications"]) for r in done},
        dataset_ready=complete and bool(count) and all_ok and not quality and all(r["full_cohort_scope"] for r in done),
        native_wall_seconds=sum(r["native_wall_seconds"] for r in done),
        native_timing_scope="sum of original per-cohort native read/parse/write attempts; excludes archive/audit/report; never a Colab benchmark",
        tables={n:sum(r["result"]["tables"][n] for r in done) for n in runner.TABLE_COLUMNS},
        audits_verified=len(done),checksum_authorities={str(n):ctx["items"][n]["checksum_authority"] for n in numbers})
    recipe=dict(identity=ctx["identity"],requested=requested,
        completed_marker_sha256={str(n):audit.sha(ctx["root"]/"completed"/f"{n:04d}.json") for n in numbers if n in verified},stop_reason=stop_reason)
    key=runner.digest(runner.encoded(recipe))[:20]
    parent=ctx["root"]/"reports"/label;path=parent/("snapshot-"+key)
    if path.exists():
        inspect_report(path,recipe,summary)
        validate_export(path,roots)
        return str(path)
    stage=parent/(".staging-"+uuid.uuid4().hex);stage.mkdir(parents=True)
    schemas=audit.arrow_schemas();table_counts={}
    for name,schema in schemas.items():
        dest=stage/"data"/name/"part-00000.parquet";dest.parent.mkdir(parents=True)
        expected_hash=hashlib.sha256();total=0
        with pq.ParquetWriter(dest,schema,compression="zstd") as writer:
            for root in roots:
                table=pq.read_table(root/"data"/name/"part-00000.parquet")
                if table.schema!=schema:raise ValueError("Native Parquet schema differs")
                writer.write_table(table)
                for r in table.to_pylist():expected_hash.update(runner.encoded(r));total+=1
        if pq.read_schema(dest)!=schema:raise ValueError("Batch Parquet schema differs")
        actual_hash=hashlib.sha256();actual_count=0
        for chunk in pq.ParquetFile(dest).iter_batches():
            for r in chunk.to_pylist():actual_hash.update(runner.encoded(r));actual_count+=1
        if actual_count!=total or actual_hash.digest()!=expected_hash.digest():raise ValueError("Batch export differs from verified native rows")
        table_counts[name]=total
    # Counts are proven by exported rows, not estimated from parser success.
    if summary["tables"]!=table_counts:raise ValueError("Batch table counts differ from audited cohort counts")
    errors=[r for r in versions if r["status"] not in {"success","empty_no_tex"}]
    groups=defaultdict(list)
    for r in errors:groups[(r["status"],(r["error"] or r["status"]).split(":",1)[0])].append(r)
    stats=[dict(status=status,cause=cause,versions=len(v),publications=len({r["arxiv_id"] for r in v}),cohorts=len({r["cohort"] for r in v})) for (status,cause),v in sorted(groups.items())]
    for name,value in [("recipe.json",recipe),("benchmark_summary.json",summary),("quality.json",quality)]:
        (stage/name).write_bytes(runner.encoded(value))
    flat={k:v for k,v in summary.items() if not isinstance(v,(list,dict))}
    (stage/"benchmark_summary.csv").write_bytes(csv_bytes([flat],list(flat)))
    vcols=["cohort","arxiv_id","version","status","root","error","error_origin","bibliography_status","bibliography_quality","acceptance_status"]
    (stage/"version_results.csv").write_bytes(csv_bytes(versions,vcols))
    (stage/"paper_results.csv").write_bytes(csv_bytes(papers,["cohort","arxiv_id","versions","success","gate_accepted_success","quarantined_success","parse_error","all_versions_processed","any_success","bibliography_quality"]))
    (stage/"m2_errors.csv").write_bytes(csv_bytes(errors,vcols))
    (stage/"error_statistics.csv").write_bytes(csv_bytes(stats,["status","cause","versions","publications","cohorts"]))
    checksums={p.relative_to(stage).as_posix():audit.sha(p) for p in stage.rglob("*") if p.is_file()}
    (stage/"report_checksums.json").write_bytes(runner.encoded(checksums))
    (stage/"REPORT_COMPLETE.json").write_bytes(runner.encoded(dict(report_checksums_sha256=audit.sha(stage/"report_checksums.json"))))
    if summary["dataset_ready"]:(stage/"READY.json").write_bytes(runner.encoded(dict(report_complete_sha256=audit.sha(stage/"REPORT_COMPLETE.json"))))
    inspect_report(stage,recipe,summary)
    if verify(ctx["config"])!=ctx["candidate"]:raise ValueError("B2 runtime changed before report publication")
    stage.rename(path)
    return str(path)


def operate(config,action):
    if action not in {"plan","run","report"}:raise ValueError("Unknown B2 workflow action")
    ctx=context(config);specs=ctx["specs"]
    if action=="plan":return dict(campaign=str(ctx["root"]),cohorts=[s["number"] for s in specs],
        parser_fingerprint=ctx["candidate"]["parser_fingerprint"],scope=specs,writes=False)
    root=ctx["root"];root.mkdir(parents=True,exist_ok=True);verified={};reports=[]
    with b2.writer(root):
        b2.publish(root/"workflow_identity.json",runner.encoded(ctx["identity"]))
        b2.publish(root/"parser_manifest.json",Path(config["parser_manifest"]).read_bytes())
        b2.publish(root/"workflow_manifest.json",Path(config["workflow_manifest"]).read_bytes())
        b2.publish(root/"archive_catalog.json",Path(config["catalog"]).read_bytes())
        batch=None
        try:
            for offset in range(0,len(specs),config["batch_size"]):
                batch=specs[offset:offset+config["batch_size"]]
                for spec in batch:
                    result=cohort(ctx,spec,existing_only=action=="report")
                    if result is not None:verified[spec["number"]]=result
                label="batch-"+"-".join(f"{s['number']:04d}" for s in batch)
                reports.append(snapshot(ctx,batch,verified,label))
            aggregate=snapshot(ctx,specs,verified,"aggregate")
            return dict(campaign=str(root),completed_cohorts=sorted(verified),batch_reports=reports,aggregate_report=aggregate)
        except BaseException as exc:
            # Only verified cohort markers enter partial reports; never synthesize a row.
            try:
                if batch is not None:reports.append(snapshot(ctx,batch,verified,"partial-batch",type(exc).__name__+": "+str(exc)))
                partial=snapshot(ctx,specs,verified,"aggregate",type(exc).__name__+": "+str(exc))
            except Exception as report_exc:partial="Partial report failed: "+str(report_exc)
            b2.publish(root/"events"/(uuid.uuid4().hex+".json"),runner.encoded(dict(error_type=type(exc).__name__,error=str(exc),partial_report=partial)))
            raise


def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest="action",required=True)
    c=sub.add_parser("catalog");c.add_argument("--archive-root",required=True);c.add_argument("--cohorts",type=int,nargs="+",required=True);c.add_argument("--output",required=True)
    f=sub.add_parser("freeze");f.add_argument("--parser-manifest",required=True);f.add_argument("--output",required=True)
    for name in ("plan","run","report"):
        q=sub.add_parser(name);q.add_argument("--config",required=True)
    args=p.parse_args()
    if args.action=="catalog":result=catalog(args.archive_root,args.cohorts,args.output)
    elif args.action=="freeze":result=freeze(args.output,args.parser_manifest)
    else:result=operate(audit.read(args.config),args.action)
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=="__main__":main()
