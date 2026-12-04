"""Live archive -> frozen parser -> partial export -> durable verified receipts.

No A/B sample required. Only the coordinator touches durable storage; parser
workers use local scratch. Old production outputs/profiles remain untouched.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, wait, FIRST_COMPLETED
from contextlib import contextmanager
import csv
import gzip
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess
import tarfile
import tempfile
import time
import threading
import uuid
import zipfile

from src.m2 import runner
from src.m2.execution import VersionExecutor, call_with_timeout
from src.m2.latex import Gatherer, ParseError
from scripts import m2_b2_workflow as archive, m2_b2_coverage as coverage, m2_b2_release as release
from scripts import m2_final_export as external, m2_colab_benchmark as discovery
from scripts import m2_coverage_first as cf
from scripts.m2_best_effort import recover_body, sha

PARSER_SHA='7c1482b5006eadf09f37575dc276cb92336ebc8e'
PARSER_FP='94b3cdd49f7d6a482f0fa0d406d2ad65fb135a7ccfd9221a70bb220f465ffa46'
WORKFLOW='coverage-first-failsoft-v2'
REPO=Path(__file__).resolve().parents[1]


def read(path):return json.loads(Path(path).read_bytes())
def encoded(value):return runner.encoded(value)
def filehash(path):
    import hashlib
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        while chunk:=stream.read(1024**2):h.update(chunk)
    return h.hexdigest()
def progress(message,**fields):print(json.dumps(dict(message=message,**fields),ensure_ascii=False),flush=True)


def runtime(config):
    import pyarrow
    if runner.parser_fingerprint()!=PARSER_FP:raise ValueError('Frozen parser fingerprint differs')
    if os.environ.get('COLAB_GPU')=='1' or os.environ.get('COLAB_TPU_ADDR'):raise ValueError('Select CPU-only runtime')
    git=['git','-c','safe.directory='+REPO.as_posix(),'-C',str(REPO)]
    head=subprocess.check_output(git+['rev-parse','HEAD'],text=True).strip()
    dirty=subprocess.check_output(git+['status','--porcelain'],text=True).strip()
    if not config.get('local_development') and (head!=config['runtime_sha'] or dirty):
        raise ValueError('Setup must use the exact clean immutable runtime checkout')
    helpers=['m2_coverage_colab.py','m2_coverage_first.py','m2_best_effort.py','m2_b2_workflow.py',
             'm2_b2_coverage.py','m2_b2_audit.py','m2_b2_release.py','m2_colab_benchmark.py','m2_colab_export.py','m2_final_export.py']
    return dict(workflow=WORKFLOW,runtime_sha=config['runtime_sha'],parser_source_sha=PARSER_SHA,
                parser_fingerprint=PARSER_FP,helpers={n:filehash(REPO/'scripts'/n) for n in helpers},
                ranges_sha256=filehash(REPO/archive.RANGES),local_development=bool(config.get('local_development')))


def inspect_triplet(folder,number,kind='corpus'):
    name=f'cohort_{number:04d}_{kind}';files=[folder/(name+s) for s in ('.tar.gz','.manifest.json','.tar.gz.sha256')]
    missing=[str(p) for p in files if not p.is_file() or p.is_symlink()]
    if missing:raise ValueError('Missing/unsafe triplet files: '+', '.join(missing))
    manifest=read(files[1]);parts=files[2].read_text(encoding='utf-8-sig').split()
    digest=manifest.get('archive_sha256')
    if (not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest) or
        parts not in ([digest,files[0].name],[digest,'*'+files[0].name]) or
        manifest.get('cohort_number')!=number or manifest.get('archive_filename')!=files[0].name):
        raise ValueError('Manifest/checksum header identity differs: '+name)
    if kind=='corpus':
        _,expected=archive.expected_ids(number);included=manifest.get('included_ids')
        if (manifest.get('expected_ids')!=expected or manifest.get('expected_count')!=100 or
            not isinstance(included,list) or not all(isinstance(a,str) for a in included) or
            len(included)!=len(set(included)) or not set(included)<=set(expected) or
            manifest.get('included_count')!=len(included) or manifest.get('omitted_count')!=100-len(included)):
            raise ValueError('M1 cohort inventory differs: '+name)
    return dict(number=number,archive=files[0].name,sha256=digest,sidecars={p.name:filehash(p) for p in files[1:]},checksum_authority='M1_triplet')


def context(config):
    profile=runtime(config);student=config['student_id'];start,end=config['start_cohort'],config['end_cohort']
    seconds=config.get('parse_timeout_seconds',300)
    if type(seconds) not in (int,float) or not 0<seconds<=3600:raise ValueError('Invalid finite per-version timeout')
    smoke=config.get('smoke_publications',2)
    if type(smoke) is not int or not 1<=smoke<=100:raise ValueError('Smoke publications must be1..100')
    if any(type(n) is not int for n in (start,end)) or not 1<=start<=end<=200:raise ValueError('Invalid cohort range')
    if not re.fullmatch(r'[0-9]{8}',student) or any(archive.expected_ids(n)[0]!=student for n in range(start,end+1)):
        raise ValueError('Selected cohorts do not belong to STUDENT_ID')
    if type(config['workers']) is not int or not 1<=config['workers']<=4:raise ValueError('WORKERS must be1..4; use2 on Colab')
    scratch=Path(config['scratch_root']).resolve();output=Path(config['output_root']).resolve()
    if (scratch.is_relative_to(output) or output.is_relative_to(scratch) or output.is_relative_to(REPO) or scratch.is_relative_to(REPO)):
        raise ValueError('Output/scratch/code paths overlap')
    roots=[Path(p).resolve(strict=True) for p in config['input_roots']]
    if not roots or len(roots)!=len(set(roots)):raise ValueError('Duplicate/empty input roots')
    items={}
    for root in roots:
        if any(root.is_relative_to(p) or p.is_relative_to(root) for p in (scratch,output,REPO)):raise ValueError('Input overlaps protected roots')
        progress('Discover input',root=str(root))
        index=discovery.build_input_index(dict(input_drive_dir=root,repo=REPO,output_drive_dir=output,scratch=scratch))
        for n in range(start,end+1):
            folders=index.get(f'cohort_{n:04d}_corpus',[])
            for folder in folders:
                if n in items:raise ValueError(f'Duplicate cohort {n:04d}')
                item=inspect_triplet(folder,n)
                bblname=f'cohort_{n:04d}_bbl_artifacts'
                bbl=inspect_triplet(folder,n,'bbl_artifacts') if any((folder/(bblname+s)).exists() for s in ('.tar.gz','.manifest.json','.tar.gz.sha256')) else None
                items[n]=dict(folder=str(folder),corpus=item,bbl=bbl)
    missing=[f'{n:04d}' for n in range(start,end+1) if n not in items]
    if missing:raise ValueError('Missing selected cohorts: '+','.join(missing))
    identity=dict(profile=profile,student_id=student,start_cohort=start,end_cohort=end,
                  parse_timeout_seconds=config.get('parse_timeout_seconds',300),
                  inputs={str(n):{k:v for k,v in item.items() if k!='folder'} for n,item in items.items()})
    campaign=output/student/('coverage-first-'+sha(encoded(identity))[:20])
    return dict(config=config,identity=identity,campaign=campaign,scratch=scratch/campaign.name,items=items)


@contextmanager
def writer(ctx):
    """One durable coordinator. Never auto-delete/take over a stale owner claim."""
    root=ctx['campaign'];root.mkdir(parents=True,exist_ok=True)
    for name in ('checkpoints','completed','packages','smoke','reports'): (root/name).mkdir(exist_ok=True)
    lock=root/'.coverage-first-writer.lock';token=uuid.uuid4().hex
    if lock.exists():
        old=read(lock);expected=ctx['config'].get('resume_lock_token')
        if not expected or expected!=old.get('token'):
            raise ValueError('Writer claim exists. Stop old runtime first; preserve lock. Explicit RESUME_LOCK_TOKEN required: '+str(old))
        retired=root/('retired-writer-'+old['token']+'.json')
        if retired.exists():raise ValueError('Retired owner evidence already exists; review manually')
        lock.rename(retired)
    owner=dict(token=token,pid=os.getpid(),created_at=time.time(),identity_sha256=sha(encoded(ctx['identity'])))
    with lock.open('x',encoding='utf-8') as f:json.dump(owner,f)
    ctx['owner']=owner
    try:
        definition=root/'definition.json'
        if definition.exists():
            if read(definition)!=ctx['identity']:raise ValueError('Campaign definition differs')
        else:publish(ctx,encoded(ctx['identity']),definition)
        yield
    finally:
        if lock.exists() and read(lock)==owner:lock.unlink()
        else:progress('Writer claim changed/missing; preserved for review',campaign=str(root))


def publish(ctx,data,target):
    """Only small metadata or a local file; upload then read-back hash then rename."""
    lock=ctx['campaign']/'.coverage-first-writer.lock'
    if not lock.is_file() or read(lock)!=ctx['owner']:raise ValueError('Writer ownership lost')
    target=Path(target);digest=sha(data) if isinstance(data,bytes) else filehash(data)
    if target.exists():
        if filehash(target)!=digest:raise ValueError('Refusing overwrite of durable evidence: '+str(target))
        return
    tmp=target.with_name('.upload-'+uuid.uuid4().hex)
    if isinstance(data,bytes):tmp.write_bytes(data)
    else:
        with Path(data).open('rb') as source,tmp.open('xb') as destination:shutil.copyfileobj(source,destination,1024**2)
    if filehash(tmp)!=digest:raise ValueError('Durable upload read-back checksum differs')
    if read(lock)!=ctx['owner'] or target.exists():raise ValueError('Publication race; keep upload for review')
    tmp.rename(target)
    if filehash(target)!=digest:raise ValueError('Published checksum differs')


def copy_triplet(folder,item,destination):
    destination.mkdir(parents=True,exist_ok=True)
    expected={item['archive']:item['sha256'],**item['sidecars']}
    for name,digest in expected.items():
        target=destination/name
        if target.exists():
            if filehash(target)!=digest:raise ValueError('Local staged input differs; preserve it')
        else:
            progress('Copy input to local scratch',file=name)
            with (Path(folder)/name).open('rb') as src,target.open('xb') as dst:shutil.copyfileobj(src,dst,1024**2)
            if filehash(target)!=digest:raise ValueError('Copied input checksum mismatch: '+name)
    return destination/item['archive']


def recover_source(path,aid,version,artifact_root,evidence):
    g=Gatherer(path,arxiv_id=aid,version=version,artifact_root=artifact_root);root,body=g.gather()
    value=recover_body(body,aid=aid,version=version,overrides=g.macros,environment_overrides=g.local_environments,evidence=evidence)
    return value,root,g.visited


def fatal_failure(error, *, stage='publication'):
    """Only publication content/reads are soft; persistence is always strict.

    Native/recovery/audit/future-result boundaries pass through here. Checkpoint
    reads, source checksum validation, export, writer claims and output writes
    remain OUTSIDE those catch blocks and propagate every error unchanged.
    """
    import errno
    from src.m2.latex import BblIntegrityError
    if stage != 'publication':
        return True
    if isinstance(error, TimeoutError):
        return False
    if isinstance(error, (MemoryError, BblIntegrityError)):
        return True
    if type(error).__name__ in {'BrokenProcessPool', 'BrokenExecutor'}:
        return True
    # Do not mistake malformed/missing source paths (EISDIR/ENOTDIR/ENOENT),
    # permission-to-read problems, or other content-local OSError for a failed
    # output device. Actual storage/resource exhaustion must still stop.
    if isinstance(error, OSError) and error.errno in {
            errno.ENOSPC, errno.ENOMEM, errno.EMFILE, errno.ENFILE, errno.EIO,
            getattr(errno, 'EDQUOT', -1), getattr(errno, 'ESTALE', -2)}:
        return True
    text = str(error).lower()
    return any(token in text for token in ('checksum', 'sha256', 'sha-256', 'hash mismatch',
        'hash/provenance', 'source fingerprint', 'publication input changed', 'source manifest mismatch',
        'unsafe archive', 'outside input', 'writer ownership', 'writer claim', 'storage corrupt',
        'disk full', 'no space left on device', 'out of memory'))


class FailSoftExecutor:
    """Use the native per-version failure path, preserving successful siblings."""
    def __init__(self, seconds):
        self.delegate = VersionExecutor(seconds)
        self.spent = self.delegate.spent

    def __call__(self, version, function, arguments):
        try:
            value = self.delegate(version, function, arguments)
            if function.__name__ == '_render_version' and not value[1]:
                raise ParseError('Rendered version has no hierarchy output')
            return value
        except Exception as error:
            if fatal_failure(error) or isinstance(error, (ParseError, TimeoutError)):
                raise
            raise ParseError(type(error).__name__ + ': ' + str(error)) from error


def failed_publication(job, error):
    """Honest failure-only payload; never certify rejected body/BibTeX rows."""
    path = Path(job['path'])
    # Coordinator supplies validated identity/inventory and the pre-parse source
    # fingerprint. A source-read failure must not be repeated to record failure.
    manifest = job.get('failure_inventory')
    if manifest is None:manifest = read(path / 'manifest.json')
    aid = manifest['arxiv_id']
    source = job.get('source_fingerprint')
    if source is None:source = runner.source_fingerprint(path)[0]
    message = type(error).__name__ + ': ' + str(error)
    records = [dict(arxiv_id=aid, mssv=manifest['mssv'], version=int(name[1:]),
        status='parse_error', error=message, error_origin='publication_worker',
        root=None, included_files=[], element_count=0, edge_count=0,
        bibliography_count=0, m1_source_status=item.get('status'))
        for name, item in sorted(manifest['versions'].items(), key=lambda p:int(p[0][1:]))]
    rows = [(aid, manifest['mssv'], rec['version'], path, manifest['versions'][f"v{rec['version']}"]) for rec in records]
    payload = dict(elements=[], hierarchy=[], bibtex=[], versions=records, bibliography_conflicts=[])
    payload, proof = coverage.audit_publication(payload, rows)
    quality = dict(status='UNRESOLVED', dataset_ready=False,
        issues=[dict(arxiv_id=aid, reason='publication_processing_failed', error=message)])
    value = dict(identity=job['identity'], aid=aid,
        strict=dict(payload=payload, audit=proof, quality=quality,
                    parser_fingerprint=PARSER_FP, source_fingerprint=source),
        recovery=dict(key=aid, source_fingerprint=source,
            records=[dict(version=r['version'], recovery_error=message) for r in records], recoveries={}),
        failure=dict(scope='publication', type=type(error).__name__, error=str(error)),
        phases={}, seconds=0, environment=dict(python=platform.python_version(), platform=platform.platform()))
    cf.adapt_publication(value['strict'], value['recovery'])
    progress('Publication rejected; versions counted failed; continue', arxiv_id=aid, versions=len(records), error=message)
    return value


def publication_worker(job):
    try:
        result = _publication_worker(job)
        cf.adapt_publication(result['strict'], result['recovery'])
        return result
    except Exception as error:
        if fatal_failure(error):
            raise
        return failed_publication(job, error)


def _publication_worker(job):
    path=Path(job['path']);start=time.perf_counter();manifest=read(path/'manifest.json');aid=manifest['arxiv_id']
    before=runner.source_fingerprint(path)[0];rows=[];records=[];ready=[]
    from src.m2.artifacts import verified_bbl_artifacts
    for name,item in sorted(manifest['versions'].items(),key=lambda p:int(p[0][1:])):
        v=int(name[1:]);status=coverage.audit.inspect_input(path,v,item,runner)
        rows.append((aid,manifest['mssv'],v,path,item));rec=dict(arxiv_id=aid,mssv=manifest['mssv'],version=v,status=status,error=None,m1_source_status=item.get('status'))
        if status=='ready':
            ready.append((v,path/name));policy=item.get('bbl_policy')
            if policy is not None and not isinstance(policy,dict):raise ValueError('Malformed non-null bbl_policy')
            if job['artifact_root'] and policy and policy.get('index_path'):
                verified_bbl_artifacts(path/name,aid,v,artifact_root=job['artifact_root'])
        if status=='input_error_uppercase_tex':rec.update(status='input_error',error='M1 success has no TeX')
        records.append(rec)
    phases={};native_started=time.perf_counter()
    phases['input_audit']=(start,native_started)
    executor=FailSoftExecutor(job['seconds'])
    payload=json.loads(encoded(runner.parse_versions(aid,ready,version_executor=executor,bbl_fallback=True,artifact_root=job['artifact_root'])))
    native_ended=time.perf_counter();phases['native_parse']=(native_started,native_ended)
    parsed={r['version']:r for r in payload.pop('versions')}
    for rec in records:rec.update(parsed.get(rec['version'],{}))
    payload['versions']=records;payload,proof=coverage.audit_publication(payload,rows)
    quality=release.bibliography_policy([payload],source_versions={(a,v):d/f'v{v}' for a,_,v,d,_ in rows},artifact_root=job['artifact_root'])
    strict=dict(payload=payload,audit=proof,quality=quality,parser_fingerprint=PARSER_FP,source_fingerprint=before)
    recovery_started=time.perf_counter();phases['native_audit']=(native_ended,recovery_started)
    recovered={};outcomes=[]
    for rec in records:
        v=rec['version'];outcomes.append(dict(version=v))
        if (rec['status'] in {'success','source_unavailable','empty_no_tex','input_error'} or
                rec.get('error') == 'Rendered version has no hierarchy output'):continue
        remaining=job['seconds']-executor.spent.get(v,0)
        if remaining<=0:continue
        try:
            result,root,visited=call_with_timeout(recover_source,(path/f'v{v}',aid,v,job['artifact_root'],{k:rec.get(k) for k in ('bibliography_evidence','citation_aliases','bibliography_sources')}),remaining)
            result['provenance']=dict(root=root,included_files=visited,source_fingerprint=before,strict_payload_sha256=proof['json_sha256'],strict_parser_fingerprint=PARSER_FP)
            recovered[str(v)]=result
        except Exception as exc:
            if fatal_failure(exc):raise
            outcomes[-1]['recovery_error']=type(exc).__name__+': '+str(exc)
    recovery=dict(key=aid,source_fingerprint=before,records=outcomes,recoveries=recovered)
    if runner.source_fingerprint(path)[0]!=before:raise ValueError('Publication input changed')
    phases['recovery_parse']=(recovery_started,time.perf_counter())
    return dict(identity=job['identity'],aid=aid,strict=strict,recovery=recovery,phases=phases,seconds=time.perf_counter()-start,
                environment=dict(python=platform.python_version(),platform=platform.platform()))


def checkpoint(path,identity,aid=None,source_fingerprint=None):
    outer=json.loads(gzip.decompress(path.read_bytes()));payload=outer['payload']
    if outer['sha256']!=sha(encoded(payload)) or payload['identity']!=identity:raise ValueError('Checkpoint hash/provenance differs: '+str(path))
    strict=payload['strict']
    actual_aid=payload['aid']
    if (aid is not None and actual_aid!=aid) or any(r['arxiv_id']!=actual_aid for r in strict['payload']['versions']):raise ValueError('Checkpoint publication differs')
    if source_fingerprint is not None and strict['source_fingerprint']!=source_fingerprint:raise ValueError('Checkpoint source fingerprint differs')
    if sha(encoded(strict['payload']))!=strict['audit']['json_sha256'] or strict['parser_fingerprint']!=PARSER_FP:raise ValueError('Checkpoint strict audit differs')
    cf.adapt_publication(strict,payload['recovery'])
    return payload


def export_cohort(stage,entries,ctx,number,scope):
    import pyarrow as pa
    import pyarrow.parquet as pq
    exporting=time.perf_counter()
    stage.mkdir(exist_ok=False);(stage/'raw').mkdir();(stage/'audit').mkdir()
    schemas=cf.arrow_schemas();writers={n:pq.ParquetWriter(stage/(n+'.parquet'),s,compression='zstd') for n,s in schemas.items()}
    counts=Counter();records=[];proofs=[];unverified=0
    try:
        for entry in entries:
            payload=entry['strict'];tables,versions,details=cf.adapt_publication(payload,entry['recovery']);aid=entry['aid']
            raw=gzip.compress(encoded(entry['recovery']),mtime=0);(stage/'raw'/(aid+'.json.gz')).write_bytes(raw)
            (stage/'audit'/(aid+'.json.gz')).write_bytes(gzip.compress(encoded(dict(quality=payload['quality'],details=details,raw_source_file='raw/'+aid+'.json.gz',raw_source_sha256=sha(raw))),mtime=0))
            for n,schema in schemas.items():
                table=pa.Table.from_pylist(tables[n],schema=schema);writers[n].write_table(table,row_group_size=max(1,len(table)));counts[n]+=len(table)
            records.extend(versions);unverified+=sum(r.get('unverified_citations',0) for r in versions if r['status']=='partial_success')
            proofs.append(dict(arxiv_id=aid,source_fingerprint=payload['source_fingerprint'],output_tables_sha256=sha(encoded(tables)),strict_payload_sha256=payload['audit']['json_sha256']))
    finally:
        for w in writers.values():w.close()
    (stage/'version_results.json').write_bytes(encoded(records))
    with (stage/'version_results.csv').open('w',encoding='utf-8',newline='') as f:
        keys=sorted(set().union(*(r.keys() for r in records))) if records else ['status'];writer=csv.DictWriter(f,fieldnames=keys);writer.writeheader();writer.writerows(records)
    manifest=dict(mode=cf.MODE,profile=cf.PROFILE,workflow=WORKFLOW,dataset_ready=False,scope=scope,cohort=number,
        identity=ctx['identity'],rows=dict(counts),versions=len(records),statuses=dict(Counter(r['status'] for r in records)),
        provenance=proofs,unverified_citation_occurrences=unverified,
        checksums={p.relative_to(stage).as_posix():filehash(p) for p in stage.rglob('*') if p.is_file()})
    (stage/'manifest.json').write_bytes(encoded(manifest))
    auditing=time.perf_counter();verified=cf.verify_export(stage,require_complete=False)
    ctx['_export_observation']=dict(parquet_export_seconds=auditing-exporting,export_audit_seconds=time.perf_counter()-auditing)
    (stage/'verification.json').write_bytes(encoded(verified));(stage/'COMPLETE.json').write_bytes(encoded(dict(verified=True,dataset_ready=False,manifest_sha256=filehash(stage/'manifest.json'))))
    return manifest


def make_package(stage,target):
    with zipfile.ZipFile(target,'x',compression=zipfile.ZIP_STORED) as z:
        for p in sorted(stage.rglob('*')):
            if p.is_file():z.write(p,p.relative_to(stage).as_posix())


def unpack_package(package,destination):
    destination.mkdir(exist_ok=False)
    with zipfile.ZipFile(package) as z:
        names=set();total=0
        for info in z.infolist():
            path=archive.safe(destination,info.filename);key=info.filename.casefold();total+=info.file_size
            if key in names or info.is_dir() or total>40*1024**3 or ((info.external_attr>>16)&0o170000)==0o120000:raise ValueError('Unsafe package member')
            names.add(key);path.parent.mkdir(parents=True,exist_ok=True)
            with z.open(info) as src,path.open('xb') as dst:shutil.copyfileobj(src,dst,1024**2)


def completed(ctx,n):
    receipt_path=ctx['campaign']/'completed'/f'{n:04d}.json'
    if not receipt_path.exists():return None
    receipt=read(receipt_path)
    if receipt['identity_sha256']!=sha(encoded(ctx['identity'])) or receipt['number']!=n:raise ValueError('Completed receipt identity differs')
    path=ctx['campaign']/receipt['package']
    if not path.resolve().is_relative_to(ctx['campaign'].resolve()) or not path.is_file():raise ValueError('Missing/unsafe completed package')
    progress('Re-audit completed cohort; no parsing',cohort=n)
    with tempfile.TemporaryDirectory(prefix='cf-re-audit-',dir=ctx['scratch']) as tmp:
        local=Path(tmp)/'output.zip';shutil.copyfile(path,local)
        if filehash(local)!=receipt['package_sha256']:raise ValueError('Completed package checksum differs')
        extracted=Path(tmp)/'output';unpack_package(local,extracted);cf.verify_export(extracted)
        manifest=read(extracted/'manifest.json');versions=read(extracted/'version_results.json')
        if (len(versions)!=receipt['versions'] or dict(Counter(r['status'] for r in versions))!=receipt['statuses'] or
            len(manifest['provenance'])!=receipt['publications'] or manifest['versions']!=len(versions) or
            receipt.get('table_payload_sha256')!=sha(encoded(manifest['provenance']))):raise ValueError('Receipt completeness/statuses differ')
        if len({p['arxiv_id'] for p in manifest['provenance']})!=receipt['publications']:raise ValueError('Duplicate publication provenance')
        if manifest['identity']!=ctx['identity'] or manifest['scope']!='cohort' or manifest['cohort']!=n or manifest['rows']!=receipt['rows']:raise ValueError('Completed manifest scope differs')
        return receipt,versions


def _run_cohort(ctx,n,smoke=False):
    started=time.perf_counter();timings={};phase=started
    if not smoke:
        old=completed(ctx,n)
        if old:return old[0]
    spec=ctx['items'][n];work=ctx['scratch']/('work-'+str(n)+'-'+uuid.uuid4().hex);work.mkdir(parents=True)
    staged=work/'archives';file=copy_triplet(spec['folder'],spec['corpus'],staged)
    archive.archive_item(staged,spec['corpus']);timings['input_copy_checksum_seconds']=time.perf_counter()-phase;phase=time.perf_counter()
    corpus=work/'corpus';archive.extract_archive(file,corpus)
    timings['extraction_seconds']=time.perf_counter()-phase;phase=time.perf_counter()
    validation=archive.validate_corpus(corpus,n,spec['corpus'],staged)
    artifact_root=None
    if spec['bbl']:
        copy_triplet(spec['folder'],spec['bbl'],staged);artifact_root=work/'bbl';artifact_root.mkdir()
        external.bbl_input(staged,n,destination=artifact_root)
    papers=sorted({row[3] for row in runner.selection(corpus)})
    if smoke:papers=papers[:ctx['config'].get('smoke_publications',2)]
    fingerprint=sha(encoded(dict(campaign=ctx['identity'],cohort=n,input_fingerprint=validation['input_fingerprint'])))
    timings['input_audit_seconds']=time.perf_counter()-phase;phase=time.perf_counter()
    pending=[];cached={};bindings={}
    local_checkpoints=work/'checked-papers';local_checkpoints.mkdir()
    for p in papers:
        aid=read(p/'manifest.json')['arxiv_id'];target=ctx['campaign']/'checkpoints'/f'{n:04d}-{aid}.json.gz'
        bindings[aid]=runner.source_fingerprint(p)[0]
        if target.exists():
            local=local_checkpoints/target.name;shutil.copyfile(target,local)
            checkpoint(local,fingerprint,aid,bindings[aid]);cached[aid]=local
        else:pending.append(dict(path=str(p),artifact_root=str(artifact_root) if artifact_root else None,seconds=ctx['identity']['parse_timeout_seconds'],identity=fingerprint,source_fingerprint=bindings[aid],failure_inventory=read(p/'manifest.json')))
    progress('Parse cohort on local CPU',cohort=n,publications=len(papers),cached=len(cached),pending=len(pending),workers=ctx['config']['workers'])
    timings['checkpoint_reaudit_seconds']=time.perf_counter()-phase;phase=time.perf_counter()
    durable_seconds=0.0;intervals=defaultdict(list)
    def save(value):
        nonlocal durable_seconds
        uploading=time.perf_counter()
        for name,span in value.get('phases',{}).items():intervals[name].append(span)
        aid=value['aid'];data=gzip.compress(encoded(dict(payload=value,sha256=sha(encoded(value)))),mtime=0)
        path=ctx['campaign']/'checkpoints'/f'{n:04d}-{aid}.json.gz'
        local=local_checkpoints/path.name;local.write_bytes(data)
        checkpoint(local,fingerprint,aid,bindings[aid]);publish(ctx,local,path);cached[aid]=local
        durable_seconds+=time.perf_counter()-uploading
        progress('Publication checkpoint verified',cohort=n,arxiv_id=aid,done=len(cached),total=len(papers))
    if ctx['config']['workers']==1:
        for job in pending:
            try:value=publication_worker(job)
            except Exception as error:
                if fatal_failure(error):raise
                value=failed_publication(job,error)
            save(value)
    else:
        # Bound queued results too: slow durable publication cannot accumulate
        # a whole cohort of full parse trees in the coordinator's futures.
        import multiprocessing
        with ProcessPoolExecutor(max_workers=ctx['config']['workers'],mp_context=multiprocessing.get_context('spawn')) as pool:
            jobs=iter(pending);active={}
            for _ in range(ctx['config']['workers']):
                job=next(jobs,None)
                if job is not None:active[pool.submit(publication_worker,job)]=job
            while active:
                done,_=wait(active,return_when=FIRST_COMPLETED)
                for future in done:
                    job=active.pop(future)
                    try:value=future.result()
                    except Exception as error:
                        if fatal_failure(error):raise
                        value=failed_publication(job,error)
                    save(value);job=next(jobs,None)
                    if job is not None:active[pool.submit(publication_worker,job)]=job
    timings['parsing_active_wall_seconds']=active_seconds(intervals['native_parse']+intervals['recovery_parse'])
    timings['worker_audit_active_wall_seconds']=active_seconds(intervals['input_audit']+intervals['native_audit'])
    timings['parsing_audit_checkpoint_wall_seconds']=time.perf_counter()-phase
    timings['publication_checkpoint_seconds']=durable_seconds
    timings['coordinator_wait_wall_seconds']=timings['parsing_audit_checkpoint_wall_seconds']-durable_seconds
    phase=time.perf_counter()
    entries=(checkpoint(cached[read(p/'manifest.json')['arxiv_id']],fingerprint,read(p/'manifest.json')['arxiv_id'],bindings[read(p/'manifest.json')['arxiv_id']]) for p in papers)
    stage=work/'export';manifest=export_cohort(stage,entries,ctx,n,'smoke_subset' if smoke else 'cohort')
    timings['export_and_semantic_audit_seconds']=time.perf_counter()-phase;phase=time.perf_counter()
    timings.update(ctx.pop('_export_observation'))
    if not smoke:
        if len(manifest['provenance'])!=len(validation['publications']) or manifest['versions']!=validation['versions']:raise ValueError('Cohort publication/version completeness differs')
    package=work/'output.zip';make_package(stage,package)
    # Validate the package itself before any durable completion receipt.
    unpack=work/'package-audit';unpack_package(package,unpack);cf.verify_export(unpack)
    timings['package_and_readback_audit_seconds']=time.perf_counter()-phase;phase=time.perf_counter()
    relative=('smoke' if smoke else 'packages')+f'/{n:04d}-'+filehash(package)[:20]+'.zip';publish(ctx,package,ctx['campaign']/relative)
    timings['package_publication_seconds']=time.perf_counter()-phase
    timings['total_cohort_wall_seconds']=time.perf_counter()-started
    receipt=dict(number=n,identity_sha256=sha(encoded(ctx['identity'])),package=relative,package_sha256=filehash(package),
                 rows=manifest['rows'],versions=manifest['versions'],statuses=manifest['statuses'],publications=len(papers),
                 input_fingerprint=validation['input_fingerprint'],omitted_m1_publications=validation['omitted_ids'],dataset_ready=False,
                 timings=timings,workers=ctx['config']['workers'],cache_reused=len(papers)-len(pending),
                 table_payload_sha256=sha(encoded(manifest['provenance'])))
    if not smoke:publish(ctx,encoded(receipt),ctx['campaign']/'completed'/f'{n:04d}.json')
    progress('Smoke done; not a complete cohort' if smoke else 'Cohort audited and durably completed',cohort=n,**{k:v for k,v in receipt.items() if k in ('rows','versions','statuses')})
    # Only this task-owned scratch workspace; never delete durable/source paths.
    if not ctx['config'].get('keep_scratch'):
        if not work.resolve().is_relative_to(ctx['scratch'].resolve()):raise ValueError('Scratch cleanup escaped workspace')
        shutil.rmtree(work)
    return receipt


def summarize(ctxs):
    records=[];cohorts=[];seen=set();version_ids=set();publications=set();rowcounts=Counter();seconds=0.0
    profiles={encoded(c['identity']['profile']) for c in ctxs}
    if len(profiles)!=1:raise ValueError('Group campaigns use different immutable runtimes')
    for ctx in ctxs:
        for n in sorted(ctx['items']):
            value=completed(ctx,n)
            if not value:continue
            if n in seen:raise ValueError('Duplicate completed cohort')
            seen.add(n);receipt,versions=value;cohorts.append(n);rowcounts.update(receipt['rows']);seconds+=receipt.get('timings',{}).get('total_cohort_wall_seconds',0)
            for r in versions:
                key=(r['arxiv_id'],r['version'])
                if key in version_ids:raise ValueError('Duplicate publication/version in aggregate')
                version_ids.add(key)
                records.append(r);publications.add(r['arxiv_id'])
    statuses=Counter(r['status'] for r in records);total=len(records)
    originals=Counter(r.get('original_status','unspecified') for r in records)
    expected={n for c in ctxs for n in c['items']}
    return dict(workflow=WORKFLOW,dataset_ready=False,scope_complete=seen==expected,cohorts_completed=cohorts,cohorts_pending=sorted(expected-seen),
                publications=len(publications),versions=total,statuses=dict(statuses),original_statuses=dict(originals),rows=dict(rowcounts),
                partial_success_rate=statuses['partial_success']/total if total else None,
                unresolved_bibliography_versions=sum(r.get('quality')=='UNRESOLVED' for r in records),
                measured_cohort_wall_seconds=seconds,estimated_50_cohorts_seconds=seconds/len(cohorts)*50 if cohorts else None,
                estimate_scope='Observed completed cohort mean; not guaranteed runtime or full-corpus result',
                strict_success_rate=statuses['strict_success']/total if total else None,
                body_export_coverage_rate=(statuses['strict_success']+statuses['partial_success'])/total if total else None),records


def active_seconds(intervals):
    total=0.0;end=None
    for a,b in sorted(intervals):
        if b<a:raise ValueError('Invalid measurement interval')
        total+=b-max(a,end if end is not None else a) if end is None or b>end else 0
        end=b if end is None else max(end,b)
    return total


class MemorySample:
    """100ms sampled RSS sum of coordinator + all living descendants.

    Shared pages can be counted twice; not an exact OS high-water mark.
    """
    def __enter__(self):
        import psutil
        self.stop=threading.Event();self.peak=0;self.samples=0;self.process=psutil.Process()
        def collect():
            while not self.stop.is_set():
                total=0
                for p in [self.process]+self.process.children(recursive=True):
                    try:total+=p.memory_info().rss
                    except (psutil.NoSuchProcess,psutil.AccessDenied):pass
                self.peak=max(self.peak,total);self.samples+=1;self.stop.wait(.1)
        self.thread=threading.Thread(target=collect,daemon=True);self.thread.start();return self
    def __exit__(self,*args):self.stop.set();self.thread.join(2)


def run_cohort(ctx,n,smoke=False):
    with MemorySample() as memory:result=_run_cohort(ctx,n,smoke)
    # Timing/RAM observation lives outside the immutable completion receipt.
    progress('Cohort resource observation',cohort=n,peak_process_tree_rss_bytes=memory.peak,sample_interval_seconds=.1,measured_cohort_wall_seconds=result['timings']['total_cohort_wall_seconds'],estimated_50_cohorts_seconds=result['timings']['total_cohort_wall_seconds']*50,estimate_scope='Single observed cohort in this environment; not guaranteed total')
    metrics=dict(cohort=n,peak_process_tree_rss_bytes=memory.peak,samples=memory.samples,
                 ram_scope='100ms sampled coordinator+descendants RSS sum; shared pages double counted',receipt=result)
    ctx.setdefault('observations',[]).append(metrics)
    publish(ctx,encoded(metrics),ctx['campaign']/'reports'/('resources-'+str(n)+'-'+uuid.uuid4().hex+'.json'))
    return result


def saved_context(config,path):
    profile=runtime(config);path=Path(path).resolve(strict=True);identity=read(path/'definition.json')
    if identity['profile']!=profile:raise ValueError('Group campaign runtime/profile differs')
    student=identity['student_id'];start=identity['start_cohort'];end=identity['end_cohort']
    if (not re.fullmatch('[0-9]{8}',student) or not 1<=start<=end<=200 or
        any(archive.expected_ids(n)[0]!=student for n in range(start,end+1))):raise ValueError('Group campaign owner differs')
    expected=(Path(config['output_root']).resolve()/student/('coverage-first-'+sha(encoded(identity))[:20])).resolve()
    if path!=expected:raise ValueError('Group campaign outside selected output root')
    scratch=Path(config['scratch_root']).resolve()/path.name;scratch.mkdir(parents=True,exist_ok=True)
    return dict(config=config,identity=identity,campaign=path,scratch=scratch,items={int(n):v for n,v in identity['inputs'].items()})


def group_report(config):
    paths=config.get('group_campaigns',[])
    if not paths or len(paths)!=len(set(paths)):raise ValueError('Select explicit unique campaign paths')
    result,records=summarize([saved_context(config,p) for p in paths])
    result['all_200_cohorts_complete']=set(result['cohorts_completed'])==set(range(1,201))
    out=Path(config['scratch_root'])/('group-report-'+uuid.uuid4().hex);out.mkdir(parents=True)
    destination=Path(config['output_root']).resolve()/'group-reports'/uuid.uuid4().hex
    result['durable_report']=str(destination/'reports')
    (out/'benchmark_summary.json').write_bytes(encoded(result))
    write_csv(out/'version_results.csv',records)
    snapshot=dict(campaign=destination,config=dict(config,resume_lock_token=''),
        identity=dict(workflow='coverage-first-group-report-v1',profile=runtime(config),
            sources={str(c['campaign']):sha(encoded(c['identity'])) for c in [saved_context(config,p) for p in paths]}))
    with writer(snapshot):
        checks={}
        for name in ('benchmark_summary.json','version_results.csv'):
            publish(snapshot,out/name,destination/'reports'/name);checks[name]=filehash(out/name)
        publish(snapshot,encoded(dict(checksums=checks,dataset_ready=False)),destination/'reports'/'REPORT_COMPLETE.json')
    progress('Group source read-only audit finished; new durable report',directory=str(out),**result)
    return result


def write_csv(path,records):
    columns=sorted(set().union(*(r.keys() for r in records))) if records else ['status']
    with path.open('w',encoding='utf-8',newline='') as stream:
        w=csv.DictWriter(stream,fieldnames=columns);w.writeheader();w.writerows(records)


def benchmark(config):
    """Explicit opt-in cold application-cache comparison, never the old campaign.

    OS page cache cannot be evicted by this tool and is disclosed. Same input,
    timeout, frozen parser and audit; only publication concurrency differs.
    """
    if not config.get('confirm_cold_benchmark'):raise ValueError('Explicit CONFIRM_COLD_BENCHMARK required')
    if config['end_cohort']-config['start_cohort']>1:raise ValueError('Benchmark limited to 1-2 cohorts')
    out=Path(config['scratch_root'])/('cold-benchmark-'+uuid.uuid4().hex);out.mkdir(parents=True)
    values=[];durable_root=Path(config['output_root'])/('_cold-benchmark-'+out.name.removeprefix('cold-benchmark-'))
    for workers in (1,2):
        cfg=dict(config,workers=workers,output_root=str(durable_root/f'workers-{workers}'),scratch_root=str(out/f'scratch-{workers}'))
        cfgpath=out/f'config-{workers}.json';cfgpath.write_bytes(encoded(cfg));log=out/f'run-{workers}.log'
        begin=time.perf_counter()
        import sys
        command=[sys.executable,'-u','-m','scripts.m2_coverage_colab','--config',str(cfgpath),'--action','run']
        with log.open('w',encoding='utf-8') as stream:
            process=subprocess.Popen(command,cwd=REPO,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8')
            try:
                for line in process.stdout:print(line,end='',flush=True);stream.write(line)
                if process.wait()!=0:raise RuntimeError('Cold benchmark failed; inspect '+str(log))
                elapsed=time.perf_counter()-begin
            finally:
                if process.poll() is None:process.terminate();process.wait(timeout=15)
        ctx=context(cfg);receipts=[read(ctx['campaign']/'completed'/f'{n:04d}.json') for n in ctx['items']]
        if any(r['cache_reused'] for r in receipts):raise ValueError('Not a cold run')
        observations=[read(p) for p in (ctx['campaign']/'reports').glob('resources-*.json')]
        values.append(dict(workers=workers,total_cold_wall_seconds=elapsed,receipts=receipts,
                           peak_process_tree_rss_bytes=max(o['peak_process_tree_rss_bytes'] for o in observations)))
    if [(r['number'],r['table_payload_sha256'],r['statuses'],r['rows']) for r in values[0]['receipts']]!=[(r['number'],r['table_payload_sha256'],r['statuses'],r['rows']) for r in values[1]['receipts']]:
        raise ValueError('Workers changed full output/statuses; do not recommend concurrency')
    result=dict(environment=platform.platform(),values=values,speedup=values[0]['total_cold_wall_seconds']/values[1]['total_cold_wall_seconds'],
                full_payload_equal=True,cache='Fresh application caches; OS page cache uncontrolled',
                parser_fingerprint=PARSER_FP,dataset_ready=False)
    import psutil
    result['hardware']=dict(logical_cpus=psutil.cpu_count(),ram_bytes=psutil.virtual_memory().total)
    result['profile']=ctx['identity']['profile']
    name='cold-comparison-'+uuid.uuid4().hex+'.json'
    result['durable_comparison_path']=str(ctx['campaign']/'reports'/name)
    (out/'benchmark.json').write_bytes(encoded(result))
    with writer(ctx):publish(ctx,encoded(result),ctx['campaign']/'reports'/name)
    progress('Cold benchmark verified',directory=str(out),durable_comparison_path=result['durable_comparison_path'],speedup=result['speedup']);return result


def operate(config,action):
    if action=='benchmark':return benchmark(config)
    if action=='group-report':return group_report(config)
    ctx=context(config);ctx['scratch'].mkdir(parents=True,exist_ok=True)
    if action=='plan':
        result=dict(campaign=str(ctx['campaign']),selected=list(ctx['items']),
            receipt_present_pending_reaudit=[n for n in ctx['items'] if (ctx['campaign']/'completed'/f'{n:04d}.json').exists()],
            archive_verification='headers only; full SHA/member validation during materialize',dataset_ready=False)
        progress('Plan ready',**result);return result
    if action=='report':
        result,_=summarize([ctx]);progress('Verified campaign report',**result);return result
    if action not in {'smoke','run','resume'}:raise ValueError('Unknown action')
    with writer(ctx):
        numbers=[min(ctx['items'])] if action=='smoke' else sorted(ctx['items'])
        for n in numbers:run_cohort(ctx,n,smoke=action=='smoke')
        if action!='smoke':
            result,records=summarize([ctx]);name='report-'+uuid.uuid4().hex
            publish(ctx,encoded(result),ctx['campaign']/'reports'/(name+'.json'))
            with tempfile.TemporaryDirectory(dir=ctx['scratch']) as tmp:
                p=Path(tmp)/'versions.csv';columns=sorted(set().union(*(r.keys() for r in records))) if records else ['status']
                with p.open('w',encoding='utf-8',newline='') as f:w=csv.DictWriter(f,fieldnames=columns);w.writeheader();w.writerows(records)
                publish(ctx,p,ctx['campaign']/'reports'/(name+'-versions.csv'))
            return result
    return dict(campaign=str(ctx['campaign']),smoke_only=True,dataset_ready=False)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--action',choices=['plan','smoke','run','resume','report','benchmark','group-report'],required=True)
    args=parser.parse_args();config=read(args.config)
    if hasattr(signal,'SIGTERM'):
        def stopped(*_):raise KeyboardInterrupt('Runtime stopped; verified receipts are preserved')
        signal.signal(signal.SIGTERM,stopped)
    result=operate(config,args.action);progress('Action finished',result=result)


if __name__=='__main__':main()
