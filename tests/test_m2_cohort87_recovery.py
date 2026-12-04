"""Minimal cohort87 bibliography fail-soft and notebook release checks."""
import ast
import copy
from pathlib import Path
from unittest.mock import Mock
import nbformat
import pytest
from scripts import m2_coverage_colab as m
from test_m2_coverage_colab import triplet


def test_actual_missing_mapping_guard_is_caught_and_cohort87_continues(tmp_path,monkeypatch):
    archives=triplet(tmp_path,number=87,papers=2)
    class Inline:
        def __init__(self,seconds):self.spent={}
        def __call__(self,v,fn,args):return fn(*args)
    monkeypatch.setattr(m,'VersionExecutor',Inline)
    monkeypatch.setattr(m,'call_with_timeout',lambda fn,args,seconds:fn(*args))
    owner,ids=m.archive.expected_ids(87);assert owner=='24120035'
    original=m.release.bibliography_policy;observed=[]
    def policy(payloads,**kwargs):
        if payloads[0]['versions'][0]['arxiv_id']==ids[0]:
            payloads=copy.deepcopy(payloads)
            row=payloads[0]['versions'][0]
            evidence=copy.deepcopy(row['bibliography_evidence'][0]);evidence['projected_key']='unmapped_fixture_projection'
            row['bibliography_scope_evidence']=[evidence]
            try:return original(payloads,**kwargs)
            except ValueError as error:
                observed.append(str(error));raise
        return original(payloads,**kwargs)
    monkeypatch.setattr(m.release,'bibliography_policy',policy)
    cfg=dict(student_id=owner,start_cohort=87,end_cohort=87,workers=1,input_roots=[str(archives)],output_root=str(tmp_path/'shared'),scratch_root=str(tmp_path/'scratch'),runtime_sha=m.PARSER_SHA,local_development=True,parse_timeout_seconds=300)
    # Test-owned old campaign sentinel: the new selection must not overwrite it.
    old=Path(cfg['output_root'])/owner/'old-campaign';old.mkdir(parents=True);sentinel=old/'preserve.json';sentinel.write_bytes(b'old checkpoint evidence')
    result=m.operate(cfg,'resume');ctx=m.context(cfg)
    assert observed==['Missing own-version canonical bibliography mapping']
    assert result['versions']==4 and result['statuses']==dict(failed=2,strict_success=1,partial_success=1)
    assert result['cohorts_completed']==[87] and result['cohorts_pending']==[]
    assert ctx['campaign'].parent==old.parent and ctx['campaign']!=old
    assert sentinel.read_bytes()==b'old checkpoint evidence'
    paths=list((ctx['campaign']/'checkpoints').glob('*.json.gz'));assert len(paths)==2
    marker=(ctx['campaign']/'completed/0087.json').read_bytes()
    monkeypatch.setattr(m,'_publication_worker',Mock(side_effect=AssertionError('Do not parse verified checkpoint')))
    assert m.operate(cfg,'resume')==result
    assert (ctx['campaign']/'completed/0087.json').read_bytes()==marker
    assert sentinel.read_bytes()==b'old checkpoint evidence'


def test_existing_bibliography_guard_and_corruption_policy_remain_strict():
    assert not m.fatal_failure(ValueError('Missing own-version canonical bibliography mapping'))
    assert m.fatal_failure(ValueError('Checkpoint checksum differs'))
    assert m.fatal_failure(ValueError('Wrong provenance'),stage='output')


def test_cohort87_notebook_immutable_pins_four_cells_and_exact_selection():
    nb=nbformat.read(m.REPO/'notebooks/m2/M2_Cohort87_FailSoft_Recovery.ipynb',as_version=4);nbformat.validate(nb)
    cells=[c for c in nb.cells if c.cell_type=='code'];assert len(cells)==4
    for cell in cells:ast.parse(cell.source)
    assert all(c.execution_count is None and c.outputs==[] for c in cells)
    assert 'RUNTIME_SHA = "4348ceeefd92cda7971a07b866e318e2fcf83eb6"' in cells[0].source
    assert 'TOOLS_SHA = "22c4523e1b3e74e57c1de81ee4a07c68d312ee67"' in cells[0].source
    config={node.targets[0].id:node.value.value for node in ast.parse(cells[1].source).body if isinstance(node,ast.Assign) and isinstance(node.value,ast.Constant)}
    assert (config['STUDENT_ID'],config['START_COHORT'],config['END_COHORT'])==('24120035',87,87)
    assert config['INPUT_ROOT']=='/content/drive/MyDrive/M1-final-2026-12-03-full/24120035/01_archives'
    assert config['OUTPUT_ROOT']=='/content/drive/MyDrive/M2_Group10_Output_Final'
    assert 'invoke("configure")' in cells[1].source
    assert cells[2].source.strip()=='invoke("resume")' and cells[3].source.strip()=='invoke("report")'
