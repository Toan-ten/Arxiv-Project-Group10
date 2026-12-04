"""Xuất xứ phiên M1: runtime SHA và môi trường ghi vào mọi session/observation."""
import json
from types import SimpleNamespace
from unittest.mock import patch

from src.m1.runtime import provenance
from src.m1.storage.layout import DriveLayout
from src.m1.runtime.sessions import observe_stage, start_session_envelope

PIN = "0123456789abcdef0123456789abcdef01234567"
COLAB_CPU = {"COLAB_RELEASE_TAG": "release-colab-20261201", "COLAB_GPU": "0", "M1_RUNTIME_COMMIT": PIN}


def test_pinned_commit_wins_and_invalid_pin_falls_back_to_git():
    with patch.dict("os.environ", {"M1_RUNTIME_COMMIT": PIN}):
        assert provenance.runtime_commit() == PIN
    with patch.dict("os.environ", {"M1_RUNTIME_COMMIT": "not-a-sha"}), \
            patch.object(provenance, "_git", return_value="f" * 40 + "\n"):
        assert provenance.runtime_commit() == "f" * 40
    with patch.dict("os.environ", {"M1_RUNTIME_COMMIT": ""}), \
            patch.object(provenance, "_git", return_value=None):
        assert provenance.runtime_commit() is None
        assert provenance.runtime_dirty() is None


def test_environment_uses_explicit_colab_variables_only():
    with patch.dict("os.environ", COLAB_CPU, clear=True):
        env = provenance.environment()
    assert env["is_colab"] is True and env["provider"] == "colab" and env["accelerator"] == "cpu"
    with patch.dict("os.environ", {"COLAB_RELEASE_TAG": "x", "COLAB_GPU": "1"}, clear=True):
        assert provenance.environment()["accelerator"] == "gpu"
    with patch.dict("os.environ", {}, clear=True):
        local = provenance.environment()
    # Không có biến Colab: là máy local, không khẳng định loại accelerator.
    assert local["is_colab"] is False and local["provider"] == "local" and local["accelerator"] is None


def test_session_and_stage_record_runtime_and_environment(tmp_path):
    layout = DriveLayout(tmp_path / "24120260")
    with patch.dict("os.environ", COLAB_CPU), patch.object(provenance, "_git", return_value=""):
        envelope = start_session_envelope(layout.sessions, "a" * 32, "arxiv")
        runner = SimpleNamespace(corpus_dir=tmp_path, scratch_dir=tmp_path, layout=layout)
        observe_stage(runner, "source", 151, lambda: {"status": "ok"}, session_id="a" * 32)
    session = json.loads(envelope.read_text())
    stage = json.loads(next((envelope.parent / "stages").glob("*.json")).read_text())
    assert session["schema_version"] == 2
    assert session["runtime_commit"] == stage["commit"] == PIN
    assert session["runtime_dirty"] is False and stage["runtime_dirty"] is False
    assert session["environment"]["is_colab"] is True
    assert stage["environment"] == session["environment"]


def test_group_benchmark_classifies_new_envelope_as_colab_cpu(tmp_path):
    import scripts.m1_group_benchmark as bench
    layout = DriveLayout(tmp_path / "24120260")
    with patch.dict("os.environ", COLAB_CPU), patch.object(provenance, "_git", return_value=""):
        envelope = json.loads(start_session_envelope(layout.sessions, "b" * 32, "s2").read_text())
    _environments, testbed = bench.machine_evidence([envelope], [])
    assert testbed == "COLAB_CPU"
