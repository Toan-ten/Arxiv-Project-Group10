"""Read M1 cohort archives: pinned triplets, safe bounded extraction, input receipts.

Used by ``scripts/m2_final_export.py``. Only regular files are extracted, paths stay
inside the scratch root, and every extracted corpus is checked against the M1
manifest (publication ids, owner, checksums) before it is parsed.
"""
from __future__ import annotations
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile
import uuid

from scripts import m2_b2_release as b2, m2_b2_audit as audit
from src.m2 import runner

SELF = "scripts/m2_archives.py"
RANGES = "config/group10_id_ranges.json"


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


def archive_item(root,item):
    number=item["number"];owner,ids=expected_ids(number)
    name=f"cohort_{number:04d}_corpus";archive=safe(root,item["archive"])
    if archive.name!=name+".tar.gz" or not re.fullmatch(r"[0-9a-f]{64}",item["sha256"]):
        raise ValueError("Wrong archive/cohort catalog identity")
    if not archive.is_file() or audit.sha(archive)!=item["sha256"]:raise ValueError(f"Archive checksum mismatch: {archive}")
    files=item.get("sidecars",{})
    if item.get("checksum_authority")!="M1_triplet":raise ValueError("Wrong archive checksum authority")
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
    if set(ids)!=set(audit.read(archive_root/f"cohort_{number:04d}_corpus.manifest.json")["included_ids"]):
        raise ValueError("Archive publication inventory differs from M1 sidecar")
    for _,_,version,directory,record in rows:audit.inspect_input(directory,version,record,runner)
    return dict(input_fingerprint=runner.source_fingerprint(corpus)[0],publications=ids,
                versions=len(rows),omitted_ids=[a for a in expected if a not in ids])


def materialize(ctx,spec):
    number=spec["number"];item=ctx["items"][number]
    archive,_,_=archive_item(ctx["archives"],item)
    target=ctx["scratch"]/f"cohort_{number:04d}_corpus"
    receipt=ctx["root"]/"inputs"/f"{number:04d}.json"
    if target.exists():
        if not receipt.exists():raise ValueError("Unverified extracted input; preserve and review")
        actual=validate_corpus(target,number,item,ctx["archives"])
    else:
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
