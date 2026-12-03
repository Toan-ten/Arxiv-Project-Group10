"""Drive-ID duplicates, local locks and immutable capsule failure handling."""
import copy
import hashlib
from pathlib import Path
import shutil
import pytest
from tests.test_m2_multi_export import multi,cfg_for,make_archive,fast_native

storage=multi.storage
FOLDER='application/vnd.google-apps.folder'


class FakeDrive:
    def __init__(self):
        self.objects={'parent':dict(id='parent',name='subset_runs',mimeType=FOLDER)}
        self.nodes={'parent':[]};self.created=[]
    def get(self,id):return copy.deepcopy(self.objects[id])
    def children(self,id):return copy.deepcopy([self.objects[n] for n in self.nodes.get(id,[])])
    def add(self,parent,id,name,kind=FOLDER):
        self.objects[id]=dict(id=id,name=name,mimeType=kind,parents=[parent]);self.nodes.setdefault(parent,[]).append(id)
    def create_capsule(self,parent,path,properties):
        data=Path(path).read_bytes();id='uploaded-'+str(len(self.created));self.created.append(id)
        self.objects[id]=dict(id=id,name=path.name,mimeType='application/gzip',parents=[parent],size=str(len(data)),
            md5Checksum=hashlib.md5(data).hexdigest(),sha256Checksum=hashlib.sha256(data).hexdigest(),appProperties=properties)
        return self.get(id)


def test_readonly_inventory_preserves_all_29_physical_duplicate_folders():
    d=FakeDrive()
    for n in range(29):
        d.add('parent',f'm{n}','24120035');d.add(f'm{n}',f'c{n}','native-f1e3b348e0fb09a14c40')
        d.add(f'c{n}',f'r{n}','results');d.add(f'r{n}',f'x{n}','0087')
    d.add('c0','l0','.b2-writer.lock','application/octet-stream')
    d.add('c1','done','completed');d.add('done','marker','0087.json','application/json')
    before=copy.deepcopy(d.objects);v=storage.collect_inventory(d,'parent')
    assert v['physical_member_folders']==29 and len({r['folder']['id'] for r in v['folders']})==29
    assert sum(len(r['completed_markers']) for r in v['folders'])==1
    assert sum(len(r['writer_locks']) for r in v['folders'])==1
    assert d.objects==before and d.created==[]


def seal_fixture(tmp_path):
    root=tmp_path/'runtime';root.mkdir();(root/'evidence.json').write_text('{"verified": true}')
    id=dict(student_id='24120035',parser_sha=multi.flow.PARSER_SHA,parser_fingerprint=multi.flow.PARSER_FP,tools_sha='fixture')
    sealed=storage.capsule(root,tmp_path/'snapshot.tar.gz',id,audit_completed=lambda:[87])
    return root,id,sealed


def test_create_only_publication_uses_parent_id_despite_duplicate_names(tmp_path):
    _,_,sealed=seal_fixture(tmp_path);d=FakeDrive();d.objects['parent']['name']='capsule-destination'
    for n in range(29):d.add('parent',f'm{n}','24120035')
    before=copy.deepcopy(d.objects);out=storage.publish_capsule(d,'parent',sealed)
    assert out['verified_cohorts']==[87] and len(d.created)==1
    assert all(d.objects[k]==v for k,v in before.items())
    assert all(d.objects[k]['mimeType']!='application/vnd.google-apps.folder' for k in d.created)


@pytest.mark.parametrize('damage',['size','sha256Checksum','md5Checksum','parents','appProperties'])
def test_unstable_remote_publication_never_acknowledged_or_retried(tmp_path,damage):
    _,_,sealed=seal_fixture(tmp_path);d=FakeDrive();d.objects['parent']['name']='capsule-destination';get=d.get
    def unstable(id):
        r=get(id)
        if id.startswith('uploaded'):r[damage]='corrupt'
        return r
    d.get=unstable
    with pytest.raises((ValueError,TypeError)):storage.publish_capsule(d,'parent',sealed)
    assert len(d.created)==1  # preserve uncertain uploaded object; no cleanup/retry


def test_uncertain_upload_failure_is_not_retried(tmp_path):
    _,_,sealed=seal_fixture(tmp_path);d=FakeDrive();d.objects['parent']['name']='capsule-destination';create=d.create_capsule
    def uncertain(*args):create(*args);raise TimeoutError('response lost after server create')
    d.create_capsule=uncertain
    with pytest.raises(TimeoutError):storage.publish_capsule(d,'parent',sealed)
    assert len(d.created)==1


def test_capsule_restore_preserves_paths_checksums_and_refuses_overwrite(tmp_path):
    root,id,sealed=seal_fixture(tmp_path);old=root.with_name('original-preserved');root.rename(old)
    storage.restore(sealed['path'],root,id)
    assert storage.local_inventory(root)==storage.local_inventory(old)
    with pytest.raises(ValueError,match='exists'):storage.restore(sealed['path'],root,id)
    with pytest.raises(ValueError,match='identity'):storage.inspect_capsule(sealed['path'],identity={**id,'tools_sha':'different'},restore_root=root)


def test_capsule_rejects_corruption_and_preserves_destination(tmp_path):
    root,id,sealed=seal_fixture(tmp_path);data=Path(sealed['path']).read_bytes();Path(sealed['path']).write_bytes(data[:-30])
    before=(root/'evidence.json').read_bytes()
    with pytest.raises((ValueError,EOFError)):storage.restore(sealed['path'],root,id)
    assert (root/'evidence.json').read_bytes()==before


@pytest.mark.parametrize('lock',['.writer.lock','.b2-writer.lock'])
def test_local_writer_lock_is_not_bypassed_or_deleted(tmp_path,lock):
    root=tmp_path/'runtime';root.mkdir();(root/lock).write_text('owner')
    with pytest.raises(ValueError,match='lock'):storage.capsule(root,tmp_path/'snapshot.tar.gz',{},audit_completed=lambda:[])
    assert (root/lock).read_text()=='owner' and not (tmp_path/'snapshot.tar.gz').exists()


def test_drive_mount_guard_fails_before_mkdir_or_lock_creation(tmp_path,monkeypatch):
    monkeypatch.setattr(storage.sys,'platform','linux')
    read=Path.read_text
    def mounts(p,*args,**kwargs):
        if str(p).replace('\\','/')=='/proc/self/mountinfo':return '1 0 0:1 / / rw - overlay overlay rw\n2 1 0:2 / /content/drive rw - fuse.drivefs drive rw\n'
        return read(p,*args,**kwargs)
    monkeypatch.setattr(Path,'read_text',mounts)
    # Pure path operation exercised on Windows using POSIX path objects.
    import pathlib
    monkeypatch.setattr(storage,'Path',pathlib.PosixPath)
    # PosixPath construction is blocked on Windows; use PurePosixPath with explicit no-link methods.
    class Probe(pathlib.PurePosixPath):
        def absolute(self):return self
        def is_symlink(self):return False
        def is_junction(self):return False
        def read_text(self):return mounts(pathlib.PurePosixPath('/proc/self/mountinfo'))
    monkeypatch.setattr(storage,'Path',Probe)
    with pytest.raises(ValueError,match='Drive/FUSE'):storage.require_local('/content/drive/MyDrive/output')


def test_local_workflow_resume_and_consolidation_never_write_shared_drive(tmp_path,monkeypatch):
    cfg=cfg_for(tmp_path,slot=2);make_archive(tmp_path,87);make_archive(tmp_path,88)
    shared=Path(cfg['shared_output_root']);before={p:p.read_bytes() for p in shared.rglob('*') if p.is_file()}
    cfg.update(local_write_root=str(tmp_path/'local-output'),run_start_cohort=87,run_end_cohort=88)
    monkeypatch.setattr(multi.runner,'VersionExecutor',fast_native())
    p=multi.plan(cfg);assert [(x['start'],x['end']) for x in p['plans']]==[(87,87),(88,88)]
    # Any attempt to mkdir in Drive would reproduce duplicate-physical-folder behavior.
    mkdir=Path.mkdir;attempts=[]
    def unstable_mkdir(path,*args,**kwargs):
        if path.is_relative_to(shared):attempts.append(str(path));raise AssertionError('Drive would create duplicate folder')
        return mkdir(path,*args,**kwargs)
    monkeypatch.setattr(Path,'mkdir',unstable_mkdir)
    multi.run(cfg);cfg['run_campaigns']=[x['campaign'] for x in p['plans']]
    monkeypatch.setattr(multi.runner,'run',lambda *a,**k:pytest.fail('verified checkpoint reparsed'))
    assert multi.run(cfg)['completed']==[87,88]
    result=multi.build_export(cfg);s=multi.audit_export(result['report'],cfg)['summary']
    assert s['included_cohorts']==[87,88] and all(p.read_bytes()==b for p,b in before.items()) and not attempts
    assert Path(result['report']).is_relative_to(tmp_path/'local-output')
    root=tmp_path/'local-output';identity=dict(student_id=cfg['student_id'],parser_fingerprint=multi.flow.PARSER_FP)
    sealed=storage.capsule(root,tmp_path/'native-capsule.tar.gz',identity,audit_completed=lambda:multi.plan(cfg)['completed'])
    preserved=tmp_path/'original-local-preserved';root.rename(preserved)
    storage.restore(sealed['path'],root,identity)
    assert storage.local_inventory(root)==storage.local_inventory(preserved)
    assert multi.run(cfg)['completed']==[87,88]  # no parser call allowed after restore
    assert multi.audit_export(result['report'],cfg)['summary']==s
    assert all(p.read_bytes()==b for p,b in before.items())



def test_notebook_upload_failure_stops_before_next_cohort(tmp_path):
    import nbformat
    from tests.test_m2_multi_export import ROOT
    cells={c.id:c.source for c in nbformat.read(ROOT/'notebooks/m2/M2_MultiRun_Colab.ipynb',as_version=4).cells if c.cell_type=='code'}
    report=tmp_path/'inventory.json';report.write_text('{}')
    plan=dict(plans=[dict(campaign='local87',start=87,end=87,pending=[87]),dict(campaign='local88',start=88,end=88,pending=[88])])
    actions=[]
    def invoke(name,value=None):
        n=value['run_start_cohort'];actions.append((name,n))
        return dict(plans=[dict(campaign='local'+str(n))],plan_identity='p'+str(n))
    def publish():actions.append(('upload',87));raise TimeoutError('uncertain Drive upload')
    ns=dict(RUN_50_COHORTS=True,SESSION_PLAN=plan,INVENTORY_REVIEWED=True,INVENTORY_REPORT=report,
        PUBLICATION_FOLDER_ID='parent',request_config=lambda op:{},invoke=invoke,publish_local=publish,
        STORE=__import__('unittest.mock',fromlist=['Mock']).Mock(),DRIVE_OBJECTS=None,json=__import__('json'))
    with pytest.raises(TimeoutError):exec(cells['run-resume'],ns)
    assert actions==[('plan',87),('run',87),('upload',87)]
    assert all(n!=88 for _,n in actions)


def test_duplicate_children_within_physical_parent_are_reported_not_collapsed():
    d=FakeDrive();d.add('parent','m','24120035');d.add('m','a','native-same');d.add('m','b','native-same')
    v=storage.collect_inventory(d,'parent')
    assert v['folders'][0]['duplicate_children']==[dict(parent_id='m',name='native-same',ids=['a','b'])]



@pytest.mark.parametrize("name",["files/../escape","files/C:/escape","files/a\\escape"])
def test_capsule_rejects_unsafe_restore_paths_before_writes(tmp_path,name):
    import io,tarfile
    p=tmp_path/"unsafe.tar.gz"
    with tarfile.open(p,"w:gz") as t:
        for n,raw in [("CAPSULE.json",b"{}"),(name,b"escape")]:
            i=tarfile.TarInfo(n);i.size=len(raw);t.addfile(i,io.BytesIO(raw))
    with pytest.raises(ValueError,match="Unsafe"):storage.restore(p,tmp_path/"new-runtime",{})
    assert not (tmp_path/"new-runtime").exists()



def test_publication_refuses_quarantined_folder_or_old_checkpoints(tmp_path):
    _,_,sealed=seal_fixture(tmp_path);d=FakeDrive()
    d.add('parent','m','24120035');d.add('m','native','native-f1e3b348e0fb09a14c40')
    inv=storage.collect_inventory(d,'parent')
    with pytest.raises(ValueError):storage.publish_capsule(d,'native',sealed,inventory=inv)
    d.add('parent','old','checkpoints');d.add('old','target','new-name')
    with pytest.raises(ValueError):storage.publish_capsule(d,'target',sealed)
    assert not d.created



def test_local_path_parent_traversal_is_rejected(tmp_path):
    with pytest.raises(ValueError,match="parent traversal"):
        storage.require_local(tmp_path/"stage"/".."/"drive")
