"""Coverage-only contracts: no Drive, network, Parquet or full benchmark."""
import copy
from collections import Counter
import io
import json
from pathlib import Path
import tarfile
from unittest.mock import Mock
import nbformat
import pytest
from scripts import m2_b2_coverage as cov, m2_b2_audit as audit, m2_b2_release as b2
from src.m2 import runner
from tests.test_m2_b2_workflow import fixture_archive


@pytest.fixture(autouse=True)
def no_parquet_export(monkeypatch):
    """This entire coverage qualification module must never export datasets."""
    import pyarrow.parquet as pq
    import pyarrow.dataset as ds
    for obj, name in [(runner, "run"), (runner, "export_parquet"), (pq, "write_table"),
                      (pq, "ParquetWriter"), (pq, "write_to_dataset"), (ds, "write_dataset")]:
        monkeypatch.setattr(obj, name, Mock(side_effect=AssertionError("Coverage qualification forbids Parquet export")))


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "VersionExecutor", lambda seconds: lambda version, fn, args: fn(*args))
    for number in (1, 2):
        aid, path = fixture_archive(tmp_path, number, conflict=(number == 2))
        owner, ids = cov.archive.expected_ids(number)
        h = audit.sha(path)
        manifest = dict(archive_sha256=h, cohort_number=number, archive_filename=path.name,
            expected_ids=ids, expected_count=100, included_ids=[aid], included_count=1, omitted_count=99)
        path.with_name(path.name.removesuffix(".tar.gz") + ".manifest.json").write_bytes(runner.encoded(manifest))
        path.with_name(path.name + ".sha256").write_text(h + "  " + path.name + "\n", encoding="utf8")
    manifest = tmp_path / "coverage.json"
    manifest.write_bytes(runner.encoded(cov.candidate_profile()))
    return dict(manifest=str(manifest), runtime_commit=b2.git_head(b2.REPO), start_cohort=1, end_cohort=2,
        student_id="24120232", input_roots=[str(tmp_path / "archives")], output_root=str(tmp_path / "output"),
        scratch_root=str(tmp_path / "scratch"), timeout_seconds=30, local_qualification=True)


def forbid_parquet(monkeypatch):
    import pyarrow.parquet as pq
    for obj, name in [(runner, "run"), (runner, "export_parquet"), (pq, "write_table"), (pq, "read_table")]:
        monkeypatch.setattr(obj, name, Mock(side_effect=AssertionError("No Parquet/native export allowed")))


def test_metrics_only_quarantine_denominators_and_resume(config, monkeypatch):
    forbid_parquet(monkeypatch)
    old = {p.name: audit.sha(p) for p in Path(config["input_roots"][0]).iterdir()}
    plan = cov.operate(config, "plan")
    assert not Path(config["output_root"]).exists() and not Path(config["scratch_root"]).exists()
    result = cov.operate(config, "run"); s = result["summary"]
    assert s["versions"] == 8 and s["papers"] == 2
    assert s["statuses"] == dict(success=4, empty_no_tex=2, source_unavailable=2)
    assert s["eligible_source_versions"] == 4
    assert s["raw_success_fraction_all"] == .5 and s["raw_success_fraction_eligible"] == 1
    assert s["gate_accepted_fraction_all"] == .25 and s["gate_accepted_fraction_eligible"] == .5
    assert s["quarantined_versions"] == 2 and s["gate_accepted_versions"] == 2
    assert {f["family"] for f in s["top_error_families"]} == {"QUARANTINED", "source_unavailable"}
    assert s["per_cohort"]["1"]["quarantined_versions"] == 0
    assert s["per_cohort"]["2"]["quarantined_versions"] == 2
    assert s["paper_raw_success_fraction"] == 0
    assert s["processing_status"] == "COMPLETE" and result["campaign"] == plan["campaign"]
    root = Path(result["campaign"])
    report = Path(result["report"])
    assert {p.name for p in report.iterdir()} == {"benchmark_summary.json", "paper_results.csv", "m2_errors.csv", "version_results.csv"}
    assert not list(root.rglob("*.parquet"))
    assert all("elements" not in audit.read(p)["payload"] for p in root.glob("receipts/*/*.json"))
    old_files = {str(p): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    monkeypatch.setattr(cov, "parse_publication", Mock(side_effect=AssertionError("Do not reparse")))
    resumed = cov.operate(config, "resume")
    assert resumed == result
    assert cov.operate(config, "report") == result
    assert old_files == {str(p): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert old == {p.name: audit.sha(p) for p in Path(config["input_roots"][0]).iterdir()}
    assert all(audit.sha(report / name) == h for name, h in s["report_checksums"].items())


def test_partial_resume_preserves_verified_receipts(config, monkeypatch):
    original = cov.parse_publication
    def stop(rows, number, timeout):
        if number == 2: raise KeyboardInterrupt("stop")
        return original(rows, number, timeout)
    monkeypatch.setattr(cov, "parse_publication", stop)
    with pytest.raises(KeyboardInterrupt): cov.operate(config, "run")
    marker = next(Path(config["output_root"]).rglob("completed/0001.json"))
    before = marker.read_bytes()
    partials = [audit.read(p) for p in Path(config["output_root"]).rglob("benchmark_summary.json")]
    assert len(partials) == 1 and partials[0]["processing_status"] == "PARTIAL"
    assert partials[0]["versions"] == 4 and "KeyboardInterrupt" in partials[0]["stop_reason"]
    def only_second(rows, number, timeout):
        assert number == 2
        return original(rows, number, timeout)
    monkeypatch.setattr(cov, "parse_publication", only_second)
    assert cov.operate(config, "resume")["summary"]["versions"] == 8
    assert marker.read_bytes() == before


@pytest.mark.parametrize("what", ["archive", "source", "receipt", "profile", "marker", "commit"])
def test_corruption_or_foreign_identity_cannot_resume(config, what):
    result = cov.operate(config, "run"); root = Path(result["campaign"])
    if what == "commit":
        config["runtime_commit"] = "0" * 40
    else:
        if what == "archive": target = next(Path(config["input_roots"][0]).glob("*.tar.gz"))
        elif what == "source": target = next(Path(config["scratch_root"]).rglob("refs.bib"))
        elif what == "receipt": target = next(root.glob("receipts/*/*.json"))
        elif what == "marker": target = next(root.glob("completed/*.json"))
        else: target = Path(config["manifest"])
        target.write_bytes(target.read_bytes() + b"tamper")
    with pytest.raises((ValueError, runner.ParseError)): cov.operate(config, "resume")


def test_smoke_is_publication_complete_and_separate(config):
    result = cov.operate(config, "smoke")
    assert result["summary"]["scope"] == "smoke"
    assert result["campaign"] != cov.operate(config, "plan")["campaign"]
    assert result["summary"]["versions"] == 8  # all four versions of each first publication


@pytest.mark.parametrize("value", [(0, 1), (1, 201), (5, 4), (True, 2)])
def test_invalid_range_rejected(config, value):
    config.update(start_cohort=value[0], end_cohort=value[1])
    with pytest.raises(ValueError, match="range"): cov.operate(config, "plan")


def test_all_200_boundaries_are_accepted_without_running_parser(config, monkeypatch):
    # The loop is only discovery. Fixture triplets cover all 200 owner/range boundaries.
    root = Path(config["input_roots"][0])
    for number in range(3, 201):
        name = f"cohort_{number:04d}_corpus"
        (root / (name + ".tar.gz")).write_bytes(b"fixture")
        (root / (name + ".manifest.json")).write_bytes(b"{}")
        (root / (name + ".tar.gz.sha256")).write_bytes(b"fixture")
    monkeypatch.setattr(cov.archive, "archive_item", lambda root, item: None)
    config["end_cohort"] = 200
    assert cov.operate(config, "plan")["cohorts"] == list(range(1, 201))


def test_duplicate_and_missing_triplet_fail_before_output(config, tmp_path):
    second = tmp_path / "other"; second.mkdir()
    import shutil
    p = next(Path(config["input_roots"][0]).glob("*.tar.gz"))
    shutil.copyfile(p, second / p.name)
    config["input_roots"].append(str(second))
    with pytest.raises(ValueError, match="duplicate"): cov.operate(config, "plan")
    config["input_roots"].pop()
    p.with_name(p.name + ".sha256").unlink()
    with pytest.raises(ValueError, match="Incomplete"): cov.operate(config, "plan")
    assert not Path(config["output_root"]).exists()


def test_real_parse_error_is_counted_without_fabrication(config, monkeypatch):
    root = Path(config["input_roots"][0]).parent
    paper = root / "fixture-1" / "2508-07872"
    for version in (1, 2):
        source = paper / f"v{version}" / "main.tex"
        source.write_text(r"\documentclass{article}\begin{document}Text \unknowncoverage{bad}.\end{document}", encoding="utf8")
    for name in ("manifest.json", "metadata.json"):
        path = paper / name; value = audit.read(path)
        for version in (1, 2):
            value["versions"][f"v{version}"]["file_checksums"]["main.tex"] = audit.sha(paper / f"v{version}" / "main.tex")
        path.write_bytes(runner.encoded(value))
    archive = Path(config["input_roots"][0]) / "cohort_0001_corpus.tar.gz"
    with tarfile.open(archive, "w:gz") as stream: stream.add(paper, arcname=paper.name)
    path = archive.with_name("cohort_0001_corpus.manifest.json")
    value = audit.read(path); value["archive_sha256"] = audit.sha(archive); path.write_bytes(runner.encoded(value))
    archive.with_name(archive.name + ".sha256").write_text(audit.sha(archive) + "  " + archive.name + "\n", encoding="utf8")
    result = cov.operate(config, "run")["summary"]
    assert result["statuses"]["parse_error"] == 2
    assert result["raw_success_fraction_eligible"] == .5


def test_own_version_and_schema_guards_are_not_removed(config, monkeypatch):
    corpus_config = cov.context(config)
    root, item = corpus_config["items"][1]
    staging = dict(archives=root, items={1: item}, root=corpus_config["root"], scratch=corpus_config["scratch"])
    corpus_config["root"].mkdir(parents=True)
    corpus, _ = cov.archive.materialize(staging, dict(number=1))
    rows = runner.selection(corpus)
    ready = [(v, d / f"v{v}") for _, _, v, d, src in rows if src["status"] == "success"]
    payload = runner.parse_versions(rows[0][0], ready, version_executor=lambda v, fn, args: fn(*args))
    parsed = {r["version"]: r for r in payload["versions"]}
    payload["versions"] = [dict(parsed[v], arxiv_id=a, mssv=o) if v in parsed
        else dict(arxiv_id=a, mssv=o, version=v, status="empty_no_tex" if v == 3 else "source_unavailable") for a, o, v, _, _ in rows]
    cov.audit_publication(payload, rows)
    bad = copy.deepcopy(payload); bad["versions"][0]["bibliography_evidence"] = []
    with pytest.raises(ValueError, match="own version"): cov.audit_publication(bad, rows)
    bad = copy.deepcopy(payload); bad["hierarchy"][0]["version"] = 999
    with pytest.raises(ValueError): cov.audit_publication(bad, rows)
    bad = copy.deepcopy(payload); bad["bibtex"][0]["arxiv_id"] = "2508.99999"
    with pytest.raises(ValueError, match="Cross-publication"): cov.audit_publication(bad, rows)


def test_zero_denominators_are_null():
    s = cov.statistics([], [])
    assert s["raw_success_fraction_all"] is None and s["paper_raw_success_fraction"] is None


def test_notebook_is_valid_pinned_and_defaults_to_101():
    path = b2.REPO / "notebooks/m2/m2_b2_coverage_benchmark.ipynb"
    nb = nbformat.read(path, as_version=4); nbformat.validate(nb)
    cells = [c for c in nb.cells if c.cell_type == "code"]
    for c in cells:
        compile(c.source, str(path), "exec")
        assert c.outputs == [] and c.execution_count is None
    ns = {}; exec(next(c.source for c in cells if "START_COHORT =" in c.source), ns)
    assert ns["START_COHORT"] == ns["END_COHORT"] == 101
    pin = ns["COVERAGE_COMMIT"]
    if pin:
        import re
        assert re.fullmatch(r"[0-9a-f]{40}", pin)
    else:
        assert "DRAFT" in nb.cells[0].source
    ns["COVERAGE_COMMIT"] = ""
    with pytest.raises(ValueError, match="SHA"): ns["validate_configuration"]()
    ns.update(COVERAGE_COMMIT="a" * 40, STUDENT_ID="24120232")
    assert ns["validate_configuration"]()
    text = "\n".join(c.source for c in nb.cells)
    assert "COLAB_GPU" in text and "COLAB_TPU_ADDR" in text
    assert "m2_b2_coverage" in text and '"run"' in text and '"resume"' in text and '"report"' in text
    assert "EXPECTED_PROFILE_SHA256" in text
    assert "export_parquet(" not in text and "runner.run(" not in text


def test_in_memory_audit_matches_strict_native_audit(config, tmp_path, monkeypatch):
    """Run the unchanged native auditor against an in-memory storage adapter.

    It checks the same checkpoint/table equality without generating Parquet.
    The parser produces the actual fixture payload; no fabricated references.
    """
    import pyarrow as pa
    import pyarrow.parquet as pq
    ctx = cov.context(config); root, item = ctx["items"][1]
    ctx["root"].mkdir(parents=True)
    corpus, _ = cov.archive.materialize(dict(archives=root, items={1: item}, root=ctx["root"], scratch=ctx["scratch"]), dict(number=1))
    rows = runner.selection(corpus)
    ready = [(v, d / f"v{v}") for _, _, v, d, src in rows if src["status"] == "success"]
    payload = runner.parse_versions(rows[0][0], ready, version_executor=lambda v, fn, args: fn(*args))
    parsed = {r["version"]: r for r in payload.pop("versions")}
    records = []
    for aid, owner, version, directory, source in rows:
        rec = dict(arxiv_id=aid, mssv=owner, version=version, status=audit.inspect_input(directory, version, source, runner))
        rec.update(parsed.get(version, {})); records.append(rec)
    payload["versions"] = records
    payload, proof = cov.audit_publication(payload, rows)
    native = tmp_path / "virtual-native"
    definition = dict(input_fingerprint=runner.source_fingerprint(corpus)[0], parser_fingerprint=b2.fingerprint(b2.REPO))
    paths = {native / "data" / name / "part-00000.parquet": name for name in runner.TABLE_COLUMNS}
    checksums = {p.relative_to(native).as_posix(): runner.digest(runner.encoded(payload[name])) for p, name in paths.items()}
    checkpoint = native / "papers" / rows[0][3].name / "result.json"
    virtual = {native / "definition.json": definition, native / "output_checksums.json": checksums,
               checkpoint: dict(payload=payload, sha256=runner.digest(runner.encoded(payload)))}
    attempt = dict(run_root=str(native), publication_root=str(native), retryable=False,
        provenance=dict(git_commit=config["runtime_commit"], **definition), versions_detail=records,
        statuses=dict(Counter(r["status"] for r in records)), papers=1, all_versions_processed=False,
        tables={name: len(payload[name]) for name in runner.TABLE_COLUMNS})
    with monkeypatch.context() as memory:
        memory.setattr(audit, "read", lambda p: copy.deepcopy(virtual[Path(p)]))
        memory.setattr(audit, "sha", lambda p: checksums[Path(p).relative_to(native).as_posix()])
        memory.setattr(pq, "read_schema", lambda p: audit.arrow_schemas()[paths[Path(p)]])
        memory.setattr(pq, "read_table", lambda p: pa.Table.from_pylist(payload[paths[Path(p)]], schema=audit.arrow_schemas()[paths[Path(p)]]))
        strict = audit.audit_attempt(json.loads(runner.encoded(attempt)), rows, runner, expected_parser_commit=config["runtime_commit"])
        assert strict["verified"] and proof["verified"] and strict["tables"] == proof["tables"]
        bad = copy.deepcopy(payload); bad["versions"][0]["citation_aliases"] = {}
        with pytest.raises(ValueError, match="own version"): cov.audit_publication(bad, rows)
        virtual[checkpoint] = dict(payload=bad, sha256=runner.digest(runner.encoded(bad)))
        attempt["versions_detail"] = bad["versions"]
        with pytest.raises(ValueError, match="own version"):
            audit.audit_attempt(json.loads(runner.encoded(attempt)), rows, runner, expected_parser_commit=config["runtime_commit"])
    assert not native.exists()


def test_timeout_does_not_create_completed_receipt(config, monkeypatch):
    monkeypatch.setattr(runner, "VersionExecutor", lambda seconds: Mock(side_effect=TimeoutError("bounded test")))
    with pytest.raises(ValueError, match="Retryable parser timeout"):
        cov.operate(config, "run")
    assert not list(Path(config["output_root"]).rglob("completed/*.json"))
    assert not list(Path(config["output_root"]).rglob("receipts/*/*.json"))
    report = next(Path(config["output_root"]).rglob("benchmark_summary.json"))
    assert audit.read(report)["processing_status"] == "PARTIAL"


def test_completed_marker_changed_values_are_rejected(config):
    result = cov.operate(config, "run")
    marker = next(Path(result["campaign"]).glob("completed/*.json"))
    value = audit.read(marker); value["payload"]["archive_sha256"] = "0" * 64
    value["sha256"] = runner.digest(runner.encoded(value["payload"]))
    marker.write_bytes(runner.encoded(value))
    with pytest.raises(ValueError, match="provenance"):
        cov.operate(config, "report")


def test_report_never_materializes_source_or_calls_parser(config, monkeypatch):
    cov.operate(config, "run")
    monkeypatch.setattr(cov.archive, "materialize", Mock(side_effect=AssertionError("Report only")))
    monkeypatch.setattr(runner, "parse_versions", Mock(side_effect=AssertionError("Report only")))
    assert cov.operate(config, "report")["summary"]["versions"] == 8


def test_metrics_receipt_is_not_native_or_a_checkpoint(config):
    result = cov.operate(config, "run")
    config["output_root"] = result["campaign"]
    # A nested output root never reuses receipts from its parent campaign.
    assert cov.operate(config, "plan")["campaign"] != result["campaign"]
    config["manifest"] = str(b2.REPO / "config/m2_b2_pilot_source.json")
    with pytest.raises(ValueError, match="profile"):
        cov.operate(config, "plan")


def test_production_identity_cannot_claim_uncommitted_helper_at_old_sha(config, monkeypatch):
    config.pop("local_qualification")
    # Isolate the Git-blob guard: this historical commit is an ancestor but
    # does not contain the new helper. Preserve that guard after publication.
    config["runtime_commit"] = "985089c1467c0a15cb7f59e8b92d5ef7fe46d483"
    monkeypatch.setattr(b2, "git_head", lambda repo: config["runtime_commit"])
    with pytest.raises(ValueError, match="not present at pinned commit"):
        cov.operate(config, "plan")
    assert not Path(config["output_root"]).exists()


def test_new_manifest_and_notebook_hash_pin_match_current_source():
    import ast
    path = b2.REPO / cov.PROFILE
    assert audit.read(path) == cov.profile()
    nb = nbformat.read(b2.REPO / "notebooks/m2/m2_b2_coverage_benchmark.ipynb", as_version=4)
    setup = next(c.source for c in nb.cells if c.cell_type == "code" and "EXPECTED_PROFILE_SHA256 =" in c.source)
    pin = next(n.value.value for n in ast.parse(setup).body if isinstance(n, ast.Assign)
               and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "EXPECTED_PROFILE_SHA256")
    assert pin == audit.sha(path)
    plan = next(c.source for c in nb.cells if c.cell_type == "code" and "CONFIG_STATE =" in c.source)
    assert "local_qualification" not in plan


def test_published_coverage_pin_matches_exact_git_blobs():
    import subprocess
    nb = nbformat.read(b2.REPO / "notebooks/m2/m2_b2_coverage_benchmark.ipynb", as_version=4)
    ns = {}; exec(next(c.source for c in nb.cells if c.cell_type == "code" and "START_COHORT =" in c.source), ns)
    pin = ns["COVERAGE_COMMIT"]
    if not pin:
        assert "DRAFT" in nb.cells[0].source
        return
    manifest = audit.read(b2.REPO / cov.PROFILE)
    files = {**manifest["source_files"], **manifest["helper_files"],
        cov.PROFILE: audit.sha(b2.REPO / cov.PROFILE),
        "config/m2_b2_pilot_source.json": manifest["pilot_manifest_sha256"],
        "requirements-m2.txt": manifest["requirements_sha256"],
        cov.archive.RANGES: manifest["ranges_sha256"]}
    import hashlib
    for rel, expected in files.items():
        blob = subprocess.check_output(["git", "-C", str(b2.REPO), "show", pin + ":" + rel])
        assert hashlib.sha256(blob).hexdigest() == expected, rel
