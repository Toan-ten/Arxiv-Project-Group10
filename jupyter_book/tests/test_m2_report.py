"""M2 snapshots distinguish missing evidence, valid zero and corrupted data."""
import importlib.util
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("m2_report_support", ROOT / "report_book/m2/report_support.py")
support = importlib.util.module_from_spec(spec)
spec.loader.exec_module(support)


def test_pending_values_do_not_expose_example_numbers():
    assert support.m2_value({"is_placeholder": True, "time_metrics": {"total": 123}}, "time_metrics", "total") is None
    assert support.m2_value({"is_placeholder": False, "time_metrics": {"total": 0}}, "time_metrics", "total") == 0
    assert support.formatted(None) == "Chưa có số đo"


def test_optional_missing_and_corrupted_artifact_are_distinct(tmp_path, monkeypatch):
    monkeypatch.setattr(support, "ROOT", tmp_path)
    (tmp_path / "data").mkdir()
    assert support.read_artifact("missing.json", optional=True)["is_placeholder"]
    (tmp_path / "data/bad.json").write_text("not json", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        support.read_artifact("bad.json", optional=True)


def test_m2_notebooks_execute_even_when_only_snapshot_changes():
    for path in (ROOT / "report_book/m2").glob("*.ipynb"):
        notebook = json.loads(path.read_text(encoding="utf-8"))
        frontmatter = "".join(notebook["cells"][0]["source"]).split("---", 2)[1]
        assert yaml.safe_load(frontmatter)["execute"]["cache"] is False
        assert notebook["metadata"]["kernelspec"]["name"] == "python3"


def test_placeholder_benchmark_does_not_render_sample_hardware(monkeypatch):
    tables, messages = [], []
    monkeypatch.setattr(support, "table", lambda *args: tables.append(args))
    monkeypatch.setattr(support, "notice", messages.append)
    support.m2_benchmark()
    assert len(tables) == 1
    assert all(row[1] is None for row in tables[0][2])
    assert "Chưa có benchmark" in messages[0]


def test_pull_request_build_cannot_deploy_pages():
    config = yaml.load((ROOT / ".github/workflows/deploy-book.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    assert config["on"]["pull_request"]["branches"] == ["main"]
    assert config["jobs"]["deploy"]["if"] == "github.ref == 'refs/heads/main'"
    assert config["permissions"] == {"contents": "read"}
