"""E5: dữ liệu thiếu, phân vị, identity và giới hạn không bị che bởi tổng nhóm."""
import copy
import csv
import hashlib
import json

import pytest

from scripts import m1_safety_limits_report as e5

FAKE_RUNTIME = "1fb4f6f0b30461a1ce0a95bde2bec0205c1dc1cf"


@pytest.fixture(autouse=True)
def fake_member_runtimes(monkeypatch):
    """Thành viên giả "1", "2" dùng runtime khai báo riêng, như config thật theo MSSV."""
    monkeypatch.setitem(e5.FINAL_RUNTIMES, "member_runtimes", {"1": FAKE_RUNTIME, "2": FAKE_RUNTIME})


def version(**updates):
    return {"versioned_id": "2501.00001v1", "status": "success",
            "content_type": "application/gzip", "error": None,
            "archive_bytes": 100, "extracted_bytes": 200, "kept_bytes": 10,
            "files": ["main.tex"], "removed_files": 2,
            "bbl_policy": {"items": [{"status": "removed_bib_present"}]}, **updates}


def validation(member="1", **updates):
    return {"mssv": member, "code_commit": FAKE_RUNTIME, "status": "completed",
            "scope": "member_full_assignment", "updated_at": "2026-12-02T00:00:00Z",
            "cohorts": {"1": {"integrity": {"papers": {"2501.00001": {
                "arxiv_id": "2501.00001", "mssv": member,
                "versions": {"v1": version()},
            }}}}}, **updates}


def inputs(tmp_path, members=("1", "2")):
    root = tmp_path / "input"
    root.mkdir()
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"members": [{"mssv": m} for m in members]}))
    return root, config


def save(root, member="1", name="a", **updates):
    path = root / member / "06_validation" / name / "validation_report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(validation(member, **updates)))
    return path


def test_quantiles_and_missing():
    stats = e5.distribution([0, 100], 3)
    assert [stats[k] for k in ("p50", "p90", "p99", "p99.9", "max")] == [50, 90, 99, 99.9, 100]
    assert stats["missing"] == 1
    assert e5.distribution([], 0)["max"] is None
    assert e5.summarize([])["metrics"]["archive_bytes"]["over_rate"]["value"] is None


def test_missing_member_and_read_only_inputs(tmp_path):
    root, config = inputs(tmp_path)
    path = save(root)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    report = e5.build_report(root, config)
    assert report["status"] == "INCOMPLETE"
    assert report["missing_members"] == ["2"]
    assert report["members"]["2"]["metrics"]["archive_bytes"]["p50"] is None
    assert report["group"]["versions"] == 1
    assert report["group"]["metrics"]["source_files_lower_bound"]["max"] == 4
    assert report["group"]["metrics"]["archive_members"]["n"] == 0
    assert report["s2"]["evidence_status"] == "chưa có bằng chứng"
    e5.write_outputs(report, tmp_path / "output" / "e5")
    with (tmp_path / "output/e5.csv").open() as stream:
        assert len(list(csv.DictReader(stream))) == 22
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    with pytest.raises(ValueError, match="ngoài cây"):
        e5.write_outputs(report, root / "result")


def test_newest_invalid_runtime_does_not_fall_back(tmp_path):
    root, config = inputs(tmp_path, ("1",))
    save(root)
    save(root, name="b", code_commit="old", updated_at="2026-12-03T00:00:00Z")
    report = e5.build_report(root, config)
    assert report["status"] == "INCOMPLETE"
    assert report["members"]["1"]["status"] == "INVALID"
    assert report["group"]["versions"] == 0


def test_group_recomputes_quantiles_and_does_not_combine_snapshots(tmp_path):
    root, config = inputs(tmp_path)
    save(root)
    v = validation("2")
    versions = v["cohorts"]["1"]["integrity"]["papers"]["2501.00001"]["versions"]
    versions["v1"]["archive_bytes"] = 300
    versions["v2"] = version(versioned_id="2501.00001v2", archive_bytes=500)
    save(root, "2", **{k: value for k, value in v.items() if k != "mssv"})
    save(root, name="old", updated_at="2026-12-01T00:00:00Z")
    report = e5.build_report(root, config)
    assert report["status"] == "COMPLETE"
    assert report["group"]["metrics"]["archive_bytes"]["p50"] == 300
    assert report["group"]["versions"] == 3


def test_unsafe_archive_does_not_fabricate_extracted_or_member_measurements():
    report = validation()
    records = report["cohorts"]["1"]["integrity"]["papers"]["2501.00001"]["versions"]
    records["v1"] = version(status="unsafe_archive", extracted_bytes=None,
                             kept_bytes=None, removed_files=None, files=[],
                             bbl_policy=None, error={"message": "Conflicting path"})
    result = e5.summarize(e5.version_rows(report, "1"))
    assert result["metrics"]["archive_bytes"]["n"] == 1
    for metric in ("extracted_bytes", "kept_bytes", "source_files_lower_bound", "archive_members"):
        assert result["metrics"][metric]["n"] == 0
        assert result["metrics"][metric]["max"] is None
    assert result["exceptions"][0]["error"] == {"message": "Conflicting path"}


def test_limit_equality_overflow_and_error_ids():
    rows = e5.version_rows(validation(), "1")
    rows[0]["archive_bytes"] = e5.LIMITS["archive_bytes"]
    other = {**rows[0], "versioned_id": "2501.00001v2", "status": "size_limit",
             "archive_bytes": e5.LIMITS["archive_bytes"] + 1,
             "kept_bytes": None, "extracted_bytes": None}
    result = e5.summarize([*rows, other])
    archive = result["metrics"]["archive_bytes"]
    assert archive["equal_ids"] == ["2501.00001v1"]
    assert archive["over_ids"] == ["2501.00001v2"]
    assert archive["over_rate"]["value"] == .5
    assert result["metrics"]["kept_bytes"]["missing"] == 1
    assert result["exceptions"][0]["versioned_id"] == "2501.00001v2"


@pytest.mark.parametrize("bad", [-1, True, 1.5, "10"])
def test_invalid_measurements_rejected(bad):
    report = validation()
    report["cohorts"]["1"]["integrity"]["papers"]["2501.00001"]["versions"]["v1"]["archive_bytes"] = bad
    with pytest.raises(ValueError):
        e5.version_rows(report, "1")


def test_duplicate_and_identity_mismatch_rejected():
    report = validation()
    report["cohorts"]["2"] = copy.deepcopy(report["cohorts"]["1"])
    with pytest.raises(ValueError, match="trùng"):
        e5.version_rows(report, "1")
    report = validation()
    report["cohorts"]["1"]["integrity"]["papers"]["2501.00001"]["versions"]["v1"]["versioned_id"] = "wrong"
    with pytest.raises(ValueError, match="identity"):
        e5.version_rows(report, "1")


def test_s2_does_not_treat_serialized_size_or_cap_as_http_measurement(tmp_path):
    path = tmp_path / "s2" / "cohort_0001.manifest.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"max_response_bytes": 10_000_000, "body": "long text"}))
    assert e5.s2_measurements(tmp_path)["distribution"]["n"] == 0
    path.write_text(json.dumps({"http": [{"response_bytes": 10_000_001}, {"response_bytes": 10_000_000}]}))
    report = e5.s2_measurements(tmp_path)
    assert report["over_count"] == report["equal_count"] == 1
    assert "long text" not in json.dumps(report)


def test_cli_incomplete_and_output_json(tmp_path, capsys):
    root = tmp_path / "input"
    root.mkdir()
    assert e5.main(["--root", str(root), "--out-prefix", str(tmp_path / "result")]) == 1
    assert "INCOMPLETE" in capsys.readouterr().out
    assert json.loads((tmp_path / "result.json").read_text())["group"]["versions"] == 0


def test_repository_runtime_config_declares_every_member():
    real = json.loads((e5.REPO / "config" / "m1_final_runtimes.json").read_text(encoding="utf-8"))
    members = [m["mssv"] for m in json.loads((e5.REPO / "config" / "group10_id_ranges.json").read_text())["members"]]
    assert sorted(real["member_runtimes"]) == sorted(members)
