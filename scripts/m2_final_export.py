"""Archive -> native M2 -> durable receipts -> streaming three-table consolidation.
Parser and published profiles stay unchanged. Completion is not semantic acceptance.
"""
from __future__ import annotations
import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import sqlite3
import shutil
import subprocess
import sys
import tempfile
import tarfile
import threading
import time
import traceback
import uuid
from scripts import m2_b2_release as b2, m2_b2_audit as audit
from scripts import m2_b2_workflow as archive
from src.m2 import runner

SELF = "scripts/m2_final_export.py"
WORKFLOW = "m2-final-native-external-bbl-v2"
SEQUENTIAL_WORKFLOW = "m2-final-native-sequential-v3"
BBL_MAX_FILES = 100000
BBL_MAX_FILE_BYTES = 32 * 1024**2
BBL_MAX_TOTAL_BYTES = 2 * 1024**3
HELPERS = sorted({*b2.HELPERS, archive.SELF})
TOLERANT_POLICY = "adr-003-v1"


def parser_sha():
    """Commit of the parser runtime checkout. The notebook pins it at freeze; verify() rebinds it."""
    return b2.git_head(b2.REPO)


def parser_fp():
    return runner.parser_fingerprint()


def tolerant_policy(profile):
    """ADR-003 policy recorded in a profile, or None for the strict contract."""
    return TOLERANT_POLICY if profile.get("tolerant") is True else None
TABLES = tuple(runner.TABLE_COLUMNS)


def git(repo, *args):
    return subprocess.check_output(["git", "-c", "safe.directory="+Path(repo).as_posix(), "-C", str(repo), *args])


def committed(repo, commit, files):
    # One ls-tree transaction; verify actual SHA-256 and exact Git blob bytes.
    listing=git(repo,"ls-tree","-rz",commit,"--",*files)
    blobs={row.split(b"\t",1)[1].decode():row.split(b"\t",1)[0].split()[2].decode()
           for row in listing.split(b"\0") if row}
    for name,checksum in files.items():
        data=(Path(repo)/name).read_bytes()
        blob=hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()
        if hashlib.sha256(data).hexdigest()!=checksum or blobs.get(name)!=blob:
            raise ValueError(f"Bytes not at immutable commit: {name}")


def runtime_files(manifest):
    return {**manifest["source_files"], **b2.inventory(b2.REPO, HELPERS),
            "requirements-m2.txt": audit.sha(b2.REPO/"requirements-m2.txt"),
            archive.RANGES: audit.sha(b2.REPO/archive.RANGES)}


def freeze(directory, tools_commit=None, *, local_development=False, sequential=False,
           expected_parser_sha=None, expected_parser_fingerprint=None, tolerant=False):
    """Freeze the runtime identity. A release pins the parser commit and fingerprint
    (notebook PARSER_SHA/PARSER_FINGERPRINT); local development takes the checkout as is."""
    root = archive.no_links(directory)
    if root.is_relative_to(b2.REPO):raise ValueError("Profile must be outside runtime repository")
    if type(tolerant) is not bool:raise ValueError("tolerant must be a boolean")
    head, fingerprint = parser_sha(), parser_fp()
    if local_development:
        pins_ok = expected_parser_sha in (None, head) and expected_parser_fingerprint in (None, fingerprint)
    else:
        pins_ok = (re.fullmatch(r"[0-9a-f]{40}", expected_parser_sha or "") is not None
                   and expected_parser_sha == head and expected_parser_fingerprint == fingerprint)
    if not pins_ok:
        raise ValueError("Wrong parser runtime SHA/fingerprint")
    value = b2.freeze(b2.REPO, root/"parser.json")
    files = runtime_files(value)
    committed(b2.REPO, parser_sha(), files)
    tools = Path(__file__).resolve().parents[1]
    helper_hash = audit.sha(Path(__file__))
    if local_development:
        if tools_commit is not None:raise ValueError("Development cannot claim release commit")
    else:
        if not re.fullmatch(r"[0-9a-f]{40}", tools_commit or ""):
            raise ValueError("Pin full TOOLS_SHA after reviewed publication")
        if b2.git_head(tools)!=tools_commit or git(tools,"status","--porcelain").strip():
            raise ValueError("Tools checkout must be clean at TOOLS_SHA")
        committed(tools, tools_commit, {SELF:helper_hash})
    profile = dict(workflow=SEQUENTIAL_WORKFLOW if sequential else WORKFLOW, parser_sha=parser_sha(), parser_fingerprint=parser_fp(),
        runtime_files=files, parser_manifest_sha256=audit.sha(root/"parser.json"),
        helper_sha256=helper_hash, tools_commit=tools_commit,
        identity_kind="LOCAL_DEVELOPMENT" if local_development else "IMMUTABLE_TOOLS_CHECKOUT",
        bibliography_policy=b2.POLICY, production_release=False, tolerant=tolerant)
    b2.publish(root/"workflow.json", runner.encoded(profile))
    return profile


def verify(config):
    profile_path = Path(config["profile_dir"])/"workflow.json"
    p = audit.read(profile_path)
    m = b2.verify(profile_path.with_name("parser.json"), allow_experimental=True)
    if (p["workflow"] not in {WORKFLOW,SEQUENTIAL_WORKFLOW}
        or p["workflow"]!=config.get("workflow",WORKFLOW) or p["parser_sha"]!=parser_sha() or p["parser_fingerprint"]!=parser_fp()
        or runner.parser_fingerprint()!=parser_fp() or m["base_commit"]!=parser_sha()
        or p["helper_sha256"]!=audit.sha(Path(__file__))
        or p["parser_manifest_sha256"]!=audit.sha(profile_path.with_name("parser.json"))
        or p["bibliography_policy"]!=b2.POLICY or p["production_release"] is not False
        or type(p.get("tolerant",False)) is not bool):
        raise ValueError("Workflow/parser/helper profile identity mismatch")
    files = runtime_files(m)
    if files!=p["runtime_files"]:raise ValueError("Runtime inventory mismatch")
    committed(b2.REPO,parser_sha(),files)
    if p["identity_kind"]=="LOCAL_DEVELOPMENT":
        if config.get("allow_local_development") is not True or p["tools_commit"] is not None:
            raise ValueError("Development workflow requires explicit local opt-in")
    elif p["identity_kind"]=="IMMUTABLE_TOOLS_CHECKOUT":
        tools = Path(__file__).resolve().parents[1]
        if b2.git_head(tools)!=p["tools_commit"] or git(tools,"status","--porcelain").strip():
            raise ValueError("Tools checkout identity differs")
        committed(tools,p["tools_commit"],{SELF:p["helper_sha256"]})
    else:raise ValueError("Unknown tools identity")
    return p


def member_assignment(config):
    """Shared mode is explicit; legacy local fixture campaigns keep their identity."""
    if "member_slot" not in config:
        if config.get("shared_output_root"):raise ValueError("Shared output requires MEMBER_SLOT")
        return None
    slot=config["member_slot"]
    if type(slot) is not int or not 1<=slot<=4:raise ValueError("MEMBER_SLOT must be 1..4")
    start=1+50*(slot-1);end=start+49
    owner,_=archive.expected_ids(start)
    if config.get("student_id")!=owner or (config.get("start_cohort"),config.get("end_cohort"))!=(start,end):
        raise ValueError("MSSV/member slot/assigned 50-cohort range mismatch")
    if Path(config.get("shared_output_root","")).resolve()!=Path(config["output_root"]).resolve():
        raise ValueError("Shared output root differs from output_root")
    return dict(member_slot=slot,student_id=owner,start_cohort=start,end_cohort=end)


def bbl_input(root,number,*,destination=None):
    """Streaming archive verification; native receives only bounded verified files."""
    from pathlib import PurePosixPath
    name=f"cohort_{number:04d}_bbl_artifacts"
    paths=[root/(name+x) for x in (".tar.gz",".manifest.json",".tar.gz.sha256")]
    if not any(p.exists() or p.is_symlink() for p in paths):return None
    if any(not p.is_file() or p.is_symlink() for p in paths):raise ValueError(f"Incomplete/unsafe BBL triplet: {paths}")
    if paths[1].stat().st_size>BBL_MAX_FILE_BYTES or paths[2].stat().st_size>4096:raise ValueError("BBL sidecar budget exceeded")
    manifest=audit.read(paths[1]);files=manifest.get("files");checksum=audit.sha(paths[0])
    parts=paths[2].read_text(encoding="utf-8-sig").strip().split()
    if (parts!=[checksum,paths[0].name] and parts!=[checksum,"*"+paths[0].name]):raise ValueError("BBL archive checksum mismatch")
    if (manifest.get("cohort_number")!=number or manifest.get("archive_filename")!=paths[0].name
        or manifest.get("archive_sha256")!=checksum or not isinstance(files,dict)
        or manifest.get("file_count")!=len(files) or len(files)>BBL_MAX_FILES
        or any(not isinstance(h,str) or not re.fullmatch(r"[0-9a-f]{64}",h) for h in files.values())):
        raise ValueError("BBL manifest cohort/name/file hash mismatch")
    found={};total=0;members=0
    with tarfile.open(paths[0],"r|gz") as stream:
        for member in stream:
            members+=1
            if members>BBL_MAX_FILES*2:raise ValueError("BBL member budget exceeded")
            rel=PurePosixPath(member.name)
            if (not rel.parts or rel.is_absolute() or "\\" in member.name or ":" in member.name or "\x00" in member.name
                or any(x in {".",".."} or x.startswith(".") for x in rel.parts)
                or rel.as_posix()!=member.name.rstrip("/")):
                raise ValueError("Unsafe BBL path: "+member.name)
            if member.isdir():continue
            total+=member.size
            if (not member.isfile() or member.name in found or member.name not in files or member.size<0
                or member.size>BBL_MAX_FILE_BYTES or total>BBL_MAX_TOTAL_BYTES):raise ValueError("BBL link/duplicate/member/size budget invalid")
            source=stream.extractfile(member)
            if source is None:raise ValueError("Unreadable BBL member")
            target=None
            if destination is not None:
                target=archive.safe(destination,member.name);target.parent.mkdir(parents=True,exist_ok=True)
                if shutil.disk_usage(target.parent).free<member.size+100*1024**2:raise ValueError("Insufficient BBL scratch disk")
                target=target.open("xb")
            h=hashlib.sha256();size=0
            try:
                with source:
                    while chunk:=source.read(1024**2):
                        h.update(chunk);size+=len(chunk)
                        if target:target.write(chunk)
            finally:
                if target:target.close()
            if size!=member.size or h.hexdigest()!=files[member.name]:raise ValueError("BBL member checksum mismatch")
            found[member.name]=h.hexdigest()
    if found!=files or audit.sha(paths[0])!=checksum:raise ValueError("BBL inventory/input changed")
    return dict(number=number,archive=paths[0].name,sha256=checksum,
        sidecars={p.name:audit.sha(p) for p in paths[1:]},files=files,
        artifact_fingerprint=hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest(),
        status="VERIFIED_PENDING_NATIVE",consumed=False,
        verification_scope="archive/file hashes and bounded safe extraction; ownership checked against source before native run")


def verify_staged(root,identity):
    root=archive.no_links(root);files={};total=0
    for path in root.rglob("*"):
        archive.no_links(path)
        if not path.is_file():continue
        total+=path.stat().st_size
        if len(files)>=BBL_MAX_FILES or path.stat().st_size>BBL_MAX_FILE_BYTES or total>BBL_MAX_TOTAL_BYTES:
            raise ValueError("Staged BBL size budget exceeded")
        files[path.relative_to(root).as_posix()]=audit.sha(path)
    fingerprint=hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()
    if files!=identity["files"] or fingerprint!=identity["artifact_fingerprint"]:raise ValueError("Staged BBL identity mismatch")


def artifact_bindings(rows,root):
    from src.m2.artifacts import verified_bbl_artifacts
    bindings={}
    for aid,owner,version,paper,record in rows:
        # A no-TeX version has no compilation path to bind an external BBL to; its
        # retained corpus .bbl is checksum-verified and read by the runner instead.
        if record.get("status")=="no_tex_source":continue
        policy=record.get("bbl_policy")
        if policy is None:continue  # Absent/null is no external evidence, not an invalid publication.
        if not isinstance(policy,dict):raise ValueError(f"Malformed bbl_policy for {aid}v{version}: expected object or null")
        if not policy.get("index_path"):continue
        candidates=verified_bbl_artifacts(paper/f"v{version}",aid,version,artifact_root=root)
        bindings[f"{aid}v{version}"]={p.relative_to(root).as_posix():info["sha256"] for p,info in candidates.items()}
    return bindings


def external_usage(records,identity,bindings):
    versions=[];used=set()
    for record in records:
        key=f"{record['arxiv_id']}v{record['version']}";candidates=bindings.get(key,{})
        labels={entry.get("source_file") for entry in record.get("bibliography_evidence",[])
            if entry.get("source_file") in candidates and entry.get("source_provenance",{}).get("sha256")==candidates[entry["source_file"]]}
        note=record.get("bbl_conversion_note",{})
        if (note.get("source_layout")=="artifact" and note.get("entries",0)>0
            and note.get("bbl_path") in candidates and note.get("bbl_sha256")==candidates[note["bbl_path"]]):labels.add(note["bbl_path"])
        consumed=sorted(set(candidates)&labels) if record["status"] in {"success","bibliography_only","bbl_fallback"} and record.get("bibliography_evidence") else []
        used.update(consumed)
        versions.append(dict(arxiv_id=record["arxiv_id"],version=record["version"],artifacts=candidates,
            consumed_files=consumed,status="CONSUMED" if consumed else "UNUSED_OR_REJECTED",
            native_status=record["status"],error=record.get("error")))
    return dict(identity=identity,bindings=bindings,versions=versions,consumed_files=sorted(used),
        unused_files=sorted(set(identity["files"])-used),
        status="CONSUMED" if used else "VERIFIED_UNUSED_OR_REJECTED")


# Candidate adapter: same strict native/quality checks, explicit artifact identity.
def execute_external(corpus,output,manifest_path,*,artifact_root,artifact_identity,selected_versions=None,allow_experimental=False,
                     tolerant=False):
    m=b2.verify(manifest_path,allow_experimental=allow_experimental)
    corpus=Path(corpus).resolve();output_raw=Path(output);output=output_raw.resolve()
    if any(output.is_relative_to(p) or p.is_relative_to(output) for p in [corpus,b2.REPO]):
        raise ValueError("B2 output must not overlap corpus/code")
    if any(p.is_symlink() for p in [output_raw,*output_raw.parents]):raise ValueError("B2 output uses symlink")
    # A legacy/foreign campaign is never an output parent for this workflow.
    if any((output/n).exists() for n in ("benchmark.json","campaign.json","definition.json","processed.json")):
        raise ValueError("Refusing foreign/native/legacy campaign as B2 output parent")
    rows=runner.selection(corpus,selected_versions=selected_versions)
    if not rows:raise ValueError("B2 selection is empty")
    input_hash,_=runner.source_fingerprint(corpus)
    verify_staged(artifact_root,artifact_identity)
    bindings=artifact_bindings(rows,artifact_root)
    key=dict(workflow="m2-external-bbl-adapter-v1",manifest_sha256=audit.sha(manifest_path),
        parser_fingerprint=m["parser_fingerprint"],input_fingerprint=input_hash,corpus=str(corpus),
        selection=[[a,owner,v] for a,owner,v,_,_ in rows],parse_timeout_seconds=300,external_bbl_identity=artifact_identity,
        bbl_artifacts_fingerprint=artifact_identity["artifact_fingerprint"])
    if tolerant:key["unverified_constructs_policy"]=TOLERANT_POLICY
    root=output/("b2-"+runner.digest(runner.encoded(key))[:20])
    if root.exists() and any(p.is_symlink() for p in [root,*root.rglob("*")]):raise ValueError("Symlink inside B2 campaign")
    root.mkdir(parents=True,exist_ok=True)
    with b2.writer(root):
        b2.publish(root/"b2_identity.json",runner.encoded(key))
        marker_path=root/"processed.json"
        marker=audit.read(marker_path) if marker_path.exists() else None
        if marker:
            if marker.get("identity")!=key:raise ValueError("B2 checkpoint identity differs")
            for name,h in marker["checksums"].items():
                if audit.sha(b2.protected_path(root/name,root))!=h:raise ValueError(f"B2 evidence checksum mismatch: {name}")
            attempt_path=b2.protected_path(marker["attempt_path"],root)
            attempt=audit.read(attempt_path)
        else:
            attempt=json.loads(runner.encoded(runner.run(corpus,root/"native",selected_versions=selected_versions,bbl_artifacts=artifact_root,
                                                           tolerant=tolerant)))
            attempts=sorted((Path(attempt["run_root"])/"attempts").glob("*.json"))
            attempt_path=next(p for p in attempts if audit.read(p)==attempt)
        run_root=b2.protected_path(attempt["run_root"],root)
        if Path(attempt["publication_root"]).resolve()!=run_root:raise ValueError("Partial/foreign publication cannot be certified")
        definition=audit.read(run_root/"definition.json")
        if definition!={k:key[k] for k in ("input_fingerprint","parser_fingerprint","selection","parse_timeout_seconds","bbl_artifacts_fingerprint","unverified_constructs_policy") if k in key}:
            raise ValueError("B2 native definition differs from campaign")
        checked=b2.audit_native(attempt,rows,manifest_path,allow_experimental=allow_experimental)
        payloads=[audit.read(run_root/"papers"/d.name/"result.json")["payload"] for d in sorted({r[3] for r in rows})]
        quality=b2.bibliography_policy(payloads,source_versions={(a,v):directory/f"v{v}" for a,_,v,directory,_ in rows},
            artifact_root=artifact_root)
        verify_staged(artifact_root,artifact_identity)
        if runner.source_fingerprint(corpus)[0]!=input_hash:raise ValueError("B2 input changed during qualification")
        result=dict(campaign=str(root),native_verified=True,parser_fingerprint=m["parser_fingerprint"],
            quality_status=quality["status"],uncertified_success_versions=quality["uncertified_success_versions"],
            raw_success_versions=quality["native_success_versions"],
            gate_accepted_success_versions=quality["native_success_versions"]-quality["uncertified_success_versions"],
            release_ready=quality["status"]=="CLEAR" and checked["all_versions_parsed"],
            statuses=checked["statuses"],tables=checked["tables"],experimental=True)
        b2.publish(root/"quality.json",runner.encoded(quality))
        usage=external_usage(attempt["versions_detail"],artifact_identity,bindings)
        b2.publish(root/"external_bbl_usage.json",runner.encoded(usage))
        evidence=[root/"external_bbl_usage.json",root/"b2_identity.json",root/"quality.json",attempt_path,run_root/"definition.json",run_root/"output_checksums.json"]
        evidence+=[run_root/"papers"/d.name/"result.json" for d in sorted({r[3] for r in rows})]
        evidence+=[run_root/"data"/t/"part-00000.parquet" for t in runner.TABLE_COLUMNS]
        receipt=dict(identity=key,attempt_path=str(attempt_path),result=result,
            checksums={str(b2.protected_path(p,root).relative_to(root)).replace("\\","/"):audit.sha(p) for p in evidence})
        if marker and marker!=receipt:raise ValueError("B2 completion receipt differs after re-audit")
        # This means processing/audit finished, not that every version is successful.
        b2.publish(marker_path,runner.encoded(receipt))
        if result["release_ready"]:
            b2.publish(root/"READY.json",runner.encoded(dict(processed_sha256=audit.sha(marker_path),experimental=True)))
        elif (root/"READY.json").exists():raise ValueError("Unsafe READY marker for uncertified B2 output")
        return result


def context(config, *, inputs=True, smoke=False):
    profile = verify(config)
    member=member_assignment(config)
    start,end=config["start_cohort"],config["end_cohort"]
    if not (type(start) is int and type(end) is int and 1<=start<=end<=200):
        raise ValueError("Cohort range must be contiguous within 1..200")
    if not re.fullmatch(r"[A-Za-z0-9_-]+",config.get("student_id","")):raise ValueError("Invalid STUDENT_ID")
    roots=[Path(s).resolve() for s in config["input_roots"]]
    if not roots or len(set(roots))!=len(roots):raise ValueError("Input roots must be distinct archive folders")
    output,scratch=(archive.no_links(config[n]) for n in ("output_root","scratch_root"))
    protected=[b2.REPO.resolve(),Path(__file__).resolve().parents[1],*roots,Path(config["profile_dir"]).resolve()]
    if output==scratch or output.is_relative_to(scratch) or scratch.is_relative_to(output):raise ValueError("Scratch/output overlap")
    own_profiles=output/config["student_id"]/"profiles"
    profile_path=Path(config["profile_dir"]).resolve()
    if any((x.is_relative_to(r) or r.is_relative_to(x))
        and not(member and x==output and r==profile_path and r.is_relative_to(own_profiles))
        for x in (output,scratch) for r in protected):
        raise ValueError("Output/scratch overlaps code/profile/input")
    items={};bbl=[]
    member_base=output/config["student_id"]
    campaign_base=member_base/"checkpoints" if member else member_base
    if inputs:
        for root in roots:
            if not root.is_dir():raise ValueError(f"Input directory missing: {root}")
        for n in range(start,end+1):
            name=f"cohort_{n:04d}_corpus"
            ext=(".tar.gz",".manifest.json",".tar.gz.sha256")
            candidates=[r for r in roots if any((r/(name+x)).exists() for x in ext)]
            if len(candidates)!=1:raise ValueError(f"Missing or duplicate cohort triplet {name}: {candidates}")
            root=candidates[0];paths=[root/(name+x) for x in ext]
            missing=[str(f) for f in paths if not f.is_file()]
            if missing:raise ValueError(f"Incomplete triplet: {missing}")
            item=dict(number=n,archive=paths[0].name,sha256=audit.sha(paths[0]),
                sidecars={f.name:audit.sha(f) for f in paths[1:]},checksum_authority="M1_triplet")
            archive.archive_item(root,item);items[n]=(root,item)
            bbl_roots=[r for r in roots if any(((r/(f"cohort_{n:04d}_bbl_artifacts"+x)).exists() or (r/(f"cohort_{n:04d}_bbl_artifacts"+x)).is_symlink())
                for x in (".tar.gz",".manifest.json",".tar.gz.sha256"))]
            if len(bbl_roots)>1:raise ValueError("Duplicate BBL triplet")
            if bbl_roots:
                diagnostic=bbl_input(bbl_roots[0],n)
                if diagnostic:bbl.append(diagnostic)
        definition=dict(workflow=profile["workflow"],profile_sha256=audit.sha(Path(config["profile_dir"])/"workflow.json"),
            parser_sha=parser_sha(),parser_fingerprint=parser_fp(),student_id=config["student_id"],
            start_cohort=start,end_cohort=end,scope="smoke" if smoke else "full",
            archives=[item for _,item in items.values()],parse_timeout_seconds=300)
        if member:definition["member_assignment"]=member
        if bbl:definition["external_bbl_diagnostics"]=bbl
        campaign=campaign_base/("native-"+runner.digest(runner.encoded(definition))[:20])
        if config.get("campaign") and Path(config["campaign"]).resolve()!=campaign:
            raise ValueError("Configured campaign differs from input identity")
    else:
        campaign=archive.no_links(config["campaign"])
        if campaign.parent!=campaign_base:raise ValueError("Campaign outside assigned output")
        definition=audit.read(campaign/"definition.json")
        expected=dict(workflow=profile["workflow"],profile_sha256=audit.sha(Path(config["profile_dir"])/"workflow.json"),
            parser_sha=parser_sha(),parser_fingerprint=parser_fp(),student_id=config["student_id"],
            start_cohort=start,end_cohort=end,scope="full",parse_timeout_seconds=300)
        if member:expected["member_assignment"]=member
        if any(definition.get(k)!=v for k,v in expected.items()):raise ValueError("Campaign parser/scope/profile identity mismatch")
        if (campaign.name!="native-"+runner.digest(runner.encoded(definition))[:20]
            or [x["number"] for x in definition["archives"]]!=list(range(start,end+1))):
            raise ValueError("Campaign archive identity/coverage mismatch")
    archive.no_links(campaign)
    if campaign.exists() and any(p.is_symlink() or getattr(p,"is_junction",lambda:False)() for p in campaign.rglob("*")):
        raise ValueError("Links inside campaign")
    return dict(config=config,root=campaign,scratch=scratch/campaign.name,definition=definition,items=items,profile=profile,member=member)


def sequential_campaign(ctx):
    """Exact definition only: never newest, migrated, or renamed checkpoints."""
    root=ctx["root"];definition=ctx["definition"];selected=ctx["config"].get("campaign")
    planned=ctx["config"].get("planned_campaign")
    if planned and Path(planned).resolve()!=root:raise ValueError("Source/profile differs from the verified Plan campaign")
    matches=[]
    if root.parent.exists():
        archive.no_links(root.parent)
        for path in sorted(root.parent.glob("native-*")):
            archive.no_links(path)
            if not path.is_dir():continue
            file=path/"definition.json"
            if not file.is_file():
                raise ValueError(f"Campaign missing definition; preserve and review: {path}")
            archive.no_links(file)
            existing=audit.read(file)
            if existing==definition:matches.append(path)
    if not selected and len(matches)>1:
        raise ValueError(f"Ambiguous matching campaigns; select explicitly: {[str(p) for p in matches]}")
    if not selected and matches and matches[0]!=root:
        raise ValueError(f"Matching campaign has noncanonical path; preserve and review: {matches[0]}")
    if selected and not (root/"definition.json").is_file():
        raise ValueError(f"Explicit campaign does not exist or lacks definition: {root}")
    if root.exists():
        if audit.read(root/"definition.json")!=definition:raise ValueError("Campaign definition mismatch")
        lock=root/".b2-writer.lock"
        if lock.exists() or lock.is_symlink():raise ValueError(f"B2 writer lock exists; preserve and review: {lock}")
        expected={f"{n:04d}.json" for n in ctx["items"]}
        for directory in ("completed","inputs"):
            for file in (root/directory).glob("*.json"):
                if file.name not in expected:raise ValueError(f"Receipt outside requested range: {file}")
                n=int(file.stem)
                if directory=="completed":inspect_cohort(ctx,n)
                else:
                    item=ctx["items"][n][1]
                    if audit.read(file).get("archive")!=item:raise ValueError(f"Input receipt identity differs: {file}")
    return root.exists()


def progress(ctx,number,status):
    # Call only after native audit + durable completion + cohort report publish.
    if ctx["profile"]["workflow"]==SEQUENTIAL_WORKFLOW:
        print(f"Cohort {number:04d}: {status}",file=sys.stderr,flush=True)


def failure_event(ctx,number,exc):
    event=ctx["root"]/"events"/uuid.uuid4().hex
    b2.publish(event/"traceback.txt",traceback.format_exc().encode("utf8"))
    b2.publish(event/"error.json",runner.encoded(dict(cohort=number,exception_type=type(exc).__name__,
        message=str(exc),parser_sha=parser_sha(),parser_fingerprint=parser_fp(),
        definition_sha256=runner.digest(runner.encoded(ctx["definition"])),
        recorded_at=datetime.now(timezone.utc).isoformat())))
    if ctx["profile"]["workflow"]==SEQUENTIAL_WORKFLOW:
        print(f"Cohort {number:04d}: ERROR ({type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else 'interrupted'})",file=sys.stderr,flush=True)
        print(f"Chi tiết: {event/'traceback.txt'}",file=sys.stderr,flush=True)


class Resources:
    """0.1s sampled summed RSS of this process and children; shared pages can overlap."""
    def __enter__(self):
        import psutil
        self.process=psutil.Process();self.peak=0;self.started=time.perf_counter();self.stop=threading.Event()
        self.thread=threading.Thread(target=self.sample,daemon=True);self.thread.start()
        return self

    def sample(self):
        import psutil
        while not self.stop.is_set():
            total=0
            try:processes=[self.process,*self.process.children(recursive=True)]
            except psutil.Error:processes=[self.process]
            for p in processes:
                try:total+=p.memory_info().rss
                except psutil.Error:pass
            self.peak=max(self.peak,total);self.stop.wait(.1)

    def __exit__(self,*exc):
        self.stop.set();self.thread.join();self.seconds=time.perf_counter()-self.started

    def value(self):
        import psutil,pyarrow
        return dict(wall_seconds=self.seconds,peak_rss_bytes=self.peak,
            measurement_scope="cohort extract/restore + native read/parse/write + audit/quality; excludes setup/plan/final aggregation",
            ram_scope="0.1s sampled sum RSS helper and recursive children; shared pages may double count; not machine peak",
            environment=dict(measurement_environment=runner.measurement_environment(),python=platform.python_version(),platform=platform.platform(),pyarrow=pyarrow.__version__,psutil=psutil.__version__),
            recorded_at=datetime.now(timezone.utc).isoformat())


def cohort_run(ctx,number):
    marker=ctx["root"]/"completed"/f"{number:04d}.json"
    if marker.exists():return inspect_cohort(ctx,number)
    source,item=ctx["items"][number]
    mat=dict(root=ctx["root"],scratch=ctx["scratch"],items={number:item},archives=source)
    with Resources() as measurement:
        corpus,evidence=archive.materialize(mat,dict(number=number))
        rows=runner.selection(corpus);selected=None
        if ctx["definition"]["scope"]=="smoke":
            selected=[dict(arxiv_id=a,version=f"v{v}") for a,_,v,_,_ in rows if a==rows[0][0]]
        external=next((x for x in ctx["definition"].get("external_bbl_diagnostics",[]) if x["number"]==number),None)
        if external:
            bbl_root=next(r for r in map(Path,ctx["config"]["input_roots"]) if (r/external["archive"]).is_file())
            with tempfile.TemporaryDirectory(prefix="m2-external-verified-") as temporary:
                staged=Path(temporary)/"artifacts";staged.mkdir()
                if bbl_input(bbl_root,number,destination=staged)!=external:raise ValueError("BBL changed after Plan")
                result=execute_external(corpus,ctx["root"]/"results"/f"{number:04d}",
                    Path(ctx["config"]["profile_dir"])/"parser.json",artifact_root=staged,artifact_identity=external,
                    selected_versions=selected,allow_experimental=True,tolerant=ctx["profile"].get("tolerant") is True)
        else:
            result=b2.execute(corpus,ctx["root"]/"results"/f"{number:04d}",
                Path(ctx["config"]["profile_dir"])/"parser.json",selected_versions=selected,allow_experimental=True,
                tolerant=ctx["profile"].get("tolerant") is True)
        processed=Path(result["campaign"])/"processed.json";proc=audit.read(processed);attempt=audit.read(proc["attempt_path"])
        chosen=runner.selection(corpus,selected_versions=selected)
        selection=[[a,owner,v] for a,owner,v,_,_ in chosen]
    perf=ctx["root"]/"metrics"/f"{number:04d}.json"
    if not perf.exists():
        data=measurement.value()
        data.update(native_cached_papers=attempt["cached_papers"],native_wall_seconds=attempt["wall_seconds"],
            native_dedup=attempt["dedup"],output_bytes=attempt["output_bytes"],cold_end_to_end_claim=False)
        b2.publish(perf,runner.encoded(data))
    record=dict(number=number,definition_sha256=runner.digest(runner.encoded(ctx["definition"])),
        archive=item,input_evidence=evidence,selection=selection,
        processed=b2.protected_path(processed,ctx["root"]).relative_to(ctx["root"]).as_posix(),processed_sha256=audit.sha(processed),
        metrics=perf.relative_to(ctx["root"]).as_posix(),metrics_sha256=audit.sha(perf))
    b2.publish(marker,runner.encoded(record))
    return inspect_cohort(ctx,number)


def inspect_cohort(ctx,number):
    """Re-audit durable native evidence per publication, without requiring old scratch."""
    import pyarrow.parquet as pq
    root=ctx["root"];c=audit.read(root/"completed"/f"{number:04d}.json")
    item=next(x for x in ctx["definition"]["archives"] if x["number"]==number)
    if (c["number"]!=number or c["archive"]!=item
        or c["definition_sha256"]!=runner.digest(runner.encoded(ctx["definition"]))):
        raise ValueError("Completion marker identity differs")
    if audit.read(root/"inputs"/f"{number:04d}.json")!=dict(archive=item,**c["input_evidence"]):
        raise ValueError("Extracted source receipt differs from completion evidence")
    for path_key,checksum in (("processed","processed_sha256"),("metrics","metrics_sha256")):
        if audit.sha(b2.protected_path(root/c[path_key],root))!=c[checksum]:raise ValueError("Completion checksum mismatch")
    processed=b2.protected_path(root/c["processed"],root);proc=audit.read(processed);native_root=processed.parent
    for name,h in proc["checksums"].items():
        if audit.sha(b2.protected_path(native_root/name,native_root))!=h:raise ValueError(f"Native receipt checksum mismatch: {name}")
    attempt=audit.read(b2.protected_path(proc["attempt_path"],native_root))
    run=b2.protected_path(attempt["run_root"],native_root);key=proc["identity"];nd=audit.read(run/"definition.json")
    if (key["parser_fingerprint"]!=parser_fp() or key["manifest_sha256"]!=ctx["profile"]["parser_manifest_sha256"]
        or key["input_fingerprint"]!=c["input_evidence"]["input_fingerprint"] or key["selection"]!=c["selection"]
        or nd["selection"]!=c["selection"] or nd["parser_fingerprint"]!=parser_fp()
        or nd["input_fingerprint"]!=key["input_fingerprint"] or attempt["provenance"]["git_commit"]!=parser_sha()
        or attempt["provenance"]["parser_fingerprint"]!=parser_fp()
        or attempt["provenance"]["input_fingerprint"]!=key["input_fingerprint"]
        or attempt["retryable"] or Path(attempt["publication_root"])!=run
        or key.get("unverified_constructs_policy")!=tolerant_policy(ctx["profile"])
        or nd.get("unverified_constructs_policy")!=tolerant_policy(ctx["profile"])):
        raise ValueError("Native selection/provenance mismatch")
    external=next((x for x in ctx["definition"].get("external_bbl_diagnostics",[]) if x["number"]==number),None)
    if external:
        if key.get("external_bbl_identity")!=external or key.get("bbl_artifacts_fingerprint")!=external["artifact_fingerprint"] or nd.get("bbl_artifacts_fingerprint")!=external["artifact_fingerprint"]:
            raise ValueError("Native BBL identity mismatch")
    elif "bbl_artifacts_fingerprint" in nd:raise ValueError("Unexpected native BBL identity")
    h={n:hashlib.sha256() for n in TABLES};counts=Counter();records=[];aids=set()
    quality=audit.read(native_root/"quality.json");source_issues=[]
    for paper in sorted((run/"papers").iterdir()):
        envelope=audit.read(paper/"result.json");payload=envelope["payload"]
        if runner.digest(runner.encoded(payload))!=envelope["sha256"]:raise ValueError("Publication checksum mismatch")
        aid=payload["versions"][0]["arxiv_id"]
        if aid in aids:raise ValueError("Duplicate publication checkpoint")
        aids.add(aid)
        rows=[(a,owner,v,paper,{}) for a,owner,v in c["selection"] if a==aid]
        payload,_=audit.audit_publication(payload,rows)
        source_issues.extend(b2.bibliography_policy([payload])["issues"])
        records.extend(payload["versions"])
        for n in TABLES:
            counts[n]+=len(payload[n])
            for row in payload[n]:h[n].update(runner.encoded(row)+b"\n")
    ordered=lambda rs:sorted(rs,key=lambda r:(r["arxiv_id"],r["version"]))
    if (ordered(records)!=ordered(attempt["versions_detail"])
        or [[r["arxiv_id"],r["mssv"],r["version"]] for r in ordered(records)]!=c["selection"]
        or dict(Counter(r["status"] for r in records))!=attempt["statuses"]
        or any(i not in quality["issues"] for i in source_issues)):
        raise ValueError("Checkpoint/status/quality differs from audited attempt")
    if (quality["policy"]!=b2.POLICY or quality["status"]!=("UNRESOLVED" if quality["issues"] else "CLEAR")
        or quality["unresolved_publications"]!=sorted({i["arxiv_id"] for i in quality["issues"]})):
        raise ValueError("Quality quarantine inconsistent")
    if ctx["definition"]["scope"]=="full" and (len(records)!=c["input_evidence"]["versions"]
        or set(aids)!=set(c["input_evidence"]["publications"])):
        raise ValueError("Completed cohort missing publication/version inventory")
    if (quality["native_success_versions"]!=sum(r["status"]=="success" for r in records)
        or proc["result"]["native_verified"] is not True
        or proc["result"]["quality_status"]!=quality["status"]):
        raise ValueError("Native quality receipt mismatch")
    output_checksums=audit.read(run/"output_checksums.json")
    if set(output_checksums)!={f"data/{n}/part-00000.parquet" for n in TABLES}:raise ValueError("Missing/extra native table")
    tables={}
    for n,schema in audit.arrow_schemas().items():
        path=run/"data"/n/"part-00000.parquet"
        if audit.sha(path)!=output_checksums[f"data/{n}/part-00000.parquet"] or pq.read_schema(path)!=schema:
            raise ValueError("Native Parquet checksum/schema mismatch")
        actual=hashlib.sha256();count=0
        for batch in pq.ParquetFile(path).iter_batches(batch_size=4096):
            for row in batch.to_pylist():actual.update(runner.encoded(row)+b"\n");count+=1
        if count!=counts[n] or actual.digest()!=h[n].digest() or attempt["tables"][n]!=count:
            raise ValueError("Parquet/checkpoint equality mismatch")
        tables[n]=path
    usage=None
    if external:
        usage=audit.read(native_root/"external_bbl_usage.json")
        if usage!=external_usage(records,external,usage["bindings"]):raise ValueError("BBL usage differs from native records")
        if "external_bbl_usage.json" not in proc["checksums"]:raise ValueError("Unchecksummed BBL usage receipt")
        identities={f"{r['arxiv_id']}v{r['version']}":r for r in records}
        for identity,candidates in usage["bindings"].items():
            if identity not in identities:raise ValueError("BBL binding version mismatch")
            rec=identities[identity];version=f"v{rec['version']}"
            prefixes=(rec["arxiv_id"].replace(".","-")+"/"+version+"/source_bbl/",version+"/source_bbl/")
            if any(external["files"].get(f)!=h or not f.startswith(prefixes) for f,h in candidates.items()):
                raise ValueError("BBL binding checksum/ownership mismatch")
    return dict(marker=c,records=records,quality=quality,tables=tables,attempt=attempt,external_bbl_usage=usage,
        metrics=audit.read(root/c["metrics"]),papers=sorted(aids))


def statistics(records,quality):
    statuses=Counter(r["status"] for r in records);total=len(records);raw=statuses["success"]
    eligible=sum(statuses[s] for s in ("success","parse_error","bibliography_only","bbl_fallback"))
    unresolved=set(quality["unresolved_publications"])
    quarantined=sum(r["status"]=="success" and r["arxiv_id"] in unresolved for r in records)
    return dict(versions=total,publications=len({r["arxiv_id"] for r in records}),statuses=dict(statuses),
        eligible_body_versions=eligible,raw_body_success_versions=raw,gate_accepted_body_versions=raw-quarantined,
        quarantined_body_versions=quarantined,raw_body_success_fraction_all=raw/total if total else None,
        raw_body_success_fraction_eligible=raw/eligible if eligible else None,
        gate_accepted_fraction_all=(raw-quarantined)/total if total else None,
        parse_error_versions=statuses["parse_error"],
        rejected_body_with_bibliography=statuses["bibliography_only"]+statuses["bbl_fallback"],
        # ADR-006 quality indicators (reported, not quarantined).
        resolved_field_conflicts=len(quality.get("resolved_field_conflicts",[])),
        versions_with_unresolved_citations=sum(bool(r.get("unresolved_citation_keys")) for r in records),
        unresolved_citation_keys=sum(len(r.get("unresolved_citation_keys",[])) for r in records))


def csv_write(path,fields,rows):
    with Path(path).open("w",newline="",encoding="utf-8") as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows)


def verify_snapshot(path):
    manifest=audit.read(path/"checksums.json");marker=audit.read(path/"REPORT_COMPLETE.json")
    if marker!=dict(checksums_sha256=audit.sha(path/"checksums.json")):raise ValueError("Snapshot marker mismatch")
    actual={p.relative_to(path).as_posix() for p in path.rglob("*") if p.is_file()}
    if actual!=set(manifest)|{"checksums.json","REPORT_COMPLETE.json"}:raise ValueError("Snapshot inventory differs")
    for name,h in manifest.items():
        if audit.sha(b2.protected_path(path/name,path))!=h:raise ValueError(f"Snapshot checksum mismatch: {name}")
    return audit.read(path/"benchmark_summary.json")


def table_digest(path):
    import pyarrow.parquet as pq
    h=hashlib.sha256()
    for batch in pq.ParquetFile(path).iter_batches(batch_size=4096):
        for row in batch.to_pylist():h.update(runner.encoded(row)+b"\n")
    return h.hexdigest()


def snapshot(ctx,*,consolidate=False,allow_partial=False,stop_reason=None):
    """Streaming verified row groups; never re-union a publication split across cohorts."""
    import pyarrow.parquet as pq
    root=ctx["root"];numbers=list(range(ctx["definition"]["start_cohort"],ctx["definition"]["end_cohort"]+1))
    done=[n for n in numbers if (root/"completed"/f"{n:04d}.json").is_file()]
    if consolidate and (done!=numbers or ctx["definition"]["scope"]!="full"):
        raise ValueError("Finalize requires all requested full-scope cohort receipts")
    recipe=dict(definition=ctx["definition"],receipts={str(n):audit.sha(root/"completed"/f"{n:04d}.json") for n in done},
        consolidate=consolidate,allow_partial=bool(consolidate and allow_partial),stop_reason=stop_reason)
    target=root/("finalized" if consolidate else "reports")/runner.digest(runner.encoded(recipe))[:20]
    staging=target.parent/(".pending-"+uuid.uuid4().hex);staging.mkdir(parents=True)
    schemas=audit.arrow_schemas()
    writers={n:pq.ParquetWriter(staging/f"{n}.parquet",schema,compression="zstd") for n,schema in schemas.items()} if consolidate else {}
    summary=dict(parser_sha=parser_sha(),parser_fingerprint=parser_fp(),workflow=ctx["profile"]["workflow"],
        requested_cohorts=numbers,completed_cohorts=done,scope=ctx["definition"]["scope"],
        external_bbl_diagnostics=ctx["definition"].get("external_bbl_diagnostics",[]),
        processing_status="COMPLETE" if done==numbers else "PARTIAL",dataset_ready=False,
        versions=0,publications=0,statuses={},tables={n:0 for n in TABLES},raw_body_success_versions=0,
        gate_accepted_body_versions=0,quarantined_body_versions=0,eligible_body_versions=0,
        resolved_field_conflicts=0,versions_with_unresolved_citations=0,unresolved_citation_keys=0,
        expected_publication_slots=100*len(numbers),omitted_publications=0,cohort_metrics=[],unresolved_publications=[],table_output_bytes=0,
        performance_scope="original cohort attempt measurements; resumed attempts are not a cold end-to-end benchmark",
        external_bbl_usage=[],bibliography_before_dedup=None)
    fields=["cohort","arxiv_id","version","status","raw_body_success","gate_accepted","quarantined","error","error_family"]
    vs=(staging/"version_results.csv").open("w",newline="",encoding="utf8")
    es=(staging/"m2_errors.csv").open("w",newline="",encoding="utf8")
    vw,ew=[csv.DictWriter(s,fieldnames=fields) for s in (vs,es)];vw.writeheader();ew.writeheader()
    paper_fields=["cohort","arxiv_id","versions","raw_body_success_versions","all_versions_raw_body_success","quarantined"]
    ps=(staging/"paper_results.csv").open("w",newline="",encoding="utf8")
    pw=csv.DictWriter(ps,fieldnames=paper_fields);pw.writeheader()
    expected_hash={n:hashlib.sha256() for n in TABLES}
    counts=Counter();families=Counter();cohorts=[]
    tmp=tempfile.NamedTemporaryFile(prefix="m2-final-",suffix=".sqlite",delete=False);tmp.close()
    db=sqlite3.connect(tmp.name);db.execute("CREATE TABLE publications (aid TEXT PRIMARY KEY)")
    db.execute("CREATE TABLE elements (id TEXT PRIMARY KEY)")
    try:
        for n in done:
            checked=inspect_cohort(ctx,n)
            for aid in checked["papers"]:
                try:db.execute("INSERT INTO publications VALUES (?)",(aid,))
                except sqlite3.IntegrityError as exc:raise ValueError("Duplicate publication across cohort outputs; no split-version union") from exc
            if checked.get("external_bbl_usage"):summary["external_bbl_usage"].append(dict(cohort=n,**checked["external_bbl_usage"]))
            q=checked["quality"];stats=statistics(checked["records"],q);cohorts.append(dict(cohort=n,**stats))
            for key in ("versions","publications","raw_body_success_versions","gate_accepted_body_versions","quarantined_body_versions","eligible_body_versions","resolved_field_conflicts","versions_with_unresolved_citations","unresolved_citation_keys"):
                summary[key]+=stats[key]
            summary["omitted_publications"]+=len(checked["marker"]["input_evidence"]["omitted_ids"])
            counts.update(stats["statuses"]);summary["unresolved_publications"].extend(q["unresolved_publications"])
            summary["cohort_metrics"].append(dict(cohort=n,**checked["metrics"]))
            for aid in checked["papers"]:
                own=[r for r in checked["records"] if r["arxiv_id"]==aid]
                raw_count=sum(r["status"]=="success" for r in own)
                pw.writerow(dict(cohort=n,arxiv_id=aid,versions=len(own),raw_body_success_versions=raw_count,
                    all_versions_raw_body_success=raw_count==len(own),quarantined=aid in q["unresolved_publications"]))
            for rec in checked["records"]:
                raw=rec["status"]=="success";quarantine=raw and rec["arxiv_id"] in q["unresolved_publications"]
                error=rec.get("error") or ("Unresolved bibliography" if quarantine else "")
                row=dict(cohort=n,arxiv_id=rec["arxiv_id"],version=rec["version"],status=rec["status"],
                    raw_body_success=raw,gate_accepted=raw and not quarantine,quarantined=quarantine,
                    error=error,error_family="QUARANTINED" if quarantine else audit.error_family(error))
                vw.writerow(row)
                if error or rec["status"] not in {"success","empty_no_tex"}:
                    ew.writerow(row);families[row["error_family"] if error else rec["status"]]+=1
            for name,path in checked["tables"].items():
                summary["table_output_bytes"]+=path.stat().st_size
                for batch in pq.ParquetFile(path).iter_batches(batch_size=4096):
                    if name=="elements":
                        try:db.executemany("INSERT INTO elements VALUES (?)",((x,) for x in batch.column(0).to_pylist()))
                        except sqlite3.IntegrityError as exc:raise ValueError("Duplicate element ID across cohorts") from exc
                    for row in batch.to_pylist():expected_hash[name].update(runner.encoded(row)+b"\n")
                    summary["tables"][name]+=batch.num_rows
                    if consolidate:writers[name].write_batch(batch)
            del checked
        summary["statuses"]=dict(counts)
        for key,num,den in (("raw_body_success_fraction_all","raw_body_success_versions","versions"),
                            ("raw_body_success_fraction_eligible","raw_body_success_versions","eligible_body_versions"),
                            ("gate_accepted_fraction_all","gate_accepted_body_versions","versions")):
            summary[key]=summary[num]/summary[den] if summary[den] else None
        summary["dataset_ready"]=(done==numbers and stop_reason is None and ctx["definition"]["scope"]=="full" and not summary["omitted_publications"]
            and not summary["unresolved_publications"] and not (set(counts)-{"success","empty_no_tex"}))
        summary["original_cohort_wall_seconds_sum"]=sum(x["wall_seconds"] for x in summary["cohort_metrics"])
        summary["max_sampled_cohort_rss_bytes"]=max((x["peak_rss_bytes"] for x in summary["cohort_metrics"]),default=None)
        summary["elements_before_dedup"]=sum(x["native_dedup"]["elements_before_dedup"] for x in summary["cohort_metrics"])
        summary["elements_after_dedup"]=summary["tables"]["elements"]
        before=[x["native_dedup"].get("bibliography_before_dedup") for x in summary["cohort_metrics"]]
        # Counted per version before cross-version unify; null if any cohort predates the counter.
        summary["bibliography_before_dedup"]=sum(before) if before and None not in before else None
        summary["bibliography_after_dedup"]=summary["tables"]["bibtex"]
        summary["native_publication_output_bytes_sum"]=sum(x["output_bytes"] for x in summary["cohort_metrics"])
        summary["release_label"]="FINAL" if summary["dataset_ready"] else "PARTIAL_WORKING_OUTPUT"
        if consolidate and not summary["dataset_ready"] and not allow_partial:
            raise ValueError("Incomplete/uncertified versions or omissions; explicit partial export required")
        (staging/"benchmark_summary.json").write_bytes(runner.encoded(summary));(staging/"recipe.json").write_bytes(runner.encoded(recipe))
        csv_write(staging/"cohort_results.csv",["cohort",*statistics([],dict(unresolved_publications=[])).keys()],cohorts)
        csv_write(staging/"error_statistics.csv",["family","versions"],[dict(family=k,versions=v) for k,v in families.most_common()])
        csv_write(staging/"book_summary.csv",["metric","value"],[dict(metric=k,value=summary[k]) for k in (
            "versions","publications","raw_body_success_versions","gate_accepted_body_versions","quarantined_body_versions",
            "omitted_publications","raw_body_success_fraction_all","raw_body_success_fraction_eligible")])
    finally:
        for w in writers.values():w.close()
        vs.close();es.close();ps.close();db.close();os.unlink(tmp.name)
    if consolidate:
        for n,schema in schemas.items():
            if pq.read_schema(staging/f"{n}.parquet")!=schema or pq.ParquetFile(staging/f"{n}.parquet").metadata.num_rows!=summary["tables"][n]:
                raise ValueError("Consolidated schema/count mismatch")
            if table_digest(staging/f"{n}.parquet")!=expected_hash[n].hexdigest():
                raise ValueError("Consolidated values differ from native audited rows")
    files={p.relative_to(staging).as_posix():audit.sha(p) for p in staging.iterdir() if p.is_file()}
    (staging/"checksums.json").write_bytes(runner.encoded(files))
    (staging/"REPORT_COMPLETE.json").write_bytes(runner.encoded(dict(checksums_sha256=audit.sha(staging/"checksums.json"))))
    verify_snapshot(staging)
    if target.exists():
        if verify_snapshot(target)!=summary or audit.read(target/"recipe.json")!=recipe:raise ValueError("Existing snapshot differs")
        for file in files:
            if file.endswith(".parquet"):
                if table_digest(target/file)!=table_digest(staging/file):raise ValueError("Snapshot values differ from native audited rows")
            elif (target/file).read_bytes()!=(staging/file).read_bytes():
                raise ValueError("Snapshot report differs from verified receipts")
        # Only remove this invocation's own verified temporary copy, never old data.
        if staging.parent!=target.parent or not staging.name.startswith(".pending-"):raise ValueError("Invalid temporary path")
        shutil.rmtree(staging)
    else:staging.rename(target)
    return dict(campaign=str(root),report=str(target),summary=summary)



def seal(directory):
    files={p.relative_to(directory).as_posix():audit.sha(p) for p in directory.rglob("*") if p.is_file()}
    (directory/"checksums.json").write_bytes(runner.encoded(files))
    (directory/"REPORT_COMPLETE.json").write_bytes(runner.encoded(dict(checksums_sha256=audit.sha(directory/"checksums.json"))))
    verify_snapshot(directory)


def publish_directory(stage,target):
    """No replacement/deletion of prior data, including incomplete destinations."""
    verify_snapshot(stage)
    if target.exists():
        verify_snapshot(target)
        if audit.read(target/"checksums.json")!=audit.read(stage/"checksums.json"):
            raise ValueError(f"Existing qualified snapshot differs; choose a new shared root: {target}")
        shutil.rmtree(stage)  # Only our newly created, verified staging directory.
    else:
        target.parent.mkdir(parents=True,exist_ok=True)
        stage.rename(target)


def publish_member(ctx,result):
    member=ctx["member"];base=archive.no_links(Path(ctx["config"]["output_root"])/member["student_id"])
    final=Path(result["report"]);summary=verify_snapshot(final)
    if summary["completed_cohorts"]!=list(range(member["start_cohort"],member["end_cohort"]+1)):
        raise ValueError("Member Finalize requires all assigned 50 receipts")
    target=base/"huggingface_ready"
    manifest=dict(format="m2-member-snapshot-v1",assignment=member,campaign=str(ctx["root"]),
        native_snapshot=str(final),native_snapshot_checksums=audit.sha(final/"checksums.json"),
        parser_sha=parser_sha(),parser_fingerprint=parser_fp(),tools_sha=ctx["profile"]["tools_commit"],
        helper_sha256=ctx["profile"]["helper_sha256"],profile_sha256=audit.sha(Path(ctx["config"]["profile_dir"])/"workflow.json"),
        schema={n:str(v) for n,v in audit.arrow_schemas().items()},
        recovery_config=ctx["config"],processing_status=summary["processing_status"],dataset_ready=summary["dataset_ready"],
        external_bbl_usage=summary.get("external_bbl_usage",[]),
        source_receipts={str(n):audit.sha(ctx["root"]/"completed"/f"{n:04d}.json") for n in summary["completed_cohorts"]})
    # Timestamp is creation-only; retry after a rename/pointer interruption is idempotent.
    if target.exists():
        verify_snapshot(target);old=audit.read(target/"member_manifest.json")
        if {k:v for k,v in old.items() if k!="generated_at"}!=manifest:
            raise ValueError("Existing member snapshot identity differs")
        manifest=old
    else:manifest["generated_at"]=datetime.now(timezone.utc).isoformat()
    stage=base/(".member-pending-"+uuid.uuid4().hex);stage.mkdir()
    for path in final.iterdir():
        if path.is_file() and path.name not in {"checksums.json","REPORT_COMPLETE.json"}:shutil.copyfile(path,stage/path.name)
    (stage/"member_manifest.json").write_bytes(runner.encoded(manifest));seal(stage)
    # Validate before publishing, against the durable native receipts, not just checksums.
    audit_member(stage,ctx["config"],expected_target=target)
    publish_directory(stage,target)
    reports=base/"reports"/final.name
    if not reports.exists():
        report_stage=base/(".reports-pending-"+uuid.uuid4().hex);report_stage.mkdir()
        for path in target.iterdir():
            if path.is_file() and path.suffix!=".parquet" and path.name not in {"checksums.json","REPORT_COMPLETE.json"}:
                shutil.copyfile(path,report_stage/path.name)
        seal(report_stage);publish_directory(report_stage,reports)
    verify_snapshot(reports)
    for name in audit.read(reports/"checksums.json"):
        if (reports/name).read_bytes()!=(target/name).read_bytes():raise ValueError("Published member report differs from snapshot")
    pointer=dict(snapshot=str(target),checksums_sha256=audit.sha(target/"checksums.json"),manifest=manifest)
    b2.publish(base/"run_manifest.json",runner.encoded(pointer))
    return str(target)


def audit_member(path,config,*,expected_target=None):
    """Read-only re-audit: native receipts -> exact published rows, bounded by cohort."""
    import pyarrow.parquet as pq
    path=archive.no_links(path);summary=verify_snapshot(path);manifest=audit.read(path/"member_manifest.json")
    if manifest.get("format")!="m2-member-snapshot-v1":raise ValueError("Unknown member snapshot format")
    cfg=manifest["recovery_config"];member=member_assignment(cfg)
    if member is None or manifest["assignment"]!=member:raise ValueError("Missing/mismatched member assignment")
    shared=archive.no_links(config["shared_output_root"])
    target=shared/member["student_id"]/"huggingface_ready"
    if (expected_target or path)!=target or Path(cfg["shared_output_root"]).resolve()!=shared:
        raise ValueError("Member snapshot outside selected shared root")
    if any(manifest.get(k)!=v for k,v in dict(parser_sha=parser_sha(),parser_fingerprint=parser_fp(),
        schema={n:str(v) for n,v in audit.arrow_schemas().items()}).items()):raise ValueError("Member parser/schema mismatch")
    ctx=context(dict(cfg,campaign=manifest["campaign"]),inputs=False)
    if (manifest["helper_sha256"]!=ctx["profile"]["helper_sha256"] or manifest["tools_sha"]!=ctx["profile"]["tools_commit"]
        or manifest["profile_sha256"]!=ctx["definition"]["profile_sha256"]):raise ValueError("Member helper/profile mismatch")
    native=b2.protected_path(manifest["native_snapshot"],ctx["root"])
    if audit.sha(native/"checksums.json")!=manifest["native_snapshot_checksums"] or verify_snapshot(native)!=summary:
        raise ValueError("Member native snapshot differs")
    # Every report byte and table value must match the audited native finalization.
    for name in audit.read(native/"checksums.json"):
        if name.endswith(".parquet"):
            if table_digest(native/name)!=table_digest(path/name):raise ValueError("Member table values differ")
        elif (path/name).read_bytes()!=(native/name).read_bytes():raise ValueError("Member report differs")
    numbers=list(range(member["start_cohort"],member["end_cohort"]+1))
    recipe=audit.read(path/"recipe.json")
    receipts={str(n):audit.sha(ctx["root"]/"completed"/f"{n:04d}.json") for n in numbers}
    if (summary["completed_cohorts"]!=numbers or summary["requested_cohorts"]!=numbers or summary["scope"]!="full"
        or summary["processing_status"]!="COMPLETE" or manifest["source_receipts"]!=receipts
        or recipe["receipts"]!=receipts or recipe["definition"]!=ctx["definition"]):
        raise ValueError("Member scope/receipt mismatch")
    counts=Counter();stats=Counter();hashes={n:hashlib.sha256() for n in TABLES};table_counts=Counter();omitted=0;unresolved=[]
    pubs=set();versions=set();usages=[]
    for number in numbers:
        checked=inspect_cohort(ctx,number)
        if checked.get("external_bbl_usage"):usages.append(dict(cohort=number,**checked["external_bbl_usage"]))
        for aid in checked["papers"]:
            if aid in pubs:raise ValueError("Duplicate publication in member receipts")
            pubs.add(aid)
        for row in checked["records"]:
            key=(row["arxiv_id"],row["version"])
            if key in versions:raise ValueError("Duplicate version in member receipts")
            versions.add(key)
        values=statistics(checked["records"],checked["quality"]);counts.update(values["statuses"])
        for key in ("versions","publications","raw_body_success_versions","gate_accepted_body_versions","quarantined_body_versions","eligible_body_versions","resolved_field_conflicts","versions_with_unresolved_citations","unresolved_citation_keys"):
            stats[key]+=values[key]
        omitted+=len(checked["marker"]["input_evidence"]["omitted_ids"]);unresolved.extend(checked["quality"]["unresolved_publications"])
        for name,source in checked["tables"].items():
            for batch in pq.ParquetFile(source).iter_batches(batch_size=4096):
                table_counts[name]+=batch.num_rows
                for row in batch.to_pylist():hashes[name].update(runner.encoded(row)+b"\n")
    ready=not omitted and not unresolved and not(set(counts)-{"success","empty_no_tex"})
    if (any(summary[k]!=v for k,v in stats.items()) or summary["statuses"]!=dict(counts)
        or summary["omitted_publications"]!=omitted or summary["unresolved_publications"]!=unresolved
        or summary["dataset_ready"]!=ready or manifest["dataset_ready"]!=ready
        or manifest["processing_status"]!="COMPLETE"
        or summary["release_label"]!=("FINAL" if ready else "PARTIAL_WORKING_OUTPUT")
        or manifest.get("external_bbl_usage",[])!=summary.get("external_bbl_usage",[])
        or summary.get("external_bbl_usage",[])!=usages):
        raise ValueError("Member summary differs from native receipts")
    for name,schema in audit.arrow_schemas().items():
        file=path/f"{name}.parquet"
        if (pq.read_schema(file)!=schema or pq.ParquetFile(file).metadata.num_rows!=table_counts[name]
            or table_digest(file)!=hashes[name].hexdigest()):raise ValueError("Member Parquet differs from audited receipts")
    return dict(path=path,summary=summary,manifest=manifest,publications=pubs,versions=versions)


def group_finalize(config):
    """Four explicit independently audited members; no cross-publication re-union."""
    import pyarrow.parquet as pq
    verify(config);member_assignment(config)
    shared=archive.no_links(config["shared_output_root"])
    chosen=config.get("member_snapshots",[])
    if len(chosen)!=4 or len({str(Path(p).resolve()) for p in chosen})!=4:
        raise ValueError("GROUP_FINALIZE requires four distinct explicitly selected snapshots")
    checked=[audit_member(Path(path),config) for path in chosen]
    if {x["manifest"]["assignment"]["member_slot"] for x in checked}!={1,2,3,4}:
        raise ValueError("Missing or overlapping member assignments")
    checked.sort(key=lambda x:x["manifest"]["assignment"]["member_slot"])
    profile=verify(config)
    if any(x["manifest"]["helper_sha256"]!=profile["helper_sha256"] or x["manifest"]["tools_sha"]!=profile["tools_commit"] for x in checked):
        raise ValueError("Incompatible member helper/tools")
    ready=all(x["summary"]["dataset_ready"] for x in checked)
    if not ready and config.get("allow_partial_export") is not True:raise ValueError("Group has unresolved/partial outputs; explicit partial export required")
    shared.mkdir(parents=True,exist_ok=True)
    with b2.writer(shared):
        target=shared/"GROUP_FINAL";stage=shared/(".group-pending-"+uuid.uuid4().hex);stage.mkdir()
        tmp=tempfile.NamedTemporaryFile(prefix="m2-group-",suffix=".sqlite",delete=False);tmp.close()
        db=sqlite3.connect(tmp.name)
        for name,columns in (("publications","aid TEXT PRIMARY KEY"),("versions","aid TEXT, version INTEGER, PRIMARY KEY(aid,version)"),("elements","id TEXT PRIMARY KEY")):
            db.execute(f"CREATE TABLE {name} ({columns})")
        counts=Counter();totals=Counter();tables=Counter();hashes={n:hashlib.sha256() for n in TABLES};writers={}
        try:
            writers={n:pq.ParquetWriter(stage/f"{n}.parquet",schema,compression="zstd") for n,schema in audit.arrow_schemas().items()}
            for member in checked:
                try:
                    db.executemany("INSERT INTO publications VALUES (?)",((aid,) for aid in member["publications"]))
                    db.executemany("INSERT INTO versions VALUES (?,?)",member["versions"])
                except sqlite3.IntegrityError as exc:raise ValueError("Duplicate publication/version across members; split unions forbidden") from exc
                summary=member["summary"];counts.update(summary["statuses"])
                for k in ("versions","publications","raw_body_success_versions","gate_accepted_body_versions","quarantined_body_versions","eligible_body_versions","omitted_publications","resolved_field_conflicts","versions_with_unresolved_citations","unresolved_citation_keys"):
                    totals[k]+=summary[k]
                for name in TABLES:
                    for batch in pq.ParquetFile(member["path"]/f"{name}.parquet").iter_batches(batch_size=4096):
                        if name=="elements":
                            try:db.executemany("INSERT INTO elements VALUES (?)",((row["element_id"],) for row in batch.to_pylist()))
                            except sqlite3.IntegrityError as exc:raise ValueError("Duplicate group element ID") from exc
                        for row in batch.to_pylist():hashes[name].update(runner.encoded(row)+b"\n")
                        writers[name].write_batch(batch);tables[name]+=batch.num_rows
        finally:
            for w in writers.values():w.close()
            db.close();os.unlink(tmp.name)
        for name,schema in audit.arrow_schemas().items():
            file=stage/f"{name}.parquet"
            if pq.read_schema(file)!=schema or pq.ParquetFile(file).metadata.num_rows!=tables[name] or table_digest(file)!=hashes[name].hexdigest():
                raise ValueError("Group schema/count/value mismatch")
        summary=dict(**totals,statuses=dict(counts),tables={n:tables[n] for n in TABLES},parser_sha=parser_sha(),
            parser_fingerprint=parser_fp(),tools_sha=profile["tools_commit"],helper_sha256=profile["helper_sha256"],
            processing_status="COMPLETE",requested_cohorts=list(range(1,201)),completed_cohorts=list(range(1,201)),
            dataset_ready=ready,release_label="FINAL" if ready else "PARTIAL_WORKING_OUTPUT",
            raw_body_success_fraction_all=totals["raw_body_success_versions"]/totals["versions"] if totals["versions"] else None,
            raw_body_success_fraction_eligible=totals["raw_body_success_versions"]/totals["eligible_body_versions"] if totals["eligible_body_versions"] else None,
            gate_accepted_fraction_all=totals["gate_accepted_body_versions"]/totals["versions"] if totals["versions"] else None,
            original_cohort_wall_seconds_sum=sum(x["summary"]["original_cohort_wall_seconds_sum"] for x in checked),
            max_sampled_cohort_rss_bytes=max(x["summary"]["max_sampled_cohort_rss_bytes"] or 0 for x in checked),
            performance_scope="sum original per-cohort processing times; max sampled per-cohort RSS, not group/cold end-to-end benchmark",
            members=[dict(snapshot=str(x["path"]),checksums_sha256=audit.sha(x["path"]/"checksums.json"),assignment=x["manifest"]["assignment"],summary=x["summary"]) for x in checked])
        # Both filenames are intentional: reuse immutable snapshot validation contract.
        for name in ("group_summary.json","benchmark_summary.json"):(stage/name).write_bytes(runner.encoded(summary))
        (stage/"validation_report.json").write_bytes(runner.encoded(dict(native_receipts_reaudited=True,exact_table_values=True,
            unique_publications=True,unique_versions=True,unique_elements=True,schemas_valid=True,stream_batch_rows=4096,
            aggregation_does_not_parse=True,dataset_ready=ready)))
        seal(stage);publish_directory(stage,target)
        return dict(report=str(target),summary=summary)


def operate(config,action):
    if action=="group_finalize":return group_finalize(config)
    if action not in {"plan","smoke","run","resume","report","finalize"}:raise ValueError("Unknown action")
    ctx=context(config,inputs=action not in {"report","finalize"},smoke=action=="smoke")
    sequential=ctx["profile"]["workflow"]==SEQUENTIAL_WORKFLOW
    if sequential:
        if action=="smoke":raise ValueError("Smoke belongs to the historical workflow; sequential uses full preflight")
        if action in {"plan","run","resume"}:sequential_campaign(ctx)
    if action=="plan":
        done=[]
        for n in ctx["items"]:
            if (ctx["root"]/"completed"/f"{n:04d}.json").exists():inspect_cohort(ctx,n);done.append(n)
        return dict(campaign=str(ctx["root"]),campaign_exists=ctx["root"].exists(),parser_sha=parser_sha(),parser_fingerprint=parser_fp(),
            cohorts=list(ctx["items"]),completed=done,pending=[n for n in ctx["items"] if n not in done],profile=ctx["profile"],external_bbl_diagnostics=ctx["definition"].get("external_bbl_diagnostics",[]))
    ctx["root"].mkdir(parents=True,exist_ok=True)
    with b2.writer(ctx["root"]):
        b2.publish(ctx["root"]/"definition.json",runner.encoded(ctx["definition"]))
        if action in {"report","finalize"}:
            result=snapshot(ctx,consolidate=action=="finalize",allow_partial=config.get("allow_partial_export") is True)
            if action=="finalize" and ctx["member"]:result["member_snapshot"]=publish_member(ctx,result)
            return result
        try:
            for n in (list(ctx["items"])[:1] if action=="smoke" else ctx["items"]):
                reused=(ctx["root"]/"completed"/f"{n:04d}.json").exists()
                checked=cohort_run(ctx,n)
                value=dict(cohort=n,parser_sha=parser_sha(),parser_fingerprint=parser_fp(),
                    statistics=statistics(checked["records"],checked["quality"]),
                    tables={name:checked["attempt"]["tables"][name] for name in TABLES},
                    metrics=checked["metrics"],quality=checked["quality"],external_bbl_usage=checked.get("external_bbl_usage"),
                    versions=[{k:r.get(k) for k in ("arxiv_id","version","status","error","root")}
                              for r in checked["records"]])
                b2.publish(ctx["root"]/"cohort_reports"/f"{n:04d}.json",runner.encoded(value))
                progress(ctx,n,"SKIPPED (verified)" if reused else "OK")
                del checked
        except BaseException as exc:
            try:failure_event(ctx,n,exc)
            except Exception as secondary:print(f"Diagnostic write also failed: {secondary}",file=sys.stderr,flush=True)
            try:snapshot(ctx,stop_reason=f"{type(exc).__name__}: {exc}")
            except Exception as secondary:print(f"Partial report also failed: {secondary}",file=sys.stderr)
            raise
        return snapshot(ctx)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("freeze","plan","smoke","run","resume","report","finalize","group_finalize"))
    p.add_argument("--sequential",action="store_true",help="New v3 sequential profile; never migrate old campaigns")
    p.add_argument("--profile-dir");p.add_argument("--tools-commit");p.add_argument("--local-development",action="store_true");p.add_argument("--config")
    p.add_argument("--parser-sha",help="Pinned parser commit (notebook PARSER_SHA)")
    p.add_argument("--parser-fingerprint",help="Pinned parser fingerprint (notebook PARSER_FINGERPRINT)")
    p.add_argument("--tolerant",action="store_true",help="ADR-003 tolerant parsing; recorded in the profile")
    args=p.parse_args()
    if args.action=="freeze":
        if not args.profile_dir:p.error("freeze requires --profile-dir")
        result=freeze(args.profile_dir,args.tools_commit,local_development=args.local_development,sequential=args.sequential,
            expected_parser_sha=args.parser_sha,expected_parser_fingerprint=args.parser_fingerprint,tolerant=args.tolerant)
    else:
        if not args.config:p.error("action requires --config")
        result=operate(audit.read(args.config),args.action)
    print(json.dumps(result,ensure_ascii=False,indent=2,default=str))


if __name__=="__main__":main()
