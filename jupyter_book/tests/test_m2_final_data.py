"""Cross-source scientific invariants for the actual final M2 report bundle."""
import importlib.util
import json
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "report_book/data/m2_final"
spec = importlib.util.spec_from_file_location("m2_final", ROOT / "report_book/m2/final_report.py")
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


def test_actual_version_inventory_and_outcome_denominators():
    d = report.load()
    v = d["versions"]
    assert len(v) == 32257 and v.arxiv_id.nunique() == 20000
    assert not v.duplicated(["arxiv_id", "version"]).any()
    assert v.status.value_counts().to_dict() == {"strict_success": 16402, "partial_success": 11064, "failed": 4655, "diagnostic_only": 136}
    group = d["benchmark"]["group"]
    assert v.status.eq("strict_success").mean() == pytest.approx(group["strict_success_rate"])
    assert v.status.isin(report.STATES[:2]).mean() == pytest.approx(group["body_export_coverage_proxy_rate"])
    coverage = report.paper_coverage(v)
    assert (coverage.min_version == 1).all() and (coverage.max_version == coverage.versions).all()


def test_actual_cohort_member_resource_and_storage_reconciliation():
    d = report.load()
    c, m, g = d["cohorts"], d["members"], d["benchmark"]["group"]
    assert len(c) == 200 and set(c.cohort) == set(range(1, 201))
    assert c.groupby("member").size().eq(50).all()
    assert c.wall_seconds.sum() == pytest.approx(g["total_cohort_wall_seconds"])
    assert c.active_parsing_seconds.sum() == pytest.approx(g["active_parsing_wall_seconds_summed"])
    assert int(c.peak_tree_rss_bytes.max()) == 962330624
    assert int(m.final_output_storage_bytes.sum()) == 1033518985
    assert d["merge"]["consolidated_parquet_bytes"] != int(m.final_output_storage_bytes.sum())
    for name in m.name:
        assert c.loc[c.member == name, "wall_seconds"].sum() == pytest.approx(d["benchmark"]["members"][name]["total_cohort_wall_seconds"])


def test_kind_profile_and_verification_boundary_are_preserved():
    d = report.load()
    assert d["merge"]["verified"] is True and d["merge"]["dataset_ready"] is False
    assert int(d["kinds"]["count"].sum()) == d["merge"]["tables"]["elements"] == 8925857
    assert d["merge"]["parquet_profiles"]["elements"]["full_sha256_verified"] is True
    assert d["benchmark"]["group"]["before_dedup_element_count"] == "not_measured"
    assert d["benchmark"]["group"]["before_dedup_bibtex_count"] == "not_measured"


def test_compact_inputs_do_not_publish_private_source_paths():
    d = report.load()
    assert "student_id" not in d["cohorts"].columns
    assert "source_resource_file" not in d["cohorts"].columns
    assert "mssv" not in d["versions"].columns
    for path in DATA.iterdir():
        if path.suffix in {".json", ".csv"}:
            text = path.read_text(encoding="utf-8")
            assert "/content/drive/" not in text and "MyDrive/" not in text


def test_statistics_and_performance_render_from_actual_inputs(monkeypatch):
    figures, tables = [], []
    monkeypatch.setattr(report, "show", lambda *args, **kwargs: figures.append(args[0]))
    monkeypatch.setattr(report, "table", lambda *args: tables.append(args))
    monkeypatch.setattr(report, "note", lambda *args: None)
    report.m2_results()
    report.m2_benchmark()
    assert len(figures) == 8
    assert len(tables) >= 10
    # The displayed extraction rate keeps the full per-member denominator.
    v = report.load()["versions"]
    expected = [100 * v.loc[v.member == name, "status"].isin(report.STATES[:2]).mean()
                for name in report.load()["members"].name]
    assert list(figures[0].data[0].y) == pytest.approx(expected)
    assert expected == pytest.approx([85.86, 85.65, 84.88, 84.27], abs=.005)
    assert list(figures[0].data[0].x) == ["Khôi", "Đạt", "Toàn", "Tuấn Anh"]


def test_receipt_detects_changed_report_input(tmp_path):
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    from prepare_m2_final import validate_bundle
    (tmp_path / "members.csv").write_text("changed", encoding="utf-8")
    (tmp_path / "receipt.json").write_text(json.dumps({"outputs_sha256": {"members.csv": "0" * 64}}), encoding="utf-8")
    with pytest.raises(ValueError, match="Report input changed"):
        validate_bundle(tmp_path)
