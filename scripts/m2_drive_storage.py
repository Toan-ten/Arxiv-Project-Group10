"""Local POSIX/Windows staging and immutable Drive objects; no mounted writes.

Drive inventory is by physical ID. Publication creates files only under an
explicit existing folder ID; no folder creation, overwrite, merge or deletion.
"""
from __future__ import annotations
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tarfile
import uuid

FORMAT="m2-local-capsule-v1"


def encoded(value):return json.dumps(value,sort_keys=True,ensure_ascii=False,indent=2,allow_nan=False).encode("utf8")
def sha(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda:f.read(1024*1024),b""):h.update(block)
    return h.hexdigest()


def require_local(path):
    """Reject FUSE/network/shortcut write targets before creating any directory."""
    p=Path(path).absolute()
    if ".." in p.parts:raise ValueError("Local write root cannot contain parent traversal")
    if any(x.is_symlink() or getattr(x,"is_junction",lambda:False)() for x in [p,*p.parents]):
        raise ValueError("Local write root cannot contain symlinks/junctions")
    if sys.platform.startswith("linux"):
        mounts=[]
        for line in Path("/proc/self/mountinfo").read_text().splitlines():
            a,b=line.split(" - ",1);mp=a.split()[4].replace("\\040"," ")
            if p.is_relative_to(mp):mounts.append((len(mp),b.split()[0]))
        fs=max(mounts)[1] if mounts else None
        if fs not in {"overlay","ext4","ext3","ext2","xfs","btrfs","tmpfs"} or p.is_relative_to("/content/drive"):
            raise ValueError(f"Native writes require local runtime storage, not Drive/FUSE/network: {p}")
    elif os.name=="nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(p.anchor)!=3:
            raise ValueError("Native writes require a fixed local disk")
    else:raise ValueError("Unqualified local storage platform")
    return p


def local_inventory(base):
    base=require_local(base);files={}
    for p in sorted(base.rglob("*")):
        if p.is_symlink() or getattr(p,"is_junction",lambda:False)():raise ValueError("Link in local capsule")
        rel=p.relative_to(base).as_posix()
        if rel.split("/",1)[0] in {"scratch","capsules"}:continue
        if p.is_file():
            if p.name in {".writer.lock",".b2-writer.lock"}:raise ValueError("Active/interrupted writer lock; preserve and review")
            if any(x.startswith(".pending-") or ".restoring-" in x for x in p.relative_to(base).parts) or p.suffix==".tmp":raise ValueError("Uncommitted local staging file")
            files[rel]=dict(sha256=sha(p),bytes=p.stat().st_size)
    return files


def capsule(base,destination,identity,*,audit_completed):
    """Seal only while idle, after receipt audits; incomplete attempts remain explicit."""
    base=require_local(base);destination=require_local(destination)
    if destination.is_relative_to(base):raise ValueError("Capsule must be outside its source tree")
    accepted=audit_completed()  # strict native receipt/schema/provenance checks, never fake READY
    files=local_inventory(base)
    manifest=dict(format=FORMAT,restore_root=str(base),identity=identity,files=files,verified_cohorts=accepted)
    destination.parent.mkdir(parents=True,exist_ok=True)
    import shutil
    if shutil.disk_usage(destination.parent).free < sum(v["bytes"] for v in files.values())*1.02+1024*1024:
        raise ValueError("Insufficient local disk for a safe capsule; no cleanup/overwrite performed")
    with destination.open("xb") as output:
        with tarfile.open(fileobj=output,mode="w:gz") as t:
            raw=encoded(manifest);info=tarfile.TarInfo("CAPSULE.json");info.size=len(raw);t.addfile(info,io.BytesIO(raw))
            for name in files:t.add(base/name,arcname="files/"+name,recursive=False)
        output.flush();os.fsync(output.fileno())
    if files!=local_inventory(base):raise ValueError("Local artifacts changed while sealing; capsule is not publishable")
    inspect_capsule(destination,identity=identity,restore_root=base)
    return dict(path=str(destination),sha256=sha(destination),bytes=destination.stat().st_size,manifest=manifest)


def inspect_capsule(path,*,identity,restore_root):
    with tarfile.open(path,"r:gz") as t:
        members=t.getmembers();names=[m.name for m in members]
        if len(names)!=len(set(names)) or "CAPSULE.json" not in names:raise ValueError("Duplicate/missing capsule members")
        for m in members:
            p=PurePosixPath(m.name)
            if not m.isfile() or p.is_absolute() or ".." in p.parts or ":" in m.name or "\\" in m.name:raise ValueError("Unsafe capsule member")
        manifest=json.load(t.extractfile("CAPSULE.json"))
        if manifest.get("format")!=FORMAT or manifest.get("identity")!=identity or manifest.get("restore_root")!=str(Path(restore_root).absolute()):
            raise ValueError("Capsule parser/tools/source identity or absolute restore root differs")
        expected={"CAPSULE.json",*("files/"+n for n in manifest["files"])}
        if set(names)!=expected:raise ValueError("Capsule file inventory differs")
        for n,item in manifest["files"].items():
            m=t.getmember("files/"+n);h=hashlib.sha256()
            with t.extractfile(m) as f:
                for b in iter(lambda:f.read(1024*1024),b""):h.update(b)
            if m.size!=item["bytes"] or h.hexdigest()!=item["sha256"]:raise ValueError("Capsule checksum mismatch")
        return manifest


def restore(path,base,identity):
    """Restore exact absolute paths, never overwrite an existing runtime directory."""
    base=require_local(base);manifest=inspect_capsule(path,identity=identity,restore_root=base)
    if base.exists():raise ValueError("Restore destination exists; no overwrite or automatic merging")
    stage=base.with_name(base.name+".restoring-"+uuid.uuid4().hex);stage.mkdir(parents=True)
    with tarfile.open(path,"r:gz") as t:
        for n in manifest["files"]:
            out=stage/n
            if not out.resolve().is_relative_to(stage.resolve()):raise ValueError("Restore path escapes local root")
            out.parent.mkdir(parents=True,exist_ok=True)
            with out.open("xb") as f, t.extractfile("files/"+n) as src:
                for b in iter(lambda:src.read(1024*1024),b""):f.write(b)
    if local_inventory(stage)!=manifest["files"]:raise ValueError("Restored bytes differ; staging preserved")
    # Runtime-local rename only. Drive publication never uses os.replace/mkdir.
    stage.rename(base)
    return manifest


class DriveObjects:
    """Google API transport: all operations address IDs, never mounted paths."""
    FIELDS="id,name,mimeType,parents,size,md5Checksum,sha256Checksum,createdTime,modifiedTime,version,shortcutDetails,appProperties"
    def __init__(self,service):self.service=service
    def get(self,id):
        if not re.fullmatch(r"[A-Za-z0-9_-]+",id):raise ValueError("Invalid Drive file ID")
        return self.service.files().get(fileId=id,fields=self.FIELDS,supportsAllDrives=True).execute()
    def children(self,parent):
        if not re.fullmatch(r"[A-Za-z0-9_-]+",parent):raise ValueError("Invalid Drive parent ID")
        rows=[];token=None;seen=set()
        while True:
            page=self.service.files().list(q=f"'{parent}' in parents and trashed=false",fields=f"nextPageToken,incompleteSearch,files({self.FIELDS})",
                pageSize=1000,pageToken=token,supportsAllDrives=True,includeItemsFromAllDrives=True).execute()
            if page.get("incompleteSearch"):raise ValueError("Incomplete Drive search")
            rows.extend(page.get("files",[]));token=page.get("nextPageToken")
            if not token:break
            if token in seen:raise ValueError("Drive pagination loop")
            seen.add(token)
        if len({r['id'] for r in rows})!=len(rows):raise ValueError("Duplicate object IDs in Drive listing")
        return rows
    def read_json(self,id):
        data=self.service.files().get_media(fileId=id,supportsAllDrives=True).execute()
        return json.loads(data)
    def create_capsule(self,parent,path,properties):
        from googleapiclient.http import MediaFileUpload
        media=MediaFileUpload(str(path),mimetype="application/gzip",resumable=True,chunksize=8*1024*1024)
        request=self.service.files().create(body=dict(name=Path(path).name,parents=[parent],appProperties=properties),
            media_body=media,fields=self.FIELDS,supportsAllDrives=True)
        result=None
        while result is None:_,result=request.next_chunk()
        return result
    def download(self,id,path):
        from googleapiclient.http import MediaIoBaseDownload
        path=require_local(path)
        with path.open("xb") as f:
            reader=MediaIoBaseDownload(f,self.service.files().get_media(fileId=id,supportsAllDrives=True));done=False
            while not done:_,done=reader.next_chunk()


def collect_inventory(drive,parent,student="24120035",*,checkpoints=False):
    """READ ONLY; preserve IDs and duplicate names rather than collapse paths."""
    root=drive.get(parent)
    if root["mimeType"]!="application/vnd.google-apps.folder":raise ValueError("Inventory parent must be a folder ID")
    if root["name"]!="subset_runs":
        roots=[r for r in drive.children(parent) if r["name"]=="subset_runs" and r["mimeType"]==root["mimeType"]]
        if len(roots)!=1:raise ValueError(f"Select exact subset_runs ID; candidates: {[r['id'] for r in roots]}")
        root=roots[0];parent=root['id']
    members=[r for r in drive.children(parent) if r["name"]==student and r["mimeType"]==root["mimeType"]]
    reports=[]
    for member in members:
        pending=[(member["id"],"")];seen=set();objects=[];checkpoint_results=[]
        while pending:
            id,logical=pending.pop()
            if id in seen:raise ValueError("Drive directory cycle or repeated ownership")
            seen.add(id)
            for item in drive.children(id):
                row=dict(item,parent_id=id,logical_path=(logical+"/"+item["name"]).lstrip("/"));objects.append(row)
                if len(objects)>50000:raise ValueError("Inventory object budget exceeded")
                if item["mimeType"]==root["mimeType"]:pending.append((item['id'],row['logical_path']))
                elif checkpoints and item['name']=='result.json':
                    envelope=drive.read_json(item['id']);payload=envelope['payload']
                    if hashlib.sha256(encoded(payload)).hexdigest()!=envelope['sha256']:raise ValueError(f"Checkpoint checksum mismatch: {item['id']}")
                    checkpoint_results.append(dict(file_id=item['id'],sha256=envelope['sha256'],versions=[{k:r.get(k) for k in ('arxiv_id','version','status')} for r in payload['versions']]))
        by_name={}
        for row in objects:by_name.setdefault((row['parent_id'],row['name']),[]).append(row['id'])
        reports.append(dict(folder=member,objects=objects,checkpoints=checkpoint_results,
            duplicate_children=[dict(parent_id=p,name=n,ids=ids) for (p,n),ids in by_name.items() if len(ids)>1],
            completed_markers=[r for r in objects if re.search(r"(^|/)completed/[0-9]{4}\.json$",r['logical_path'])],
            writer_locks=[r for r in objects if r['name'] in {'.writer.lock','.b2-writer.lock'}]))
    return dict(format='m2-drive-readonly-inventory-v1',root=root,student_id=student,physical_member_folders=len(members),folders=reports,
        assessment='No automatic merge/recovery; result.json checksums alone do not certify a cohort. Native definitions, own-version evidence, schemas, Parquet and final receipts require separate validation.')


def publication_target(drive,parent,inventory=None):
    protected=set()
    if inventory:
        protected.add(inventory["root"]["id"])
        for group in inventory["folders"]:
            protected.add(group["folder"]["id"])
            protected.update(item["id"] for item in group["objects"])
    pending=[parent];seen=set()
    while pending:
        id=pending.pop()
        if id in protected or id in seen or len(seen)>64:raise ValueError("Publication target overlaps quarantined/existing campaign storage")
        seen.add(id);node=drive.get(id)
        if (node["mimeType"]!="application/vnd.google-apps.folder" or node["name"] in {"subset_runs","checkpoints","profiles","results","completed"}
            or node["name"].startswith("native-")):
            raise ValueError("Choose an existing publication folder outside native campaigns/quarantined subset_runs")
        pending.extend(node.get("parents",[]))
    return drive.get(parent)


def publish_capsule(drive,parent,sealed,*,inventory=None):
    """Create-only publication; no retries after an uncertain create, no overwrite."""
    folder=publication_target(drive,parent,inventory)
    if folder['mimeType']!='application/vnd.google-apps.folder':raise ValueError('Publication parent is not a folder ID')
    p=Path(sealed['path']);manifest=sealed['manifest']
    inspect_capsule(p,identity=manifest['identity'],restore_root=manifest['restore_root'])
    if sha(p)!=sealed['sha256']:raise ValueError('Local capsule changed before upload')
    properties=dict(m2format=FORMAT,m2sha256=sealed['sha256'],m2student=manifest['identity']['student_id'],m2tools=manifest['identity'].get('tools_sha',''))
    remote=drive.create_capsule(parent,p,properties)
    actual=drive.get(remote['id'])
    h=hashlib.md5()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    if (actual.get('parents')!=[parent] or int(actual.get('size',-1))!=sealed['bytes']
        or actual.get('md5Checksum')!=h.hexdigest() or actual.get('appProperties')!=properties):
        raise ValueError('Remote publication verification failed; preserve remote file, do not retry automatically')
    if actual.get('sha256Checksum')!=sealed['sha256']:raise ValueError('Remote server SHA256 missing or differs; preserve file, publication unverified')
    return dict(file_id=actual['id'],parent_id=parent,sha256=sealed['sha256'],bytes=sealed['bytes'],verified_cohorts=manifest['verified_cohorts'])



def main():
    import argparse
    p=argparse.ArgumentParser(description="Read-only physical Drive inventory; never repairs or merges folders")
    p.add_argument("action",choices=["inventory"]);p.add_argument("--parent-id",required=True)
    p.add_argument("--student-id",default="24120035");p.add_argument("--output",required=True)
    p.add_argument("--checkpoints",action="store_true",help="Also read result.json by file ID and verify envelope SHA256")
    args=p.parse_args()
    import google.auth
    from googleapiclient.discovery import build
    credentials,_=google.auth.default(scopes=["https://www.googleapis.com/auth/drive.readonly"])
    result=collect_inventory(DriveObjects(build("drive","v3",credentials=credentials,cache_discovery=False)),args.parent_id,args.student_id,checkpoints=args.checkpoints)
    out=require_local(args.output)
    with out.open("xb") as f:f.write(encoded(result))
    print(f"Read-only inventory: {result['physical_member_folders']} physical folders; {out}")


if __name__=="__main__":main()
