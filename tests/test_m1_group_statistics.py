"""Kiểm thống kê bằng bốn bộ official/validation giả, không gọi mạng."""
import csv
import json

import pytest

from scripts import m1_group_statistics as stats
from scripts.m1_final_runtimes import load_final_runtimes
from src.m1.tables.projection import write_table, write_table_shards

RUNTIMES = load_final_runtimes()


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    assignments = {
        "24120010": ["2508.07872", "2508.07873"],
        "24120035": ["2507.16659", "2507.16660", "2507.16661"],
        "24120232": ["2502.08235"],
        "24120260": ["2501.02642"],
    }
    monkeypatch.setattr(stats, "iter_assigned_ids", lambda: iter(
        [(m, aid) for m, ids in assignments.items() for aid in ids]))
    root = tmp_path / "input"
    root.mkdir()
    paths = {}
    for index, (mssv, ids) in enumerate(assignments.items()):
        fingerprint = str(index + 1) * 64
        official = root / mssv / "official" / mssv / "07_tables" / fingerprint / "official"
        papers, references, integrity, statuses, coverage = [], [], {}, {}, []
        for pos, aid in enumerate(ids):
            pdf = index == 0 and pos == 1
            exception = index == 1 and pos == 2
            source_status = "source_incomplete" if exception else "found_source_complete"
            ref_status = "not_found" if pdf else "complete"
            papers.append({"arxiv_id": aid, "title": "Tiêu đề", "authors": ["Tác giả"],
                           "submission_date": "2025-01-01", "revised_dates": [],
                           "venue": "Hội nghị" if pos == 0 else None})
            if pos == 0:
                for ref_id, date in [("hep-th/9901001", None), ("2401.00001", "2024-01-01")]:
                    references.append({"arxiv_id": aid, "ref_arxiv_id": ref_id,
                                       "ref_title": "Tham khảo", "ref_authors": ["A"],
                                       "ref_submission_date": date, "ref_s2_id": "s2-id"})
            versions = {"v1": {"status": "no_tex_source" if pdf else "success",
                               "content_type": "application/pdf" if pdf else "application/gzip",
                               "archive_bytes": 50 if pdf else 100, "kept_bytes": 0 if pdf else 10,
                               "extracted_bytes": 50 if pdf else 500, "removed_files": 1}}
            if index == 0 and pos == 0:
                versions["v2"] = {**versions["v1"], "archive_bytes": 200, "kept_bytes": 20}
            integrity[aid] = {"arxiv_id": aid, "mssv": mssv, "discovery_status": "found",
                              "has_integrity_failure": False, "versions": versions}
            statuses[aid] = {"source_status": source_status, "metadata_status": "complete",
                             "references_status": ref_status, "version_count": len(versions)}
            if ref_status == "complete":
                statuses[aid]["reference_item_count"] = 4 if pos == 0 else 0
            coverage.append({"arxiv_id": aid, "venue_source": "s2_venue" if pos == 0 else ""})
        shards = {table: write_table_shards(rows, table, official / "data", rows_per_shard=2)
                  for table, rows in [("papers", papers), ("references", references)]}
        manifest = {"status": "official", "mssv": mssv, "code_commit": RUNTIMES.member_runtime(mssv),
                    "tables_contract": "m1-tables-v3", "evidence_fingerprint": fingerprint,
                    "selection_fingerprint": fingerprint, "created_at": "2026-12-01T00:00:00Z",
                    "rows": {"papers": len(papers), "references": len(references)}, "shards": shards}
        manifest_path = official / "manifest.json"
        dump(manifest_path, manifest)
        report = {"status": "completed", "mssv": mssv, "rules_version": "m1-validation-v2",
                  "scope": "member_full_assignment", "expected_id_count": len(ids),
                  "code_commit": RUNTIMES.member_runtime(mssv), "selection_fingerprint": fingerprint,
                  "evidence_fingerprint": {"sha256": fingerprint}, "papers": statuses,
                  "cohorts": {str(index): {"integrity": {"papers": integrity}}}, "issues": [],
                  "updated_at": "2026-12-01T00:00:00Z"}
        report_path = root / mssv / "06_validation" / "test" / "validation_report.json"
        dump(report_path, report)
        with (official / "coverage.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=["arxiv_id", "venue_source"])
            writer.writeheader()
            writer.writerows(coverage)
        paths[mssv] = (manifest_path, report_path)
    return root, paths, assignments


def test_full_group_weighted_counts_pdf_and_distributions(campaign):
    root, _, _ = campaign
    summary, rows = stats.build_statistics(root)
    assert summary["status"] == "COMPLETE"
    assert summary["is_placeholder"] is False
    m = summary["group"]["metrics"]
    assert m["crawl_success_assigned"]["numerator"] == 6
    assert m["crawl_success_assigned"]["denominator"] == 7
    assert m["crawl_success_assigned"]["value"] == pytest.approx(600 / 7)
    assert m["average_archive_bytes"]["numerator"] == 850
    assert m["average_kept_bytes"]["numerator"] == 80
    assert m["average_kept_bytes"]["denominator"] == 7
    assert m["average_s2_items"]["numerator"] == 16
    assert m["average_s2_items"]["denominator"] == 6
    assert m["average_reference_rows"]["value"] == pytest.approx(8 / 7)
    assert m["references_not_found_rate"]["numerator"] == 1
    assert m["references_complete_rate"]["numerator"] == 6
    assert m["venue_coverage"]["numerator"] == 4
    assert m["ref_submission_date_coverage"]["value"] == 50
    assert m["legacy_ref_arxiv_id_rate"]["value"] == 50
    buckets = {(r["metric"], r["value"]): r["count"] for r in rows if r["mssv"] == "GROUP"}
    assert buckets["versions_per_paper", "2"] == 1
    assert buckets["version_status", "no_tex_source"] == 1
    assert buckets["content_type", "application/pdf"] == 1
    assert buckets["paper_kept_bytes", "0"] == 1
    assert buckets["venue_source", "s2_venue"] == 4
    assert buckets["ref_arxiv_id_scheme", "legacy"] == 4
    assert buckets["reference_rows_per_paper", "0"] == 3
    for metric in m.values():
        assert {"value", "numerator", "denominator", "unit", "base"} <= metric.keys()


def test_missing_member_is_unknown_and_group_uses_full_assignment(campaign):
    root, paths, _ = campaign
    paths["24120010"][0].rename(paths["24120010"][0].with_suffix(".absent"))
    summary, rows = stats.build_statistics(root)
    assert summary["status"] == "INCOMPLETE" and summary["is_placeholder"]
    assert summary["missing_members"] == ["24120010"]
    assert summary["members"]["24120010"]["metrics"] is None
    m = summary["group"]["metrics"]
    assert m["crawl_success_assigned"]["numerator"] == 4
    assert m["crawl_success_assigned"]["denominator"] == 7
    assert m["crawl_success_observed_assignment"]["denominator"] == 5
    assert m["crawl_success_existing"]["denominator"] == 5
    assert not any(r["mssv"] == "24120010" for r in rows)


@pytest.mark.parametrize("defect", ["runtime", "report_runtime", "fingerprint", "selection",
                                    "checksum", "shard_rows", "manifest_rows", "traversal",
                                    "scope", "missing_integrity", "duplicate_integrity",
                                    "issues", "foreign_id", "incomplete", "invalid_json"])
def test_invalid_evidence_excluded_from_group(campaign, defect):
    root, paths, _ = campaign
    mssv = "24120010"
    mp, rp = paths[mssv]
    manifest, report = stats._json(mp), stats._json(rp)
    if defect == "runtime":
        manifest["code_commit"] = "0" * 40
    elif defect == "report_runtime":
        report["code_commit"] = "0" * 40
    elif defect == "fingerprint":
        report["evidence_fingerprint"]["sha256"] = "f" * 64
    elif defect == "selection":
        report["selection_fingerprint"] = "f" * 64
    elif defect == "checksum":
        shard = mp.parent / manifest["shards"]["papers"][0]["path"]
        shard.write_bytes(shard.read_bytes() + b"corruption")
    elif defect == "shard_rows":
        manifest["shards"]["papers"][0]["rows"] += 1
    elif defect == "manifest_rows":
        manifest["rows"]["papers"] += 1
    elif defect == "traversal":
        manifest["shards"]["papers"][0]["path"] = "../../outside.parquet"
    elif defect == "scope":
        report["papers"].pop(next(iter(report["papers"])))
    elif defect == "missing_integrity":
        report["cohorts"] = {}
    elif defect == "duplicate_integrity":
        report["cohorts"]["duplicate"] = report["cohorts"]["0"]
    elif defect == "issues":
        report["issues"] = ["còn lỗi"]
    elif defect == "foreign_id":
        next(iter(report["cohorts"]["0"]["integrity"]["papers"].values()))["mssv"] = "other"
    elif defect == "incomplete":
        report["status"] = "running"
    dump(mp, manifest)
    dump(rp, report)
    if defect == "invalid_json":
        mp.write_text("{broken", encoding="utf-8")
    summary, _ = stats.build_statistics(root)
    assert summary["invalid_members"] == [mssv]
    assert summary["members"][mssv]["issues"]
    assert summary["members"][mssv]["metrics"] is None
    assert summary["group"]["counts"]["assigned"] == 5


def test_newest_export_and_matching_report_not_latest_unrelated(campaign):
    root, paths, _ = campaign
    mp, rp = paths["24120010"]
    unrelated = stats._json(rp)
    unrelated.update(updated_at="2027-01-01T00:00:00Z", evidence_fingerprint={"sha256": "f" * 64})
    dump(rp.parent.parent / "unrelated" / "validation_report.json", unrelated)
    summary, _ = stats.build_statistics(root)
    assert summary["status"] == "COMPLETE"
    # Một official mới sai runtime phải lộ lỗi, không quay về official cũ hợp lệ.
    new_manifest = stats._json(mp)
    new_manifest.update(created_at="2027-01-01T00:00:00Z", code_commit="f" * 40)
    dump(root / "24120010/official/new/official/manifest.json", new_manifest)
    summary, _ = stats.build_statistics(root)
    assert summary["invalid_members"] == ["24120010"]


def test_raw_s2_missing_is_null_not_arxiv_edges_or_declared_count(campaign):
    root, paths, _ = campaign
    _, rp = paths["24120010"]
    report = stats._json(rp)
    row = report["papers"]["2508.07872"]
    row.pop("reference_item_count")
    row["referenceCount"] = 99
    dump(rp, report)
    summary, _ = stats.build_statistics(root)
    m = summary["group"]["metrics"]
    assert m["average_s2_items"]["value"] is None
    assert m["average_s2_items"]["numerator"] is None
    assert m["s2_item_count_coverage"]["numerator"] == 5
    assert m["average_reference_rows"]["numerator"] == 8


def test_missing_kept_bytes_not_imputed_as_zero(campaign):
    root, paths, _ = campaign
    _, rp = paths["24120010"]
    report = stats._json(rp)
    versions = report["cohorts"]["0"]["integrity"]["papers"]["2508.07873"]["versions"]
    versions["v1"].pop("kept_bytes")
    dump(rp, report)
    summary, rows = stats.build_statistics(root)
    assert summary["group"]["metrics"]["average_kept_bytes"]["value"] is None
    assert summary["group"]["metrics"]["kept_bytes_coverage"]["numerator"] == 6
    assert any(r["metric"] == "paper_kept_bytes" and r["value"] == "unknown" for r in rows)


def test_zero_denominator_empty_root(campaign):
    _, _, _ = campaign
    empty = campaign[0].parent / "empty"
    empty.mkdir()
    summary, rows = stats.build_statistics(empty)
    assert len(summary["missing_members"]) == 4
    assert summary["group"]["metrics"]["average_reference_rows"]["value"] is None
    assert summary["group"]["metrics"]["crawl_success_existing"]["value"] is None
    assert not rows


def test_flat_tables_without_shards_and_unknown_venue_source(campaign):
    root, paths, _ = campaign
    mp, _ = paths["24120010"]
    manifest = stats._json(mp)
    tables, _ = stats._read_tables(mp.parent, manifest)
    for table in stats.TABLES:
        write_table(tables[table], table, mp.parent / f"{table}.parquet")
    manifest.pop("shards")
    dump(mp, manifest)
    (mp.parent / "coverage.csv").rename(mp.parent / "coverage.absent")
    summary, rows = stats.build_statistics(root)
    assert summary["status"] == "COMPLETE"
    assert summary["members"]["24120010"]["checksum_status"] == "UNAVAILABLE"
    assert any(r["metric"] == "venue_source" and r["value"] == "unknown" and r["count"] == 2 for r in rows)


def test_cli_outputs_and_source_files_unchanged(campaign, tmp_path):
    root, _, _ = campaign
    out = tmp_path / "stats"
    before = {str(p): stats._sha(p) for p in root.rglob("*") if p.is_file()}
    assert stats.main(["--root", str(root), "--out-dir", str(out)]) == 0
    summary = stats._json(out / "m1_summary.json")
    with (out / "m1_member_table.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 5 and rows[-1]["mssv"] == "GROUP"
    assert rows[-1]["average_reference_rows_numerator"] == "8"
    assert rows[-1]["average_reference_rows_denominator"] == "7"
    with (out / "m1_distributions.csv").open(encoding="utf-8") as handle:
        assert set(next(csv.DictReader(handle))) == {
            "mssv", "metric", "bucket", "value", "count", "numerator", "denominator", "unit", "base"}
    assert summary["group"]["valid_members"] == 4
    assert before == {str(p): stats._sha(p) for p in root.rglob("*") if p.is_file()}
    with pytest.raises(SystemExit):
        stats.main(["--root", str(root), "--out-dir", str(root / "24120010")])


def test_cli_incomplete_exit_code(campaign, tmp_path):
    root = tmp_path / "empty"
    root.mkdir()
    assert stats.main(["--root", str(root), "--out-dir", str(tmp_path / "out")]) == 1


def test_withdrawn_404_without_archive_is_not_a_missing_size(campaign):
    root, paths, _ = campaign
    _, rp = paths["24120010"]
    report = stats._json(rp)
    aid = "2508.07872"
    report["cohorts"]["0"]["integrity"]["papers"][aid]["versions"]["v3"] = {
        "status": "withdrawn_version", "http_status": 404, "archive_bytes": None,
        "kept_bytes": 0, "content_type": None}
    report["papers"][aid]["version_count"] += 1
    dump(rp, report)
    summary, rows = stats.build_statistics(root)
    assert summary["group"]["metrics"]["average_archive_bytes"]["numerator"] == 850
    assert summary["group"]["metrics"]["average_kept_bytes"]["numerator"] == 80
    assert any(r["metric"] == "version_status" and r["value"] == "withdrawn_version" for r in rows)


def test_unknown_archive_size_stays_unknown(campaign):
    root, paths, _ = campaign
    _, rp = paths["24120010"]
    report = stats._json(rp)
    version = report["cohorts"]["0"]["integrity"]["papers"]["2508.07872"]["versions"]["v2"]
    version["archive_bytes"] = None
    dump(rp, report)
    summary, _ = stats.build_statistics(root)
    m = summary["group"]["metrics"]
    assert m["average_archive_bytes"]["numerator"] is None
    assert m["average_archive_bytes_available"]["denominator"] == 6
    assert m["average_archive_bytes_available"]["numerator"] == 550


@pytest.mark.parametrize("form", ["list", "map", "alias"])
def test_actual_s2_count_forms(campaign, form):
    root, paths, _ = campaign
    _, rp = paths["24120010"]
    report = stats._json(rp)
    row = report["papers"]["2508.07872"]
    row.pop("reference_item_count")
    if form == "list":
        row["references"] = {"items": [{}, {}, {}, {}]}
    elif form == "map":
        report["reference_item_counts"] = {"2508.07872": 4}
    else:
        row["references_item_count"] = 4
    dump(rp, report)
    summary, _ = stats.build_statistics(root)
    assert summary["group"]["metrics"]["average_s2_items"]["numerator"] == 16


def test_existing_denominator_excludes_confirmed_nonexistent(campaign):
    root, paths, _ = campaign
    mp, rp = paths["24120010"]
    manifest, report = stats._json(mp), stats._json(rp)
    tables, _ = stats._read_tables(mp.parent, manifest)
    # Bài thứ hai không có cạnh; thay bằng ID được xác nhận không tồn tại.
    aid = "2508.07873"
    tables["papers"] = [p for p in tables["papers"] if p["arxiv_id"] != aid]
    for table in stats.TABLES:
        entry = write_table(tables[table], table, mp.parent / "new" / f"{table}.parquet")
        manifest["shards"][table] = [{"path": f"new/{table}.parquet", **entry}]
        manifest["rows"][table] = len(tables[table])
    report["cohorts"]["0"]["integrity"]["papers"][aid].update(discovery_status="not_found", versions={})
    report["papers"][aid].update(source_status="not_found", metadata_status="missing",
                                 references_status="missing", version_count=0)
    dump(mp, manifest)
    dump(rp, report)
    summary, _ = stats.build_statistics(root)
    m = summary["members"]["24120010"]["metrics"]
    assert m["crawl_success_assigned"]["value"] == 50
    assert m["crawl_success_existing"]["value"] == 100
    assert m["references_complete_rate"]["value"] == 100


@pytest.fixture
def working_campaign(campaign):
    root, paths, _ = campaign
    mp, rp = paths['24120010']
    manifest, report = stats._json(mp), stats._json(rp)
    tables, _ = stats._read_tables(mp.parent, manifest)
    runtime = 'f4e91276c0fd41942c2788cc76e93b2d90b48802'
    working_root = root / '24120010_old'
    working = working_root / '07_tables' / manifest['selection_fingerprint'] / 'working'
    working.mkdir(parents=True)
    files = {}
    for name in stats.TABLES:
        p = working / f'{name}.parquet'
        write_table(tables[name], name, p)
        files[p.name] = {'bytes': p.stat().st_size, 'sha256': stats._sha(p)}
    normalization = {k: manifest[k] for k in (
        'mssv', 'tables_contract', 'selection_fingerprint', 'evidence_fingerprint')}
    normalization.update(is_working_data=True, code_commit=runtime, files=files,
                         papers_count=len(tables['papers']), references_count=len(tables['references']))
    dump(working / 'normalization_report.json', normalization)
    report.update(code_commit=runtime, issues=[{'issue': 's2_checkpoint_invalid', 'cohort': 1}])
    dump(working_root / '06_validation' / 'test' / rp.name, report)
    return root, working_root, working, runtime


def test_explicit_working_provenance_totals_and_missing_sizes(working_campaign):
    root, wr, _, runtime = working_campaign
    before = {str(p): stats._sha(p) for p in wr.rglob('*') if p.is_file()}
    summary, rows = stats.build_statistics(root, {'24120010': (wr, runtime)})
    assert summary['status'] == 'INCOMPLETE'
    assert summary['is_placeholder'] is False
    assert summary['provisional_members'] == ['24120010']
    member = summary['members']['24120010']
    assert member['status'] == 'PROVISIONAL' and member['issues']
    assert member['provenance']['runtime'] == runtime
    assert member['provenance']['is_official'] is False
    assert member['checksum_status'] == 'VERIFIED'
    assert summary['group']['valid_members'] == 3
    assert summary['group']['counts']['papers'] == 5
    assert summary['group']['metrics']['crawl_success_assigned']['denominator'] == 5
    assert summary['group_provisional']['counts']['papers'] == 7
    assert summary['group_provisional']['counts']['archive_bytes'] is None
    metric = summary['group_provisional']['metrics']['crawl_success_assigned']
    assert metric['numerator'] == 6 and metric['denominator'] == 7
    for block in [member, summary['group_provisional']]:
        for key in ['average_archive_bytes', 'average_kept_bytes', 'average_archive_bytes_available',
                    'average_kept_bytes_available', 'archive_bytes_coverage', 'kept_bytes_coverage']:
            assert block['metrics'][key]['value'] is None
            assert block['metrics'][key]['numerator'] is None
            assert block['metrics'][key]['reason']
    assert not any(r['mssv'] == '24120010' and r['metric'].startswith('paper_') for r in rows)
    assert any(r['mssv'] == 'GROUP_PROVISIONAL' for r in rows)
    assert not any(r['mssv'] == 'GROUP_PROVISIONAL' and 'bytes' in r['metric'] for r in rows)
    assert before == {str(p): stats._sha(p) for p in wr.rglob('*') if p.is_file()}


@pytest.mark.parametrize('defect', ['checksum', 'fingerprint', 'runtime', 'scope', 'identity', 'rows'])
def test_working_invalid_evidence_rejected(working_campaign, defect):
    root, wr, working, runtime = working_campaign
    p = working / 'normalization_report.json'
    d = stats._json(p)
    if defect == 'checksum':
        d['files']['papers.parquet']['sha256'] = '0' * 64
    elif defect == 'fingerprint':
        d['evidence_fingerprint'] = 'e' * 64
    elif defect == 'runtime':
        d['code_commit'] = '0' * 40
    elif defect == 'scope':
        rp = next((wr / '06_validation').glob('*/validation_report.json'))
        report = stats._json(rp)
        report['papers'].pop(next(iter(report['papers'])))
        dump(rp, report)
    elif defect == 'identity':
        d['mssv'] = 'other'
    else:
        d['papers_count'] += 1
    dump(p, d)
    summary, _ = stats.build_statistics(root, {'24120010': (wr, runtime)})
    assert summary['invalid_members'] == ['24120010']
    assert summary['group_provisional']['counts'] is None
    assert summary['group_provisional']['metrics']['average_reference_rows']['value'] is None


def test_working_cli_and_output_guard(working_campaign, tmp_path):
    root, wr, _, runtime = working_campaign
    args = ['--root', str(root), '--working-member', '24120010', str(wr), runtime]
    assert stats.main(args + ['--out-dir', str(tmp_path / 'out')]) == 1
    with pytest.raises(SystemExit):
        stats.main(args + ['--out-dir', str(wr / 'out')])


def test_official_must_match_member_runtime_not_any_accepted(campaign):
    """Runtime chấp nhận cho phiên khác chưa đủ: official phải đúng runtime của chính MSSV."""
    root, paths, _ = campaign
    mssv = "24120010"
    other = next(sha for sha in RUNTIMES.accepted_session_runtimes
                 if sha != RUNTIMES.member_runtime(mssv))
    mp, rp = paths[mssv]
    manifest, report = stats._json(mp), stats._json(rp)
    manifest["code_commit"] = report["code_commit"] = other
    dump(mp, manifest)
    dump(rp, report)
    summary, _ = stats.build_statistics(root)
    assert mssv in summary["invalid_members"]
    assert summary["status"] == "INCOMPLETE"
    assert summary["provenance"]["runtimes"]["member_runtimes"][mssv] == RUNTIMES.member_runtime(mssv)


def _s2_checkpoint(root, mssv, cohort, papers, override=None):
    value = {"stage": "s2", "mssv": mssv, "cohort": cohort, "status": "complete",
             "reference_quality": {"papers": papers}}
    value.update(override or {})
    dump(root / mssv / "evidence" / mssv / "05_checkpoints" / "run" / "s2"
         / f"cohort_{cohort:04d}" / "checkpoint.json", value)


def test_s2_item_count_read_from_s2_checkpoint(campaign):
    """m1-validation-v2 không chép số item; checkpoint S2 là nguồn, report chỉ là dự phòng."""
    root, paths, _ = campaign
    _, rp = paths["24120010"]
    report = stats._json(rp)
    report["papers"]["2508.07872"].pop("reference_item_count")
    dump(rp, report)
    _s2_checkpoint(root, "24120010", 1, {
        "2508.07872": {"collection_complete": True, "retrieved_count": 7},
        "2508.07873": {"collection_complete": False, "retrieved_count": 3}})
    summary, _ = stats.build_statistics(root)
    member = summary["members"]["24120010"]
    assert member["metrics"]["average_s2_items"]["numerator"] == 7
    assert member["provenance"]["s2_checkpoints"] == 1
    assert len(member["provenance"]["s2_checkpoints_sha256"]) == 64
    assert summary["group"]["metrics"]["average_s2_items"]["numerator"] == 19


@pytest.mark.parametrize("defect", ["foreign_id", "other_member", "incomplete", "duplicate_cohort"])
def test_invalid_s2_checkpoint_rejects_member(campaign, defect):
    root, _, _ = campaign
    papers = {"2508.07872": {"collection_complete": True, "retrieved_count": 7}}
    if defect == "foreign_id":
        papers = {"2501.02642": {"collection_complete": True, "retrieved_count": 7}}
    override = {"other_member": {"mssv": "24120260"}, "incomplete": {"status": "running"}}.get(defect, {})
    _s2_checkpoint(root, "24120010", 1, papers, override)
    if defect == "duplicate_cohort":
        dump(root / "24120010" / "evidence" / "24120010" / "05_checkpoints" / "other" / "s2"
             / "cohort_0001" / "checkpoint.json",
             {"stage": "s2", "mssv": "24120010", "cohort": 1, "status": "complete",
              "reference_quality": {"papers": {}}})
    summary, _ = stats.build_statistics(root)
    assert summary["members"]["24120010"]["status"] == "INVALID"
    assert "24120010" in summary["invalid_members"]


def test_excluded_ids_removed_from_counts_and_denominator(working_campaign):
    root, wr, _, runtime = working_campaign
    base, _ = stats.build_statistics(root, {'24120010': (wr, runtime)})
    member = base['members']['24120010']
    papers = member['counts']['papers']
    assigned = member['assigned_positions']
    rp = next((wr / '06_validation').rglob('*.json'))
    victim = sorted(stats._json(rp)['papers'])[0]
    summary, rows = stats.build_statistics(
        root, {'24120010': (wr, runtime)}, excluded={'24120010': {victim: 'lý do thử'}})
    member = summary['members']['24120010']
    assert member['excluded_ids'] == {victim: 'lý do thử'}
    assert member['assigned_positions'] == assigned
    assert member['evaluated_positions'] == assigned - 1
    assert member['metrics']['crawl_success_assigned']['denominator'] == assigned - 1
    assert member['counts']['papers'] in {papers, papers - 1}


def test_excluded_id_outside_assignment_rejected(working_campaign):
    root, wr, _, runtime = working_campaign
    with pytest.raises(ValueError):
        stats.build_statistics(root, {'24120010': (wr, runtime)},
                               excluded={'24120010': {'9999.99999': 'x'}})
