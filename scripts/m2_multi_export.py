"""Versioned subset execution and read-only, receipt-backed multi-campaign export.
Published final_export and the pinned scientific parser are deliberately unchanged.
"""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import shutil
import tempfile
import threading
import time
import sys
import uuid

# Explicit sibling dependency: the immutable tools checkout contains both helpers.
_spec=importlib.util.spec_from_file_location("m2_multi_native_dependency",Path(__file__).with_name("m2_final_export.py"))
flow=importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(flow)
audit,b2,runner,archive=flow.audit,flow.b2,flow.runner,flow.archive
SELF="scripts/m2_multi_export.py"
WORKFLOW="m2-multi-run-export-v1"
APPROVED={
    "568bcef21018eabebf7be113bc6aa674adee28b2":"104ca4bd075254c86f502349d6166a0e1bb2bdd52f543b5ace6b6c18f2debc0c",
    "835f6c17a30748092b876fcbd958ce25d80d930c":"20cef87af1488d3e052f08fedb306b085f50a5c677ed40bdc9ad5bd23c507bc3",
    "612457dc9e903aecdb5bbcb76d6815edb1091b10":"20cef87af1488d3e052f08fedb306b085f50a5c677ed40bdc9ad5bd23c507bc3",
    "0b49b63aca646f14de745a4a4c4b57252adf31f7":"20cef87af1488d3e052f08fedb306b085f50a5c677ed40bdc9ad5bd23c507bc3",
    "921d0beda7fb772ec1867d040fd497fdb01dd157":"f40c7a26cd5d06ac47aa84e479b5725f8ffc7a0412a6325d591e96e69c51fe8a",
    "ef949d52c3b9a7aa25ec106abb3d8c2a27743d1c":"e34d1c68634a2869c5a4a55607fab442c34478402db5d15620c227f4e04a9523",
    "fbd7df5d1dac54a82efbeb293e72b57592e8896f":"20cef87af1488d3e052f08fedb306b085f50a5c677ed40bdc9ad5bd23c507bc3",
}


# Adapt only this private native dependency instance; published helper bytes and
# the parser verifier remain unchanged. The multi profile pins these adapter bytes.
_native_artifact_bindings=flow.artifact_bindings


def artifact_bindings(rows,root):
    eligible=[]
    for row in rows:
        aid,owner,version,paper,record=row
        policy=record.get("bbl_policy")
        if policy is not None and not isinstance(policy,dict):
            raise ValueError(f"Malformed bbl_policy for {aid}v{version}: expected object or null")
        # Native runner parses external evidence only for ready/success sources.
        # no_tex_source/error versions still go to runner.run unchanged, with their
        # original statuses and files; this filters BBL bindings, never publications.
        if record.get("status")=="success":eligible.append(row)
    return _native_artifact_bindings(eligible,root)


flow.artifact_bindings=artifact_bindings



def bibliography_policy(payloads, *, source_versions=None):
    """Quarantine source-empty bibitems without rewriting native bibliography.

    The pinned policy confuses an existing empty canonical key with no mapping.
    Only a completely empty, own-version-backed placeholder can take this path;
    real entries and all other metadata/provenance guards use the pinned policy.
    """
    views=[];issues=[]
    for payload in payloads:
        aids={r["arxiv_id"] for name in runner.TABLE_COLUMNS for r in payload[name]}
        aids.update(r["arxiv_id"] for r in payload["versions"] if "arxiv_id" in r)
        if len(aids)!=1:raise ValueError("Bibliography policy requires exactly one publication payload")
        aid=next(iter(aids));records=[]
        for original in payload["versions"]:
            rec=dict(original,arxiv_id=original.get("arxiv_id",aid))
            view=rec
            if rec["status"] in {"success","bibliography_only","bbl_fallback"}:
                name="bibliography_scope_evidence" if "bibliography_scope_evidence" in rec else "bibliography_evidence"
                entries=rec.get(name,[]);kept=[]
                for entry in entries:
                    key=entry.get("projected_key",entry["key"])
                    if key!="":
                        kept.append(entry);continue
                    aliases=rec.get("citation_aliases",{})
                    if key not in aliases or aliases[key]!="":
                        raise ValueError("Missing own-version canonical bibliography mapping")
                    fields=("authors","doi","journal","title","url","year")
                    rows=[r for r in payload["bibtex"] if r["arxiv_id"]==rec["arxiv_id"] and r["citation_key"]==""]
                    if (entry["key"]!="" or entry.get("raw")!="" or entry.get("fields")
                        or entry.get("entry_type")!="misc" or any(entry.get(f) is not None for f in fields)
                        or any(v is not None for v in entry.get("_identity_fields",{}).values())
                        or any(e.get("rejected_value") is not None for e in entry.get("field_evidence",{}).values())
                        or len(rows)!=1 or rows[0]["entry_type"]!="misc" or any(rows[0][f] is not None for f in fields)):
                        raise ValueError("Nonempty or unbacked empty-key bibliography entry requires review")
                    issues.append(dict(arxiv_id=rec["arxiv_id"],canonical_key="",field="empty_bibliography_entry",
                        status="UNRESOLVED",reason_code="EMPTY_BIBLIOGRAPHY_PLACEHOLDER",
                        reason="Source-empty bibitem retained in native output; not a verified scientific reference",
                        evidence=[dict(version=rec["version"],original_key=entry["key"],projected_key=key,
                            root_tex=rec.get("root"),source_file=entry.get("source_file"),
                            provider=entry.get("provider"),raw_sha256=runner.digest(entry["raw"].encode("utf8")))]))
                if len(kept)!=len(entries):view=dict(rec,**{name:kept})
            records.append(view)
        views.append(dict(payload,versions=records))
    quality=b2.bibliography_policy(views,source_versions=source_versions)
    if not issues:return quality
    quality["issues"].extend(issues)
    quality["issues"].sort(key=lambda i:(i["arxiv_id"],i["canonical_key"],i["field"]))
    quality["status"]="UNRESOLVED"
    quality["unresolved_publications"]=sorted({i["arxiv_id"] for i in quality["issues"]})
    quality["uncertified_success_versions"]=sum(r["status"]=="success" and r["arxiv_id"] in quality["unresolved_publications"]
        for p in views for r in p["versions"])
    return quality


# A private instance also routes its non-external execute() through the adapter.
# The published module and its source bytes remain untouched; verify() still
# checks the exact pinned source/helper inventory before any native execution.
_policy_spec=importlib.util.spec_from_file_location("m2_multi_release_dependency",b2.__file__)
_private_release=importlib.util.module_from_spec(_policy_spec)
_policy_spec.loader.exec_module(_private_release)
_private_release.bibliography_policy=bibliography_policy
flow.b2=_private_release


def digest(value):return runner.digest(runner.encoded(value))


def freeze(directory,tools_commit=None,*,local_development=False):
    root=archive.no_links(directory)
    native=flow.freeze(root/"native",tools_commit,local_development=local_development,sequential=True)
    tools=Path(__file__).resolve().parents[1]
    if not local_development:flow.committed(tools,tools_commit,{SELF:audit.sha(Path(__file__))})
    value=dict(workflow=WORKFLOW,helper_sha256=audit.sha(Path(__file__)),tools_commit=tools_commit,
        native_profile_sha256=audit.sha(root/"native/workflow.json"),parser_sha=flow.PARSER_SHA,
        parser_fingerprint=flow.PARSER_FP,identity_kind=native["identity_kind"])
    b2.publish(root/"multi.json",runner.encoded(value))
    return value


def verify(config):
    root=archive.no_links(config["profile_dir"]);value=audit.read(root/"multi.json")
    native=flow.verify(dict(profile_dir=str(root/"native"),workflow=flow.SEQUENTIAL_WORKFLOW,
                           allow_local_development=config.get("allow_local_development")))
    if (value!=dict(workflow=WORKFLOW,helper_sha256=audit.sha(Path(__file__)),tools_commit=native["tools_commit"],
        native_profile_sha256=audit.sha(root/"native/workflow.json"),parser_sha=flow.PARSER_SHA,
        parser_fingerprint=flow.PARSER_FP,identity_kind=native["identity_kind"])):
        raise ValueError("Multi workflow identity mismatch")
    if value["identity_kind"]=="IMMUTABLE_TOOLS_CHECKOUT":
        flow.committed(Path(__file__).resolve().parents[1],value["tools_commit"],{SELF:value["helper_sha256"]})
    return value


def member(config):
    slot=config["member_slot"]
    if type(slot) is not int or not 1<=slot<=4:raise ValueError("Invalid member slot")
    start,end=1+50*(slot-1),50*slot
    shared=Path(config["shared_output_root"]).resolve(strict=True)
    if not shared.is_dir():raise ValueError("Shared output must already exist")
    return flow.member_assignment(dict(member_slot=slot,student_id=config["student_id"],
        start_cohort=start,end_cohort=end,output_root=str(shared),shared_output_root=str(shared))),shared


def native_config(config,start,end,campaign=None):
    assignment,shared=member(config)
    value=dict(profile_dir=str(Path(config["profile_dir"])/"native"),workflow=flow.SEQUENTIAL_WORKFLOW,
        student_id=assignment["student_id"],start_cohort=start,end_cohort=end,
        input_roots=[str(Path(p).resolve(strict=True)) for p in config["input_roots"]],output_root=str(shared/"subset_runs"),
        scratch_root=config["scratch_root"],allow_local_development=config.get("allow_local_development",False),
        allow_partial_export=False)
    if campaign:value["campaign"]=campaign
    return value


def historical_profile(directory,config):
    """Verify original bytes and identities, never relabel an old receipt as new."""
    directory=archive.no_links(directory);p=audit.read(directory/"workflow.json")
    m=b2.verify(directory/"parser.json",allow_experimental=True)
    if (p.get("workflow") not in {flow.WORKFLOW,flow.SEQUENTIAL_WORKFLOW}
        or p.get("parser_sha")!=flow.PARSER_SHA or p.get("parser_fingerprint")!=flow.PARSER_FP
        or m["base_commit"]!=flow.PARSER_SHA or runner.parser_fingerprint()!=flow.PARSER_FP
        or p.get("parser_manifest_sha256")!=audit.sha(directory/"parser.json")
        or p.get("runtime_files")!=flow.runtime_files(m)
        or p.get("bibliography_policy")!=b2.POLICY or p.get("production_release") is not False):
        raise ValueError("Incompatible historical parser/profile/policy")
    flow.committed(b2.REPO,flow.PARSER_SHA,p["runtime_files"])
    commit=p.get("tools_commit");helper=p.get("helper_sha256");current=verify(config)
    if p.get("identity_kind")=="LOCAL_DEVELOPMENT":
        if not config.get("allow_local_development") or commit is not None or helper not in {*APPROVED.values(),audit.sha(Path(flow.__file__))}:
            raise ValueError("Unapproved development source profile")
    elif p.get("identity_kind")=="IMMUTABLE_TOOLS_CHECKOUT":
        expected=APPROVED.get(commit)
        if commit==current["tools_commit"]:expected=audit.sha(Path(flow.__file__))
        if not expected or helper!=expected:raise ValueError("Unqualified source helper/tools identity")
        raw=flow.git(Path(__file__).resolve().parents[1],"show",commit+":"+flow.SELF)
        if hashlib.sha256(raw).hexdigest()!=helper:raise ValueError("Historical helper bytes differ")
    else:raise ValueError("Unknown source profile identity")
    return p


PLAN_HEARTBEAT_SECONDS=10.0


def _plan_log(message):
    print(message,file=sys.stderr,flush=True)


class _PlanProgress:
    """Stderr only; the notebook already forwards Chi tiet/Cohort messages."""
    def __enter__(self):
        self.started=time.monotonic();self.stage="verify source/helper identity"
        self.stop=threading.Event()
        def heartbeat():
            while not self.stop.wait(PLAN_HEARTBEAT_SECONDS):
                _plan_log(f"Chi tiết: Plan heartbeat {time.monotonic()-self.started:.0f}s; {self.stage}")
        self.thread=threading.Thread(target=heartbeat,name="m2-plan-progress",daemon=True)
        self.thread.start();_plan_log("Chi tiết: Plan started; full source re-audit, no parsing")
        return self

    def mark(self,stage):self.stage=stage

    def __exit__(self,kind,value,tb):
        self.stop.set();self.thread.join(timeout=1)
        _plan_log(f"Chi tiết: Plan {'interrupted/failed' if kind else 'finished'} after {time.monotonic()-self.started:.1f}s; {self.stage}")


def _source_path(path,root,campaign):
    """Allow an external mount alias only when it resolves to this exact campaign.

    Never rewrite stored receipts. Links at/below the campaign are still forbidden.
    Equal names, copied definitions or matching file hashes do not establish aliasing.
    """
    path=Path(path);campaign=Path(campaign)
    anchors=[p for p in [path,*path.parents] if p.name==campaign.name]
    anchor=next((p for p in anchors if p.resolve(strict=True)==campaign),None)
    if anchor is None:raise ValueError(f"B2 evidence path leaves source campaign: {path}")
    relative=path.relative_to(anchor)
    if '..' in relative.parts:raise ValueError(f"Unsafe source evidence path: {path}")
    probe=anchor
    for part in (None,*relative.parts):
        if part is not None:probe=probe/part
        if probe.is_symlink() or getattr(probe,'is_junction',lambda:False)():
            raise ValueError(f"B2 evidence path uses link inside campaign: {path}")
    return b2.protected_path(path.resolve(strict=True),Path(root).resolve(strict=True))


def _scan_source(root,progress=None):
    # DirEntry reuses scandir metadata; Path.rglob + is_symlink performs extra stats.
    pending=[root];count=0
    while pending:
        folder=pending.pop()
        if progress:progress.mark(f"scan source links: {folder}; {count} entries")
        with os.scandir(folder) as entries:
            for entry in entries:
                count+=1
                if entry.is_symlink() or (os.name=='nt' and Path(entry.path).is_junction()):
                    raise ValueError("Links inside source campaign")
                if entry.is_dir(follow_symlinks=False):pending.append(Path(entry.path))


class _AuditFiles:
    """One-cohort, temporary read cache. Every invocation reads/hashes source anew.

    Hash and decode the same source bytes; Parquet audits read that same snapshot.
    Keep large JSON off the in-memory cache. No persistent PASS/receipt cache exists.
    """
    def __init__(self,root,directory,progress=None):
        self.root=root;self.directory=Path(directory);self.progress=progress
        self.files={};self.source_bytes=0

    def protected(self,path,root):return _source_path(path,root,self.root)

    @staticmethod
    def signature(path):
        s=path.stat();return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns

    def cached(self,path):
        if self.progress:self.progress.mark(f"read/hash source: {path}")
        path=self.protected(path,self.root);before=self.signature(path)
        if path in self.files:
            local,h,signature=self.files[path]
            if before!=signature:raise ValueError(f"Source evidence changed during re-audit: {path}")
            return local,h
        local=self.directory/str(len(self.files));h=hashlib.sha256();size=0
        with path.open('rb') as source,local.open('xb') as target:
            for block in iter(lambda:source.read(1024**2),b''):
                h.update(block);target.write(block);size+=len(block)
                if self.progress:self.progress.mark(f"read/hash source: {path}; {size} bytes")
        if self.signature(path)!=before:raise ValueError(f"Source evidence changed during re-audit: {path}")
        self.source_bytes+=size;self.files[path]=(local,h.hexdigest(),before)
        return local,h.hexdigest()

    def stage(self,message):
        if self.progress:self.progress.mark(message)

    def sha(self,path):
        checksum=self.cached(path)[1];self.stage(f"native checks after hash: {path}")
        return checksum

    def read(self,path):
        local=self.cached(path)[0];self.stage(f"decode local JSON: {path}")
        value=audit.read(local);self.stage(f"native semantic checks: {path}")
        return value

    def parquet_path(self,path):return self.cached(path)[0]

    def unchanged(self):
        for path,(_,_,signature) in self.files.items():
            self.stage(f"verify source unchanged: {path}")
            if self.signature(self.protected(path,self.root))!=signature:
                raise ValueError(f"Source evidence changed during re-audit: {path}")


def campaign_context(selected,config,*,progress=None):
    if progress:progress.mark(f"source campaign/profile discovery: {selected}")
    assignment,shared=member(config)
    desc=dict(selected) if isinstance(selected,dict) else dict(campaign=selected)
    root=archive.no_links(Path(desc["campaign"]).resolve(strict=True))
    base=shared/assignment["student_id"]
    if root.parent not in {base,base/"checkpoints",shared/"subset_runs"/assignment["student_id"]}:raise ValueError("Campaign outside this member output")
    definition=audit.read(root/"definition.json")
    if root.name!="native-"+digest(definition)[:20]:raise ValueError("Noncanonical source campaign identity")
    if (definition.get("parser_sha")!=flow.PARSER_SHA or definition.get("parser_fingerprint")!=flow.PARSER_FP
        or definition.get("student_id")!=assignment["student_id"] or definition.get("scope")!="full"
        or definition.get("parse_timeout_seconds")!=300):raise ValueError("Source campaign owner/parser/scope mismatch")
    start,end=definition["start_cohort"],definition["end_cohort"]
    if type(start) is not int or type(end) is not int or not assignment["start_cohort"]<=start<=end<=assignment["end_cohort"]:
        raise ValueError("Campaign outside official member range")
    if definition.get("member_assignment",assignment)!=assignment:raise ValueError("Source member assignment mismatch")
    if [a["number"] for a in definition["archives"]]!=list(range(start,end+1)):raise ValueError("Source archive coverage mismatch")
    for item in definition["archives"]:
        name=f"cohort_{item['number']:04d}_corpus"
        if (item.get("archive")!=name+".tar.gz" or item.get("checksum_authority")!="M1_triplet"
            or not re.fullmatch(r"[0-9a-f]{64}",item.get("sha256",""))
            or set(item.get("sidecars",{}))!={name+".manifest.json",name+".tar.gz.sha256"}
            or any(not re.fullmatch(r"[0-9a-f]{64}",h) for h in item["sidecars"].values())):
            raise ValueError("Invalid source triplet identity")
    if desc.get("profile_dir"):
        profiles=[archive.no_links(Path(desc["profile_dir"]).resolve(strict=True))]
    else:
        profiles=[p.parent for p in (base/"profiles").rglob("workflow.json") if audit.sha(p)==definition["profile_sha256"]]
    if len(profiles)!=1:raise ValueError(f"Select exactly one original profile_dir for {root}: {profiles}")
    directory=profiles[0]
    if audit.sha(directory/"workflow.json")!=definition["profile_sha256"]:raise ValueError("Original profile hash mismatch")
    profile=historical_profile(directory,config)
    if profile["workflow"]!=definition["workflow"]:raise ValueError("Source workflow mismatch")
    _scan_source(root,progress)
    return dict(root=root,definition=definition,profile=profile,config=dict(profile_dir=str(directory)),member=assignment)


def checked_cohort(ctx,number,*,progress=None):
    started=time.monotonic()
    if progress:
        progress.mark(f"Cohort {number:04d}: native checksum/content/Parquet audit")
        _plan_log(f"Cohort {number:04d}: re-audit started (no parsing)")
    scratch=Path(tempfile.gettempdir()).resolve(strict=True)
    if scratch.is_relative_to(ctx["root"]) or scratch.is_relative_to(Path("/content/drive")):
        raise ValueError("Audit scratch must be local and outside the source campaign")
    with tempfile.TemporaryDirectory(prefix="m2-multi-audit-",dir=scratch) as directory:
        files=_AuditFiles(ctx["root"],directory,progress)
        checked=flow.inspect_cohort(ctx,number,audit_io=files,path_resolver=files.protected)
        files.unchanged()
    owner,expected=archive.expected_ids(number);evidence=checked["marker"]["input_evidence"]
    pubs,omitted=evidence["publications"],evidence["omitted_ids"]
    if (len(set(pubs))!=len(pubs) or len(set(omitted))!=len(omitted) or set(pubs)&set(omitted)
        or set(pubs)|set(omitted)!=set(expected) or set(checked["papers"])!=set(pubs)
        or any(r["mssv"]!=owner or r["arxiv_id"] not in expected for r in checked["records"])):
        raise ValueError("Cohort publication/version ownership mismatch")
    if progress:_plan_log(f"Cohort {number:04d}: verified in {time.monotonic()-started:.1f}s; {len(files.files)} source files / {files.source_bytes} bytes read")
    return checked


def _selected_cohorts(chosen,ctx,markers,frozen_numbers):
    """Explicit selection is a provenance choice, never an audit-error fallback."""
    desc=chosen if isinstance(chosen,dict) else {}
    start,end=ctx["definition"]["start_cohort"],ctx["definition"]["end_cohort"]
    selection=None
    if "include_cohorts" in desc:
        included=desc["include_cohorts"]
        if (not isinstance(included,list) or not included
            or any(type(n) is not int or not start<=n<=end for n in included)
            or len(set(included))!=len(included)):
            raise ValueError("include_cohorts must be a nonempty unique integer selection inside the source range")
        reasons=desc.get("exclusion_reasons",{})
        if not isinstance(reasons,dict):raise ValueError("Invalid exclusion_reasons mapping")
        normalized={}
        for key,reason in reasons.items():
            if (type(key) not in {str,int} or not str(key).isdigit()
                or not start<=int(key)<=end or int(key) in included
                or not isinstance(reason,str) or not reason.strip() or len(reason)>2048
                or str(int(key)) in normalized):
                raise ValueError("Invalid exclusion reason: select an omitted source cohort and a nonempty explanation")
            normalized[str(int(key))]=reason
        numbers=set(included)
        selection=dict(include_cohorts=sorted(numbers),exclusion_reasons=dict(sorted(normalized.items())))
        if frozen_numbers is not None and numbers!=frozen_numbers:
            raise ValueError("Frozen source selection differs from exported cohorts")
    else:
        if "exclusion_reasons" in desc:raise ValueError("exclusion_reasons requires include_cohorts")
        numbers=set(markers) if frozen_numbers is None else frozen_numbers
    missing=numbers-set(markers)
    if missing:raise ValueError(f"Selected completion receipts missing in {ctx['root']}: {sorted(missing)}")
    return sorted(numbers),selection


def preflight_cohort(ctx,number,*,progress=None):
    """Check indexed dependencies exist before any selected cohort's heavy audit.

    Receipt JSON is only an untrusted index here: paths remain protected, and the
    normal audit still verifies every checksum, native value and provenance.
    No attempt is reconstructed and no source or completion marker is written.
    """
    root=ctx["root"];seen=set()
    if progress:progress.mark(f"Cohort {number:04d}: dependency existence preflight")
    def required(path,within=root):
        try:
            path=_source_path(path,within,root)
            if path not in seen and not path.is_file():raise FileNotFoundError(str(path))
        except (FileNotFoundError,NotADirectoryError) as exc:
            raise ValueError(f"Cohort {number:04d}: required dependency missing or not a file: {path}") from exc
        seen.add(path)
        return path
    c=audit.read(required(root/"completed"/f"{number:04d}.json"))
    required(root/"inputs"/f"{number:04d}.json")
    required(root/c["metrics"])
    processed=required(root/c["processed"]);native_root=processed.parent
    proc=audit.read(processed)
    required(proc["attempt_path"],native_root)
    required(native_root/"b2_identity.json",native_root)
    required(native_root/"quality.json",native_root)
    if not isinstance(proc["checksums"],dict) or not proc["checksums"]:
        raise ValueError(f"Cohort {number:04d}: invalid dependency checksum index")
    for name in proc["checksums"]:required(native_root/name,native_root)


def sources(config,selected,*,frozen=None,progress=None):
    if not isinstance(selected,list):raise ValueError("Explicit source campaign list required")
    result={};receipts=[];seen=set();claimed=set();prepared=[]
    for chosen in selected:
        ctx=campaign_context(chosen,config,progress=progress);root=ctx["root"]
        frozen_numbers=None if frozen is None else {int(n) for s in frozen if s["campaign"]==str(root) for n in s["cohorts"]}
        if root in seen:raise ValueError("Duplicate source campaign")
        seen.add(root);markers={}
        for path in sorted((root/"completed").glob("*.json")):
            if not re.fullmatch(r"\d{4}\.json",path.name):raise ValueError("Unexpected completion marker name")
            n=int(path.stem)
            if not ctx["definition"]["start_cohort"]<=n<=ctx["definition"]["end_cohort"]:
                raise ValueError("Receipt outside source campaign range")
            markers[n]=path
        numbers,selection=_selected_cohorts(chosen,ctx,markers,frozen_numbers)
        overlap=claimed.intersection(numbers)
        if overlap:raise ValueError(f"Duplicate/conflicting cohort {min(overlap):04d}; select non-overlapping campaigns")
        claimed.update(numbers);prepared.append((ctx,markers,numbers,selection))
    # Fail missing dependencies anywhere in the selection before re-auditing the
    # first publication/Parquet payload. Unselected cohort payloads are untouched.
    for ctx,markers,numbers,selection in prepared:
        for n in numbers:preflight_cohort(ctx,n,progress=progress)
    for ctx,markers,numbers,selection in prepared:
        root=ctx["root"];marks={}
        for n in numbers:
            checked_cohort(ctx,n,progress=progress);marks[str(n)]=audit.sha(markers[n]);result[n]=ctx
        receipt=dict(campaign=str(root),definition_sha256=audit.sha(root/"definition.json"),
            profile_dir=ctx["config"]["profile_dir"],profile_sha256=ctx["definition"]["profile_sha256"],
            helper_sha256=ctx["profile"]["helper_sha256"],tools_commit=ctx["profile"]["tools_commit"],
            workflow=ctx["definition"]["workflow"],cohorts=marks,writer_lock_present=(root/".b2-writer.lock").exists())
        if selection is not None:receipt["source_selection"]=selection
        receipts.append(receipt)
    return result,receipts


def segments(numbers):
    out=[]
    for n in sorted(numbers):
        if not out or n!=out[-1][1]+1:out.append([n,n])
        else:out[-1][1]=n
    return out


def plan(config):
    with _PlanProgress() as progress:return _plan(config,progress)


def _plan(config,progress):
    verify(config);assignment,_=member(config)
    start,end=config["run_start_cohort"],config["run_end_cohort"]
    if type(start) is not int or type(end) is not int or not assignment["start_cohort"]<=start<=end<=assignment["end_cohort"]:
        raise ValueError("RUN range must be inside official member assignment")
    existing,receipts=sources(config,config.get("source_campaigns",[]),progress=progress)
    plans=[]
    explicit=config.get("run_campaigns",[])
    for first,last in segments(set(range(start,end+1))-set(existing)):
        cfg=native_config(config,first,last)
        progress.mark(f"validate M1 archive hashes and pending campaign: {first:04d}-{last:04d}")
        _plan_log(f"Chi tiết: Plan validating M1 inputs {first:04d}-{last:04d}; hashing archives can take time")
        p=flow.operate(cfg,"plan")
        if explicit and p["campaign"] not in explicit:raise ValueError("Selected run campaign differs from source/profile/range identity")
        plans.append(dict(start=first,end=last,**p))
    if explicit and set(explicit)!={p["campaign"] for p in plans}:raise ValueError("Stale/extra run campaign selection")
    value=dict(assignment=assignment,run_range=[start,end],sources=receipts,plans=plans,
        already_verified=sorted(set(range(start,end+1))&set(existing)),
        completed=sorted({n for p in plans for n in p["completed"]}|(set(range(start,end+1))&set(existing))),
        pending=sorted(n for p in plans for n in p["pending"]))
    value["plan_identity"]=digest(dict(profile=audit.sha(Path(config["profile_dir"])/"multi.json"),sources=receipts,
        range=[start,end],campaigns=[p["campaign"] for p in plans]))
    return value


def run(config):
    p=plan(config)
    if config.get("planned_run_identity") and config["planned_run_identity"]!=p["plan_identity"]:
        raise ValueError("Plan source/identity changed; review Plan again")
    for n in p["already_verified"]:print(f"Cohort {n:04d}: SKIPPED (verified)",file=__import__('sys').stderr,flush=True)
    for segment in p["plans"]:
        cfg=native_config(config,segment["start"],segment["end"])
        cfg["planned_campaign"]=segment["campaign"]
        if segment["campaign_exists"]:cfg["campaign"]=segment["campaign"]
        flow.operate(cfg,"resume" if segment["campaign_exists"] else "run")
    return plan(config)


def selected_sources(config):
    return [*config.get("source_campaigns",[]),*config.get("run_campaigns",[])]


def evidence_still_matches(receipts):
    for source in receipts:
        root=Path(source["campaign"])
        if audit.sha(root/"definition.json")!=source["definition_sha256"]:raise ValueError("Source definition changed during export")
        if audit.sha(Path(source["profile_dir"])/"workflow.json")!=source["profile_sha256"]:raise ValueError("Source profile changed during export")
        for number,h in source["cohorts"].items():
            if audit.sha(root/"completed"/f"{int(number):04d}.json")!=h:raise ValueError("Source completion receipt changed during export")


def build_export(config,*,tables=True):
    import pyarrow.parquet as pq
    profile=verify(config);assignment,shared=member(config)
    cohorts,receipts=sources(config,selected_sources(config))
    if not cohorts:raise ValueError("No verified completed cohorts to export")
    return write_export(config,assignment,shared,cohorts,receipts,profile,tables=tables)


def write_export(config,assignment,shared,cohorts,receipts,profile,*,tables=True):
    import pyarrow.parquet as pq
    events=[dict(path=str(p),sha256=audit.sha(p)) for s in receipts for p in sorted((Path(s["campaign"])/"events").glob("*/error.json"))]
    recipe=dict(format=WORKFLOW,assignment=assignment,sources=receipts,exporter=profile,tables=tables,events=events,
                partial_acknowledged=config.get("allow_partial_export") is True)
    # Source campaign locks are observations, not identity or permission to mutate old locks.
    for s in recipe["sources"]:s.pop("writer_lock_present",None)
    target=shared/assignment["student_id"]/("consolidated_exports" if tables else "multi_reports")/digest(recipe)[:24]
    target.parent.mkdir(parents=True,exist_ok=True)
    with b2.writer(target.parent):
        stage=target.parent/(".pending-"+uuid.uuid4().hex);stage.mkdir()
        tmp=tempfile.NamedTemporaryFile(prefix="m2-multi-",suffix=".sqlite",delete=False);tmp.close()
        db=sqlite3.connect(tmp.name)
        db.execute("CREATE TABLE pubs (id TEXT PRIMARY KEY)");db.execute("CREATE TABLE vers (id TEXT,v INT,PRIMARY KEY(id,v))")
        db.execute("CREATE TABLE elements (id TEXT PRIMARY KEY)")
        schemas=audit.arrow_schemas();writers={}
        counts=Counter();totals=Counter();table_counts=Counter();hashes={n:hashlib.sha256() for n in flow.TABLES}
        omissions=0;unresolved=[];usage=[];metrics=[]
        csv_file=(stage/"version_results.csv").open("w",encoding="utf8",newline="")
        errors_file=(stage/"m2_errors.csv").open("w",encoding="utf8",newline="")
        import csv
        fields=['cohort','arxiv_id','version','status','error','root']
        versions_writer=csv.DictWriter(csv_file,fieldnames=fields);versions_writer.writeheader()
        errors_writer=csv.DictWriter(errors_file,fieldnames=fields);errors_writer.writeheader()
        try:
            if tables:writers={n:pq.ParquetWriter(stage/f"{n}.parquet",s,compression="zstd") for n,s in schemas.items()}
            for n,ctx in sorted(cohorts.items()):
                checked=checked_cohort(ctx,n)
                try:
                    db.executemany("INSERT INTO pubs VALUES (?)",((a,) for a in checked["papers"]))
                    db.executemany("INSERT INTO vers VALUES (?,?)",((r["arxiv_id"],r["version"]) for r in checked["records"]))
                except sqlite3.IntegrityError as exc:raise ValueError("Duplicate publication/version; split unions forbidden") from exc
                stats=flow.statistics(checked["records"],checked["quality"]);counts.update(stats["statuses"])
                for k in ('versions','publications','raw_body_success_versions','gate_accepted_body_versions','quarantined_body_versions','eligible_body_versions'):
                    totals[k]+=stats[k]
                omissions+=len(checked["marker"]["input_evidence"]["omitted_ids"])
                unresolved.extend(checked["quality"]["unresolved_publications"])
                metrics.append(dict(cohort=n,**checked["metrics"]))
                if checked["external_bbl_usage"]:usage.append(dict(cohort=n,**checked["external_bbl_usage"]))
                for row in checked["records"]:
                    value=dict(cohort=n,**{k:row.get(k) for k in fields if k!='cohort'})
                    versions_writer.writerow(value)
                    if row['status'] not in {'success','empty_no_tex'}:errors_writer.writerow(value)
                for name,path in checked["tables"].items():
                    for batch in pq.ParquetFile(path).iter_batches(batch_size=4096):
                        rows=batch.to_pylist()
                        if name=='elements':
                            try:db.executemany("INSERT INTO elements VALUES (?)",((r['element_id'],) for r in rows))
                            except sqlite3.IntegrityError as exc:raise ValueError("Duplicate element ID") from exc
                        for row in rows:hashes[name].update(runner.encoded(row)+b'\n')
                        table_counts[name]+=batch.num_rows
                        if tables:writers[name].write_batch(batch)
        finally:
            for writer in writers.values():writer.close()
            csv_file.close();errors_file.close();db.close();os.unlink(tmp.name)
        included=sorted(cohorts);official=list(range(assignment['start_cohort'],assignment['end_cohort']+1));missing=sorted(set(official)-set(included))
        ready=not missing and not omissions and not unresolved and not(set(counts)-{'success','empty_no_tex'})
        if tables and not ready and config.get('allow_partial_export') is not True:
            raise ValueError('Partial/non-ready export requires explicit allow_partial_export=True')
        summary=dict(**totals,statuses=dict(counts),tables={n:table_counts[n] for n in schemas},
            included_cohorts=included,completed_cohorts=included,missing_cohorts=missing,requested_cohorts=official,
            processing_status='COMPLETE' if not missing else 'PARTIAL',dataset_ready=ready,
            release_label='FINAL' if ready else 'PARTIAL_WORKING_OUTPUT',omitted_publications=omissions,
            unresolved_publications=sorted(set(unresolved)),parser_sha=flow.PARSER_SHA,parser_fingerprint=flow.PARSER_FP,
            raw_body_success_fraction_all=totals['raw_body_success_versions']/totals['versions'] if totals['versions'] else None,
            raw_body_success_fraction_eligible=totals['raw_body_success_versions']/totals['eligible_body_versions'] if totals['eligible_body_versions'] else None,
            gate_accepted_fraction_all=totals['gate_accepted_body_versions']/totals['versions'] if totals['versions'] else None,
            cohort_metrics=metrics,external_bbl_usage=usage,
            performance_scope='original per-cohort measurements, not a cold end-to-end multi-run benchmark')
        errors=[]
        for event in events:
            p=Path(event['path'])
            if audit.sha(p)!=event['sha256']:raise ValueError('Source diagnostic changed during export')
            errors.append(dict(event=str(p),sha256=event['sha256'],error=audit.read(p)))
        summary['workflow_failures']=errors
        summary['failed_cohorts']=sorted({x['error']['cohort'] for x in errors if type(x['error'].get('cohort')) is int and x['error']['cohort'] in missing})
        validation=dict(native_receipts_reaudited=True,exact_table_values=True,schemas_valid=True,
            unique_publications=True,unique_versions=True,unique_element_ids=True,parser_calls=0,
            original_source_provenance_preserved=True,table_digests={n:h.hexdigest() for n,h in hashes.items()},
            source_verification_scope='durable original archive/input/native receipts; no claim to rehash absent original archives',
            dataset_ready=ready)
        for name,schema in schemas.items():
            if tables and (pq.read_schema(stage/f'{name}.parquet')!=schema
                or pq.ParquetFile(stage/f'{name}.parquet').metadata.num_rows!=table_counts[name]
                or flow.table_digest(stage/f'{name}.parquet')!=hashes[name].hexdigest()):raise ValueError('Export schema/count/value mismatch')
        evidence_still_matches(receipts)
        manifest=dict(format='m2-consolidated-member-v1',assignment=assignment,recipe=recipe,
            included_cohorts=included,missing_cohorts=missing,table_export=tables,
            parser_sha=flow.PARSER_SHA,parser_fingerprint=flow.PARSER_FP,
            dataset_ready=ready,release_label=summary['release_label'])
        for name,value in [('benchmark_summary.json',summary),('export_manifest.json',manifest),('validation_report.json',validation)]:
            (stage/name).write_bytes(runner.encoded(value))
        flow.seal(stage);flow.publish_directory(stage,target)
        return dict(report=str(target),summary=summary)


def audit_export(path,config):
    """Independently re-audit source native receipts and exact exported rows; no writes."""
    import pyarrow.parquet as pq
    root=archive.no_links(Path(path).resolve(strict=True));summary=flow.verify_snapshot(root)
    manifest=audit.read(root/'export_manifest.json');recipe=manifest['recipe']
    assignment,shared=member(config)
    if (manifest.get('format')!='m2-consolidated-member-v1' or manifest['assignment']!=assignment
        or not manifest['table_export'] or root.parent!=shared/assignment['student_id']/'consolidated_exports'
        or root.name!=digest(recipe)[:24]):raise ValueError('Invalid consolidated member snapshot identity')
    current=verify(config)
    if recipe['exporter']!=current:raise ValueError('Incompatible exporter identity')
    selected=[]
    for source in recipe['sources']:
        desc=dict(campaign=source['campaign'],profile_dir=source['profile_dir'])
        if 'source_selection' in source:desc.update(source['source_selection'])
        selected.append(desc)
    cohorts,receipts=sources(config,selected,frozen=recipe["sources"])
    # A running source may have added receipts: this snapshot intentionally freezes its original selection.
    recorded={int(n):s for s in recipe['sources'] for n in s['cohorts']}
    cohorts={n:ctx for n,ctx in cohorts.items() if n in recorded}
    evidence_still_matches(recipe['sources'])
    actual_sources={s['campaign']:s for s in receipts}
    for source in recipe['sources']:
        actual=actual_sources[source['campaign']]
        for key in ('definition_sha256','profile_dir','profile_sha256','helper_sha256','tools_commit','workflow'):
            if source[key]!=actual[key]:raise ValueError('Export source provenance differs')
        if source.get('source_selection')!=actual.get('source_selection'):
            raise ValueError('Export source selection differs')
        if any(actual['cohorts'].get(n)!=h for n,h in source['cohorts'].items()):raise ValueError('Export source receipt differs')
    if sorted(cohorts)!=manifest['included_cohorts'] or summary['included_cohorts']!=sorted(cohorts):raise ValueError('Export coverage differs')
    counts=Counter();totals=Counter();hashes={n:hashlib.sha256() for n in flow.TABLES};sizes=Counter();omitted=0;unresolved=[];usages=[]
    for n,ctx in sorted(cohorts.items()):
        c=checked_cohort(ctx,n);stats=flow.statistics(c['records'],c['quality']);counts.update(stats['statuses'])
        for k in ('versions','publications','raw_body_success_versions','gate_accepted_body_versions','quarantined_body_versions','eligible_body_versions'):totals[k]+=stats[k]
        omitted+=len(c['marker']['input_evidence']['omitted_ids']);unresolved.extend(c['quality']['unresolved_publications'])
        if c['external_bbl_usage']:usages.append(dict(cohort=n,**c['external_bbl_usage']))
        for name,path in c['tables'].items():
            for batch in pq.ParquetFile(path).iter_batches(batch_size=4096):
                sizes[name]+=batch.num_rows
                for row in batch.to_pylist():hashes[name].update(runner.encoded(row)+b'\n')
    official=set(range(assignment['start_cohort'],assignment['end_cohort']+1));missing=sorted(official-set(cohorts))
    ready=not missing and not omitted and not unresolved and not(set(counts)-{'success','empty_no_tex'})
    if (any(summary.get(k)!=v for k,v in totals.items()) or summary['statuses']!=dict(counts)
        or summary['missing_cohorts']!=missing or manifest['missing_cohorts']!=missing
        or summary['omitted_publications']!=omitted or summary['unresolved_publications']!=sorted(set(unresolved))
        or summary['external_bbl_usage']!=usages or summary['dataset_ready']!=ready or manifest['dataset_ready']!=ready
        or summary['release_label']!=('FINAL' if ready else 'PARTIAL_WORKING_OUTPUT')
        or manifest['release_label']!=summary['release_label']):raise ValueError('Export summary differs from native receipts')
    expected_summary=dict(processing_status='COMPLETE' if not missing else 'PARTIAL',
        requested_cohorts=sorted(official),completed_cohorts=sorted(cohorts),
        parser_sha=flow.PARSER_SHA,parser_fingerprint=flow.PARSER_FP,
        raw_body_success_fraction_all=totals['raw_body_success_versions']/totals['versions'] if totals['versions'] else None,
        raw_body_success_fraction_eligible=totals['raw_body_success_versions']/totals['eligible_body_versions'] if totals['eligible_body_versions'] else None,
        gate_accepted_fraction_all=totals['gate_accepted_body_versions']/totals['versions'] if totals['versions'] else None)
    if any(summary.get(k)!=v for k,v in expected_summary.items()):raise ValueError('Export metrics/coverage identity differs')
    if manifest.get('parser_sha')!=flow.PARSER_SHA or manifest.get('parser_fingerprint')!=flow.PARSER_FP:
        raise ValueError('Export parser identity differs')
    expected_errors=[]
    for event in recipe.get('events',[]):
        p=Path(event['path'])
        if audit.sha(p)!=event['sha256']:raise ValueError('Export source diagnostic differs')
        expected_errors.append(dict(event=str(p),sha256=event['sha256'],error=audit.read(p)))
    if summary.get('workflow_failures')!=expected_errors:raise ValueError('Export diagnostics differ')
    failed=sorted({x['error']['cohort'] for x in expected_errors if type(x['error'].get('cohort')) is int and x['error']['cohort'] in missing})
    if summary.get('failed_cohorts')!=failed:raise ValueError('Export failed cohort accounting differs')
    validation=audit.read(root/'validation_report.json')
    if validation.get('table_digests')!={n:h.hexdigest() for n,h in hashes.items()} or validation.get('dataset_ready')!=ready:
        raise ValueError('Export validation differs from native evidence')
    for name,schema in audit.arrow_schemas().items():
        file=root/f'{name}.parquet'
        if (pq.read_schema(file)!=schema or pq.ParquetFile(file).metadata.num_rows!=sizes[name]
            or summary['tables'][name]!=sizes[name] or flow.table_digest(file)!=hashes[name].hexdigest()):raise ValueError('Export Parquet differs from native receipts')
    return dict(path=root,summary=summary,assignment=assignment,manifest=manifest)


def group_export(config):
    """Optional explicit aggregation of four new independently audited member exports."""
    import pyarrow.parquet as pq
    verify(config);_,shared=member(config);chosen=config.get('member_snapshots',[])
    if len(chosen)!=4 or len({str(Path(p).resolve()) for p in chosen})!=4:raise ValueError('Select four distinct consolidated member snapshots')
    checked=[]
    for path in chosen:
        manifest=audit.read(Path(path)/'export_manifest.json');a=manifest['assignment']
        checked.append(audit_export(path,dict(config,student_id=a['student_id'],member_slot=a['member_slot'])))
    if {c['assignment']['member_slot'] for c in checked}!={1,2,3,4}:raise ValueError('Four official members required')
    checked.sort(key=lambda c:c['assignment']['member_slot'])
    ready=all(c['summary']['dataset_ready'] for c in checked)
    if not ready and config.get('allow_partial_export') is not True:raise ValueError('Group partial export needs acknowledgement')
    recipe=dict(format='m2-multi-group-v1',members=[dict(path=str(c['path']),sha256=audit.sha(c['path']/'checksums.json')) for c in checked])
    target=shared/'GROUP_CONSOLIDATED'/digest(recipe)[:24];target.parent.mkdir(parents=True,exist_ok=True)
    with b2.writer(target.parent):
        stage=target.parent/('.pending-'+uuid.uuid4().hex);stage.mkdir();writers={};table_counts=Counter();counts=Counter();totals=Counter()
        hashes={n:hashlib.sha256() for n in flow.TABLES}
        tmp=tempfile.NamedTemporaryFile(suffix='.sqlite',delete=False);tmp.close();db=sqlite3.connect(tmp.name)
        db.execute('CREATE TABLE ids (id TEXT PRIMARY KEY)')
        try:
            writers={n:pq.ParquetWriter(stage/f'{n}.parquet',s,compression='zstd') for n,s in audit.arrow_schemas().items()}
            for c in checked:
                s=c['summary'];counts.update(s['statuses'])
                for k in ('versions','publications','raw_body_success_versions','gate_accepted_body_versions','quarantined_body_versions','eligible_body_versions','omitted_publications'):totals[k]+=s[k]
                for name in flow.TABLES:
                    for batch in pq.ParquetFile(c['path']/f'{name}.parquet').iter_batches(batch_size=4096):
                        if name=='elements':
                            try:db.executemany('INSERT INTO ids VALUES (?)',((r['element_id'],) for r in batch.to_pylist()))
                            except sqlite3.IntegrityError as exc:raise ValueError('Duplicate group element ID') from exc
                        for row in batch.to_pylist():hashes[name].update(runner.encoded(row)+b'\n')
                        writers[name].write_batch(batch);table_counts[name]+=batch.num_rows
        finally:
            for w in writers.values():w.close()
            db.close();os.unlink(tmp.name)
        included=sorted(n for c in checked for n in c['summary']['included_cohorts'])
        for name,schema in audit.arrow_schemas().items():
            if pq.read_schema(stage/f'{name}.parquet')!=schema or flow.table_digest(stage/f'{name}.parquet')!=hashes[name].hexdigest():raise ValueError('Group table mismatch')
        summary=dict(**totals,statuses=dict(counts),tables=dict(table_counts),included_cohorts=included,
            missing_cohorts=sorted(set(range(1,201))-set(included)),dataset_ready=ready,
            release_label='FINAL' if ready else 'PARTIAL_WORKING_OUTPUT',members=recipe['members'],
            parser_sha=flow.PARSER_SHA,parser_fingerprint=flow.PARSER_FP)
        for c in checked:
            if audit.sha(c['path']/'checksums.json')!=next(x['sha256'] for x in recipe['members'] if x['path']==str(c['path'])):raise ValueError('Member changed during aggregation')
        for name,value in [('benchmark_summary.json',summary),('group_summary.json',summary),('validation_report.json',dict(native_reaudited=True,streamed=True,dataset_ready=ready)),('export_manifest.json',recipe)]:
            (stage/name).write_bytes(runner.encoded(value))
        flow.seal(stage);flow.publish_directory(stage,target)
        return dict(report=str(target),summary=summary)


def operate(config,action):
    if action=='plan':return plan(config)
    if action in {'run','resume'}:return run(config)
    if action=='report':return build_export(config,tables=False)
    if action=='consolidate':return build_export(config)
    if action=='group_finalize':return group_export(config)
    if action=='audit':return audit_export(config['export_path'],config)['summary']
    raise ValueError('Unknown multi-run operation')



def _stop_logged_process(process,timeout=3):
    """Reap only this invocation's process tree, with bounded terminate/kill waits."""
    import psutil
    import signal
    try:children=psutil.Process(process.pid).children(recursive=True)
    except psutil.NoSuchProcess:children=[]
    def stop(hard):
        if os.name!='nt':
            try:os.killpg(process.pid,signal.SIGKILL if hard else signal.SIGTERM)
            except ProcessLookupError:pass
        else:
            for child in reversed(children):
                try:child.kill() if hard else child.terminate()
                except psutil.NoSuchProcess:pass
            if process.poll() is None:process.kill() if hard else process.terminate()
    stop(False)
    try:process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        stop(True);process.wait(timeout=timeout)
    _,alive=psutil.wait_procs(children,timeout=timeout)
    for child in alive:
        try:child.kill()
        except psutil.NoSuchProcess:pass
    _,alive=psutil.wait_procs(alive,timeout=timeout)
    if alive:raise RuntimeError(f"Helper descendants did not exit: {[p.pid for p in alive]}")


def publish_command_logs(local_dir,drive_dir):
    """Publish audit logs after child exit; never overwrite existing Drive files."""
    local_dir=Path(local_dir);drive_dir=Path(drive_dir)
    receipt=audit.read(local_dir/'receipt.json')
    if receipt.get('format')!='m2-command-logs-v1' or set(receipt['files'])!={'stdout.json','stderr.log'}:
        raise ValueError('Invalid invocation log receipt')
    tag=receipt['tag']
    if not re.fullmatch(r'[a-z_]+-[0-9a-f]{32}',tag):raise ValueError('Invalid invocation log tag')
    hashes=dict(receipt['files'])
    for name,h in hashes.items():
        if audit.sha(local_dir/name)!=h:raise ValueError(f'Local invocation log checksum mismatch: {name}')
    hashes['receipt.json']=audit.sha(local_dir/'receipt.json')
    if not drive_dir.is_dir():raise ValueError(f'Existing Drive log directory missing; local logs preserved: {drive_dir}')
    names={'stdout.json':tag+'.stdout.json','stderr.log':tag+'.stderr.log','receipt.json':tag+'.logs.json'}
    def copy_checked(source,target,h):
        if not target.exists():
            with source.open('rb') as src,target.open('xb') as dst:
                shutil.copyfileobj(src,dst,1024**2)
        if audit.sha(target)!=h:raise ValueError(f'Drive log checksum mismatch; preserve both copies: {target}')
    for name,h in hashes.items():copy_checked(local_dir/name,drive_dir/names[name],h)
    marker=dict(format='m2-command-logs-complete-v1',files={names[n]:h for n,h in hashes.items()})
    data=runner.encoded(marker);target=drive_dir/(tag+'.logs_complete.json')
    if not target.exists():
        with target.open('xb') as stream:stream.write(data)
    if target.read_bytes()!=data:raise ValueError('Drive log completion marker mismatch')
    return dict(stdout=str(drive_dir/names['stdout.json']),stderr=str(drive_dir/names['stderr.log']),marker=str(target))


def run_logged_command(command,*,cwd,env,local_dir,drive_dir,tag,display=print):
    """Keep all Drive logging out of the live stderr/heartbeat path.

    Interrupted captures stay local for explicit later publication. No background
    uploader and no native receipt/checkpoint mutation is involved.
    """
    import psutil  # Check the process-cleanup dependency before spawning anything.
    if not re.fullmatch(r'[a-z_]+-[0-9a-f]{32}',tag):raise ValueError('Invalid invocation log tag')
    local_dir=Path(local_dir).resolve()
    if local_dir.is_relative_to(Path('/content/drive')):raise ValueError('Invocation logs must spool locally')
    local_dir.mkdir(parents=True,exist_ok=False)
    process=None;failure=None;failure_tb=None;code=None
    with (local_dir/'stdout.json').open('xb') as out,(local_dir/'stderr.log').open('xb') as err:
        try:
            process=subprocess.Popen(command,cwd=cwd,env=env,stdout=out,stderr=subprocess.PIPE,
                start_new_session=os.name!='nt')
            for line in process.stderr:
                err.write(line);err.flush()  # local disk only; preserve raw bytes before display
                text=line.decode('utf8',errors='replace').rstrip('\r\n')
                if text.startswith(('Cohort ','Chi tiết:')):display(text,flush=True)
            code=process.wait()
        except BaseException as exc:
            failure=exc;failure_tb=exc.__traceback__
            if process is not None:
                _stop_logged_process(process)
                code=process.returncode
                err.write(process.stderr.read());err.flush()
        finally:
            if process is not None and process.stderr is not None:process.stderr.close()
    receipt=dict(format='m2-command-logs-v1',tag=tag,command=list(map(str,command)),cwd=str(cwd),
        parser_sha=flow.PARSER_SHA,parser_fingerprint=flow.PARSER_FP,
        helper_sha256=audit.sha(Path(__file__)),return_code=code,interrupted=isinstance(failure,KeyboardInterrupt),
        exception_type=None if failure is None else type(failure).__name__,
        files={n:audit.sha(local_dir/n) for n in ('stdout.json','stderr.log')})
    with (local_dir/'receipt.json').open('xb') as stream:stream.write(runner.encoded(receipt))
    if failure is not None:
        display(f'Chi tiết: Helper stopped; local audit logs: {local_dir}; no background Drive sync',flush=True)
        raise failure.with_traceback(failure_tb)
    display(f'Chi tiết: Helper exited ({code}); syncing audit logs to Drive; local copy: {local_dir}',flush=True)
    published=publish_command_logs(local_dir,drive_dir)
    return dict(return_code=code,local_dir=str(local_dir),**published)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['freeze','plan','run','resume','report','consolidate','audit','group_finalize'])
    p.add_argument('--profile-dir');p.add_argument('--tools-commit');p.add_argument('--local-development',action='store_true');p.add_argument('--config')
    a=p.parse_args()
    if a.action=='freeze':
        if not a.profile_dir:p.error('freeze needs --profile-dir')
        result=freeze(a.profile_dir,a.tools_commit,local_development=a.local_development)
    else:
        if not a.config:p.error('operation needs --config')
        result=operate(audit.read(a.config),a.action)
    print(json.dumps(result,ensure_ascii=False,default=str))


if __name__=='__main__':main()
