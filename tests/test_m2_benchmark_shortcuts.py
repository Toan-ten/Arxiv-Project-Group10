"""Directory shortcut discovery is bounded, read-only and still strictly audited."""
import os
from pathlib import Path
import subprocess
from unittest.mock import Mock

import pytest

from scripts import m2_colab_benchmark as bench
from scripts import m2_colab_export as export
from src.m2 import runner
from tests.test_m2_colab_benchmark import setup, offline, files_hashes, REPO
from tests.test_m2_colab_export import fixture_archive


@pytest.fixture
def directory_shortcut(request):
    def create(link,target):
        link=Path(link); target=Path(target)
        try:
            link.symlink_to(target,target_is_directory=True)
            kind='symlink'
        except OSError as exc:
            if os.name!='nt' or getattr(exc,'winerror',None)!=1314:
                raise
            # Real NTFS directory references exercise canonical traversal on
            # Windows without changing developer mode or requiring admin rights.
            quote=lambda p:"'"+str(p).replace("'","''")+"'"
            result=subprocess.run(['powershell','-NoProfile','-NonInteractive','-Command',
                'New-Item -ItemType Junction -Path '+quote(link)+' -Target '+quote(target)+' | Out-Null'],
                capture_output=True,text=True)
            assert result.returncode==0,result.stderr
            assert link.is_junction()
            kind='junction'
        request.node.user_properties.append(('directory_link_kind',kind))
        assert link.resolve(strict=True)==target.resolve(strict=True)
        return link
    return create


def placeholder_triplet(folder,number,missing=None):
    """Presence-only fixtures; these are never passed to parser/benchmark."""
    name=f'cohort_{number:04d}_corpus'
    folder.mkdir(parents=True,exist_ok=True)
    for suffix in ('.tar.gz','.manifest.json','.tar.gz.sha256'):
        if suffix!=missing:
            (folder/(name+suffix)).write_text('presence fixture',encoding='utf8')
    return name


def shared_config(setup):
    config,archives,_=setup
    shared=archives.parent/'shared'
    shared.mkdir()
    return config | dict(input_drive_dir=str(shared)),shared


def test_regular_nested_directories_still_discovered(setup):
    config,shared=shared_config(setup)
    name=placeholder_triplet(shared/'nested/archives',101)
    result=bench.operate(config,'plan')
    assert result['input_inventory'][0]['available']
    assert result['input_discovery']['shortcuts']==[]
    assert result['input_inventory'][0]['files'][0]==str((shared/'nested/archives'/(name+'.tar.gz')).resolve())


def test_all_200_triplets_across_four_member_shortcuts(setup,directory_shortcut,monkeypatch):
    config,shared=shared_config(setup)
    owners=['24120010','24120035','24120232','24120260']
    targets=[]
    for i,owner in enumerate(owners):
        target=shared.parent/('member-data-'+owner);target.mkdir()
        targets.append(target)
        for number in range(i*50+1,(i+1)*50+1):
            placeholder_triplet(target,number)
        directory_shortcut(shared/owner,target)
        assert len(list((shared/owner).glob('*.manifest.json')))==50
    before={str(t):files_hashes(t) for t in targets}
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('Plan must not parse')))
    result=bench.operate(config | dict(start_cohort=1,end_cohort=200),'plan')
    assert len(result['input_inventory'])==200
    assert all(r['available'] for r in result['input_inventory'])
    assert result['input_discovery']['available_triplets']==200
    assert {s['member'] for s in result['input_discovery']['shortcuts']}==set(owners)
    assert len(result['batches'])==4
    assert {str(t):files_hashes(t) for t in targets}==before
    assert not Path(result['campaign']).exists()  # Plan is read-only.


def test_shortcut_plan_smoke_resume_report_preserve_input_and_native(setup,directory_shortcut,monkeypatch):
    config,archives,name=setup
    shared=archives.parent/'shared';shared.mkdir()
    directory_shortcut(shared/'24120232',archives)
    config['input_drive_dir']=str(shared)
    original=files_hashes(archives)
    plan=bench.operate(config,'plan')
    assert plan['input_inventory'][0]['available']
    assert plan['input_discovery']['shortcuts'][0]['target']==str(archives.resolve())
    smoke=bench.operate(config,'smoke')
    assert smoke['summary']['benchmark_complete']
    assert smoke['summary']['statuses']==dict(success=1,parse_error=1,empty_no_tex=1,source_unavailable=1)
    _,root,_=bench.paths(config)
    before=files_hashes(root/'native')
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('Verified shortcut input must not reparse')))
    resume=bench.operate(config,'run'); report=bench.operate(config,'report')
    assert resume['summary']['statuses']==report['summary']['statuses']==smoke['summary']['statuses']
    assert files_hashes(root/'native')==before and files_hashes(archives)==original
    assert bench.verify_snapshot(Path(report['report_directory']))['status']=='complete'


def test_cycle_is_diagnosed_without_unbounded_walk(setup,directory_shortcut):
    config,shared=shared_config(setup)
    target=shared.parent/'member-data';target.mkdir()
    placeholder_triplet(target,101)
    directory_shortcut(shared/'24120232',target)
    directory_shortcut(target/'back',target)
    plan=bench.operate(config,'plan')
    assert not plan['input_inventory'][0]['available']
    assert 'cycle' in plan['input_discovery']['error'].lower()


def test_broken_shortcut_fails_clearly(setup,directory_shortcut):
    config,shared=shared_config(setup)
    target=shared.parent/'missing-target';target.mkdir()
    directory_shortcut(shared/'24120232',target)
    target.rmdir()  # Only this test's empty target, never an input corpus.
    plan=bench.operate(config,'plan')
    assert not plan['input_inventory'][0]['available']
    assert 'Broken/cyclic input shortcut' in plan['input_discovery']['error']


def test_nested_link_cannot_authorize_an_external_root(setup,directory_shortcut,monkeypatch):
    config,shared=shared_config(setup)
    target=shared.parent/'member-data';target.mkdir()
    secret=shared.parent/'not-authorized';secret.mkdir()
    placeholder_triplet(secret,101)
    directory_shortcut(shared/'24120232',target)
    directory_shortcut(target/'escape',secret)
    original=Path.iterdir
    def guarded(path):
        assert path!=secret,'Must reject escape before listing outside directory'
        return original(path)
    monkeypatch.setattr(Path,'iterdir',guarded)
    plan=bench.operate(config,'plan')
    assert not plan['input_inventory'][0]['available']
    assert 'escapes approved roots' in plan['input_discovery']['error']


def test_duplicate_cohort_in_distinct_shortcut_targets_is_rejected(setup,directory_shortcut):
    config,shared=shared_config(setup)
    for owner in ('24120010','24120232'):
        target=shared.parent/('data-'+owner);target.mkdir()
        placeholder_triplet(target,101)
        directory_shortcut(shared/owner,target)
    plan=bench.operate(config,'plan')
    assert not plan['input_inventory'][0]['available']
    assert 'Ambiguous archive triplets' in plan['input_inventory'][0]['error']


def test_duplicate_shortcut_aliases_are_not_silently_deduped(setup,directory_shortcut):
    config,shared=shared_config(setup)
    target=shared.parent/'same-data';target.mkdir()
    placeholder_triplet(target,101)
    directory_shortcut(shared/'24120010',target)
    directory_shortcut(shared/'24120232',target)
    plan=bench.operate(config,'plan')
    assert 'Duplicate archive directory alias' in plan['input_discovery']['error']
    assert not plan['input_inventory'][0]['available']


@pytest.mark.parametrize('missing',['.manifest.json','.tar.gz.sha256','.tar.gz'])
def test_missing_triplet_file_reports_actual_shortcut_target(setup,directory_shortcut,missing):
    config,shared=shared_config(setup)
    target=shared.parent/'member-data';target.mkdir()
    name=placeholder_triplet(target,101,missing)
    directory_shortcut(shared/'24120232',target)
    result=bench.operate(config,'plan')['input_inventory'][0]
    assert not result['available'] and str(target/(name+missing)) in result['error']


@pytest.mark.parametrize('target_kind',['input_root','repo','output','scratch'])
def test_shortcut_cannot_scan_ancestors_or_protected_roots(setup,directory_shortcut,target_kind):
    config,shared=shared_config(setup)
    if target_kind=='input_root':target=shared
    elif target_kind=='repo':target=REPO
    else:
        target=Path(config[target_kind+'_drive_dir' if target_kind=='output' else target_kind]);target.mkdir()
    directory_shortcut(shared/'24120232',target)
    result=bench.operate(config,'plan')
    assert not result['input_inventory'][0]['available']
    assert any(word in result['input_discovery']['error'] for word in ('cycle/ancestor','protected root'))


def test_nonmember_directory_shortcut_is_not_implicitly_authorized(setup,directory_shortcut):
    config,shared=shared_config(setup)
    target=shared.parent/'unapproved';target.mkdir()
    directory_shortcut(shared/'arbitrary-folder',target)
    result=bench.operate(config,'plan')
    assert 'Only direct member directory shortcuts' in result['input_discovery']['error']


def test_retargeted_shortcut_is_rejected_after_indexing(setup,directory_shortcut):
    config,shared=shared_config(setup)
    target=shared.parent/'old-target';target.mkdir()
    other=shared.parent/'new-target';other.mkdir()
    name=placeholder_triplet(target,101)
    link=directory_shortcut(shared/'24120232',target)
    roots,_,_=bench.paths(config)
    bench.input_triplet(roots,name)
    if link.is_symlink():link.unlink()
    else:link.rmdir()  # Remove this test's junction, keeping its target bytes.
    directory_shortcut(link,other)
    with pytest.raises(bench.BenchmarkFailure,match='changed after discovery'):
        bench.input_triplet(roots,name)


def test_shortcut_checksum_mismatch_still_stops_before_parser(setup,directory_shortcut,monkeypatch):
    config,archives,name=setup
    shared=archives.parent/'shared';shared.mkdir()
    directory_shortcut(shared/'24120232',archives)
    config['input_drive_dir']=str(shared)
    archive=archives/(name+'.tar.gz');archive.write_bytes(b'corrupted archive fixture')
    monkeypatch.setattr(runner,'run',Mock(side_effect=AssertionError('Corrupt shortcut source must not parse')))
    with pytest.raises(bench.BenchmarkFailure) as error:
        bench.operate(config,'smoke')
    assert error.value.category=='checksum_mismatch'
    assert archive.read_bytes()==b'corrupted archive fixture'


def test_walk_lists_only_validated_canonical_directories(setup,directory_shortcut,monkeypatch):
    config,shared=shared_config(setup)
    target=shared.parent/'member-data';target.mkdir()
    placeholder_triplet(target,101)
    link=directory_shortcut(shared/'24120232',target)
    original=Path.iterdir
    seen=[]
    def canonical_only(path):
        assert path!=link,'Must list canonical target, not a retargetable shortcut'
        seen.append(path)
        return original(path)
    monkeypatch.setattr(Path,'iterdir',canonical_only)
    result=bench.operate(config,'plan')
    assert result['input_inventory'][0]['available']
    assert target.resolve() in seen
