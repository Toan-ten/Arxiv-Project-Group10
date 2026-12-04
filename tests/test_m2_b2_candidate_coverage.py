"""Candidate coverage qualification is independent of immutable published pins."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest
from scripts import m2_b2_coverage as cov, m2_b2_release as b2, m2_b2_audit as audit
from src.m2 import runner
from tests.test_m2_b2_coverage import config, no_parquet_export


def test_candidate_profile_pins_one_actual_source_snapshot_and_complete_helpers():
    value = cov.candidate_profile()
    files = sorted((b2.REPO / "src/m2").glob("*.py"))
    assert value["profile_kind"] == "candidate_qualification"
    assert value["base_commit"] == b2.git_head(b2.REPO)
    assert value["source_files"] == {p.relative_to(b2.REPO).as_posix(): audit.sha(p) for p in files}
    assert value["parser_fingerprint"] == runner.digest(b"".join(p.read_bytes() for p in files))
    assert set(value["helper_files"]) == {*b2.HELPERS, cov.SELF, cov.archive.SELF}
    assert all(audit.sha(b2.REPO / p) == h for p, h in value["helper_files"].items())
    assert value["production_release"] is False
    assert value["allow_native_checkpoint_reuse"] is False
    assert value["allow_cross_fingerprint_resume"] is False
    assert "pilot_manifest_sha256" not in value
    assert value["bibliography_policy"] == b2.POLICY


@pytest.mark.parametrize("part", ["source", "helper", "fingerprint", "base", "requirements", "ranges", "source_inventory", "helper_inventory", "policy", "kind"])
def test_candidate_rejects_mismatched_actual_identity_before_any_write(config, part):
    path = Path(config["manifest"])
    value = cov.candidate_profile()
    if part == "source": value["source_files"]["src/m2/parser.py"] = audit.sha(b2.REPO / "src/m2/latex.py")
    elif part == "helper": value["helper_files"][cov.SELF] = audit.sha(b2.REPO / cov.archive.SELF)
    elif part == "fingerprint": value["parser_fingerprint"] = "0" * 64
    elif part == "base": value["base_commit"] = "0" * 40
    elif part == "requirements": value["requirements_sha256"] = "0" * 64
    elif part == "ranges": value["ranges_sha256"] = "0" * 64
    elif part == "source_inventory": value["source_files"].pop("src/m2/parser.py")
    elif part == "helper_inventory": value["helper_files"].pop(cov.SELF)
    elif part == "policy": value["bibliography_policy"] = "unverified"
    else: value["profile_kind"] = "published"
    path.write_bytes(runner.encoded(value))
    with pytest.raises(ValueError, match="profile|identity|bytes"):
        cov.operate(config, "plan")
    assert not Path(config["output_root"]).exists()
    assert not Path(config["scratch_root"]).exists()


def test_old_pilot_source_hashes_cannot_be_combined_with_current_fingerprint(config):
    value = cov.candidate_profile()
    pilot = audit.read(b2.REPO / "config/m2_b2_pilot_source.json")
    assert pilot["source_files"] != value["source_files"]
    value["source_files"] = pilot["source_files"]
    Path(config["manifest"]).write_bytes(runner.encoded(value))
    with pytest.raises(ValueError): cov.operate(config, "plan")
    assert not Path(config["output_root"]).exists()


def test_candidate_cannot_claim_a_published_runtime_even_with_a_real_old_sha(config):
    config.pop("local_qualification")
    config["runtime_commit"] = "e112678454000c667cfc8d9e864eddd60c20bc32"
    with pytest.raises(ValueError, match="Candidate.*local_qualification"):
        cov.operate(config, "plan")
    assert not Path(config["output_root"]).exists()


@pytest.mark.parametrize("value", [1, "True", None])
def test_candidate_opt_in_must_be_boolean(config, value):
    config["local_qualification"] = value
    with pytest.raises(ValueError, match="boolean"):
        cov.operate(config, "plan")


def test_published_profiles_are_not_accepted_as_candidate(config):
    config["manifest"] = str(b2.REPO / cov.PROFILE)
    with pytest.raises(ValueError, match="candidate.*profile|Candidate.*profile"):
        cov.operate(config, "plan")


def test_candidate_freeze_is_explicit_immutable_and_preserves_published_files(tmp_path):
    published = [b2.REPO / cov.PROFILE, b2.REPO / "config/m2_b2_pilot_source.json"]
    before = {p: p.read_bytes() for p in published}
    target = tmp_path / "candidate.json"
    manifest = cov.freeze_candidate(target)
    assert audit.read(target) == manifest == cov.candidate_profile()
    assert cov.verify(target, b2.git_head(b2.REPO), local_qualification=True) == manifest
    original = target.read_bytes()
    assert cov.freeze_candidate(target) == manifest and target.read_bytes() == original
    target.write_bytes(b"different existing evidence")
    with pytest.raises(ValueError, match="differs"): cov.freeze_candidate(target)
    assert target.read_bytes() == b"different existing evidence"
    for path in published:
        with pytest.raises(ValueError, match="outside"): cov.freeze_candidate(path)
    assert all(p.read_bytes() == data for p, data in before.items())


def test_candidate_writer_lock_is_never_overwritten_or_removed(config):
    root = Path(cov.operate(config, "plan")["campaign"])
    root.mkdir(parents=True)
    with b2.writer(root):
        lock = root / ".b2-writer.lock"
        before = lock.read_bytes()
        with pytest.raises(ValueError, match="writer lock"):
            cov.operate(config, "run")
        assert lock.read_bytes() == before
        assert not list(root.rglob("receipts/*/*.json"))
        assert not list(root.rglob("completed/*.json"))
    assert not lock.exists()
    assert cov.operate(config, "run")["summary"]["versions"] == 8


def test_candidate_receipt_selection_and_checksum_fail_closed(config):
    result = cov.operate(config, "run")
    root = Path(result["campaign"])
    receipt = next(root.glob("receipts/*/*.json"))
    value = audit.read(receipt)
    value["payload"]["versions"][0]["version"] = 999
    value["sha256"] = runner.digest(runner.encoded(value["payload"]))
    receipt.write_bytes(runner.encoded(value))
    with pytest.raises(ValueError, match="provenance/selection"):
        cov.operate(config, "resume")


def test_candidate_foreign_version_bibliography_never_creates_completion(config, monkeypatch):
    original = runner.parse_versions
    def invalid(*args, **kwargs):
        payload = original(*args, **kwargs)
        payload["versions"][0]["bibliography_evidence"] = []
        return payload
    monkeypatch.setattr(runner, "parse_versions", invalid)
    with pytest.raises(ValueError, match="own version"):
        cov.operate(config, "run")
    root = Path(cov.operate(config, "plan")["campaign"])
    assert not list(root.glob("completed/*.json"))
    assert not list(root.glob("receipts/*/*.json"))


def test_candidate_cli_requires_separate_explicit_manifest(tmp_path):
    result = subprocess.run([sys.executable, "-X", "utf8", "-B", "-m", "scripts.m2_b2_coverage", "freeze-candidate"],
                            cwd=b2.REPO, capture_output=True, text=True)
    assert result.returncode != 0 and "--manifest" in result.stderr
    target = tmp_path / "cli-candidate.json"
    result = subprocess.run([sys.executable, "-X", "utf8", "-B", "-m", "scripts.m2_b2_coverage", "freeze-candidate", "--manifest", str(target)],
                            cwd=b2.REPO, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert audit.read(target) == cov.candidate_profile()


def test_published_pilot_and_coverage_blobs_remain_pinned_to_original_commits():
    import ast
    import nbformat
    for notebook, variable, profile in [
        ("m2_b2_colab_pilot.ipynb", "CANDIDATE_COMMIT", "config/m2_b2_pilot_source.json"),
        ("m2_b2_coverage_benchmark.ipynb", "COVERAGE_COMMIT", cov.PROFILE),
    ]:
        nb = nbformat.read(b2.REPO / "notebooks/m2" / notebook, as_version=4)
        config_source = next(c.source for c in nb.cells if c.cell_type == "code" and variable + " =" in c.source)
        tree = ast.parse(config_source)
        commit = next(n.value.value for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id == variable)
        recorded = audit.read(b2.REPO / profile)
        for path, expected in {**recorded["source_files"], **recorded["helper_files"], profile: audit.sha(b2.REPO / profile)}.items():
            blob = subprocess.check_output(["git", "-C", str(b2.REPO), "show", commit + ":" + path])
            assert hashlib.sha256(blob).hexdigest() == expected, path


@pytest.mark.parametrize("mutation", ["representation", "helper_identity"])
def test_candidate_profile_changes_during_parse_stop_before_receipt(config, monkeypatch, mutation):
    manifest = Path(config["manifest"])
    original_bytes = manifest.read_bytes()
    original = cov.parse_publication
    def changed(*args, **kwargs):
        result = original(*args, **kwargs)
        if mutation == "representation":
            manifest.write_bytes(original_bytes + b"\n")
        else:
            data = json.loads(original_bytes)
            data["helper_files"][cov.SELF] = audit.sha(b2.REPO / cov.archive.SELF)
            manifest.write_bytes(runner.encoded(data))
        return result
    campaign = Path(cov.operate(config, "plan")["campaign"])
    with monkeypatch.context() as active:
        active.setattr(cov, "parse_publication", changed)
        with pytest.raises(ValueError, match="profile|identity"):
            cov.operate(config, "run")
    assert not list(campaign.glob("receipts/*/*.json"))
    assert not list(campaign.glob("completed/*.json"))
    partial = next(campaign.glob("reports/*/benchmark_summary.json"))
    assert audit.read(partial)["processing_status"] == "PARTIAL"
    manifest.write_bytes(original_bytes)  # Restore fixture evidence only, never production data.
    assert cov.operate(config, "resume")["summary"]["versions"] == 8
