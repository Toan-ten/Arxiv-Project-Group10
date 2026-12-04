"""Offline-only notebook contracts; never execute Drive, pip or parser cells."""
import ast
import hashlib
import json
from pathlib import Path
from unittest.mock import Mock
import pytest
import nbformat

ROOT=Path(__file__).resolve().parents[1]
PATH=ROOT/"notebooks/m2/m2_b2_colab_pilot.ipynb"


def notebook():return nbformat.read(PATH,as_version=4)


def test_notebook_is_valid_unexecuted_and_cpu_only():
    nb=notebook();nbformat.validate(nb)
    for index,cell in enumerate(nb.cells):
        if cell.cell_type=="code":
            compile(cell.source,str(index),"exec")
            assert cell.outputs==[] and cell.execution_count is None
    text="\n".join(c.source for c in nb.cells)
    assert "COLAB_GPU" in text and "COLAB_TPU_ADDR" in text
    assert "m2_colab_benchmark" not in text and "m2_colab_recovery" not in text


def configuration():
    cell=next(c for c in notebook().cells if c.cell_type=="code" and 'CANDIDATE_COMMIT =' in c.source)
    namespace={};exec(cell.source,namespace);return namespace


def test_no_unreviewed_release_pin_and_only_one_cohort_by_default():
    ns=configuration()
    assert ns["COHORT_NUMBER"]==101
    ns["CANDIDATE_COMMIT"]=""
    with pytest.raises(ValueError,match="SHA"):ns["validate_config"]()
    ns.update(CANDIDATE_COMMIT="a"*40,STUDENT_ID="24120232")
    assert ns["validate_config"]()
    ns["COHORT_NUMBER"]=[101,102]
    with pytest.raises(ValueError,match="COHORT_NUMBER"):ns["validate_config"]()


def test_all_source_and_helper_byte_pins_match_current_qualified_files():
    setup=next(c for c in notebook().cells if c.cell_type=="code" and "EXPECTED_SOURCE_FILES =" in c.source)
    pins={n.targets[0].id:ast.literal_eval(n.value) for n in ast.parse(setup.source).body
          if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id in {"EXPECTED_SOURCE_FILES","EXPECTED_HELPERS","EXPECTED_FINGERPRINT","EXPECTED_REQUIREMENTS","EXPECTED_RANGES"}}
    sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    actual={p.relative_to(ROOT).as_posix():sha(p) for p in sorted((ROOT/"src/m2").glob("*.py"))}
    assert pins["EXPECTED_SOURCE_FILES"]==actual
    assert pins["EXPECTED_FINGERPRINT"]==hashlib.sha256(b"".join(p.read_bytes() for p in sorted((ROOT/"src/m2").glob("*.py")))).hexdigest()
    assert all(sha(ROOT/p)==h for p,h in pins["EXPECTED_HELPERS"].items())
    assert sha(ROOT/"requirements-m2.txt")==pins["EXPECTED_REQUIREMENTS"]
    assert sha(ROOT/"config/group10_id_ranges.json")==pins["EXPECTED_RANGES"]


def runner_namespace():
    source=next(c.source for c in notebook().cells if c.cell_type=="code" and "def run_b2(" in c.source)
    func=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=="run_b2")
    flow=Mock();flow.operate.return_value={"writes":False}
    ns=dict(validate_config=lambda:True,STUDENT_ID="24120232",COHORT_NUMBER=101,
        INPUT_DRIVE_DIR="/input",OUTPUT_DRIVE_DIR="/output",CANDIDATE_COMMIT="a"*40,
        PLAN_CONFIG_STATE=("24120232",101,"/input","/output","a"*40),
        PLAN_CONFIG=dict(cohorts=[dict(number=101)],output_root="/output/full-cohort"),
        SMOKE_PUBLICATION="2502.08235",Path=Path,flow=flow,json=json)
    exec(compile(ast.Module(body=[func],type_ignores=[]),"run_b2","exec"),ns)
    return ns,flow


def test_smoke_is_publication_complete_subset_with_separate_output():
    ns,flow=runner_namespace();ns["run_b2"]("run",smoke=True)
    cfg,action=flow.operate.call_args.args
    assert action=="run" and cfg["cohorts"]==[dict(number=101,papers=["2502.08235"])]
    assert cfg["output_root"]==str(Path("/output")/"smoke")
    assert ns["PLAN_CONFIG"]["cohorts"]==[dict(number=101)]


def test_run_resume_and_report_keep_same_config_and_do_not_use_a_campaign():
    ns,flow=runner_namespace()
    for action in ("run","run","report"):ns["run_b2"](action)
    assert [c.args[1] for c in flow.operate.call_args_list]==["run","run","report"]
    assert all(c.args[0]==ns["PLAN_CONFIG"] for c in flow.operate.call_args_list)
    ns["COHORT_NUMBER"]=102
    with pytest.raises(RuntimeError,match="Plan"):ns["run_b2"]("run")
    assert flow.operate.call_count==3


def test_plan_requires_setup_sha_and_complete_triplet_before_campaign_writes():
    source=next(c.source for c in notebook().cells if c.cell_type=="code" and "def run_b2(" in c.source)
    assert "b2.git_head(CODE_DIR) != CANDIDATE_COMMIT" in source
    assert all(s in source for s in [".tar.gz", ".manifest.json", ".tar.gz.sha256", "if missing: raise FileNotFoundError"])
    assert 'PLAN = run_b2("plan")' in source


def test_pilot_source_manifest_matches_all_runtime_bytes_and_is_not_production():
    m=json.loads((ROOT/"config/m2_b2_pilot_source.json").read_bytes())
    assert m["release_kind"]=="one_cohort_pilot_candidate" and m["production_release"] is False
    assert m["allow_a_checkpoint_reuse"] is False and m["allow_cross_fingerprint_resume"] is False
    assert m["minimum_python"]==[3,11] and m["runtime"]=="cpu-only"
    for rel,h in {**m["source_files"],**m["helper_files"]}.items():
        assert hashlib.sha256((ROOT/rel).read_bytes()).hexdigest()==h
    setup=next(c.source for c in notebook().cells if c.cell_type=="code" and "EXPECTED_SOURCE_MANIFEST_SHA256 =" in c.source)
    value=next(n.value.value for n in ast.parse(setup).body if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id=="EXPECTED_SOURCE_MANIFEST_SHA256")
    assert value==hashlib.sha256((ROOT/"config/m2_b2_pilot_source.json").read_bytes()).hexdigest()
    assert 'runtime_profile["base_commit"] != CANDIDATE_COMMIT' in setup


def test_published_runtime_pin_has_exact_source_helper_and_manifest_git_blobs():
    import subprocess,re
    commit=configuration()["CANDIDATE_COMMIT"]
    if not commit:
        # Pre-publication source commit only. Notebook remains fail-closed.
        assert "DRAFT" in notebook().cells[0].source
        return
    assert re.fullmatch(r"[0-9a-f]{40}",commit)
    m=json.loads((ROOT/"config/m2_b2_pilot_source.json").read_bytes())
    for rel,h in {**m["source_files"],**m["helper_files"],"config/m2_b2_pilot_source.json":hashlib.sha256((ROOT/"config/m2_b2_pilot_source.json").read_bytes()).hexdigest()}.items():
        blob=subprocess.check_output(["git","-C",str(ROOT),"show",commit+":"+rel])
        assert hashlib.sha256(blob).hexdigest()==h,rel
