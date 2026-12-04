"""Cổng fail-closed của normalization/official export M1 (validation v2)."""
from __future__ import annotations

import copy

import pytest

from src.m1.phases import audit as audit_phase
from src.m1.tables.projection import validate_tables
from src.m1.storage.corpus import SOURCE_EXTRACTION_POLICY
from test_m1_tables import corpus_metadata, s2_result


def version(status, *, http_status=200, policy=SOURCE_EXTRACTION_POLICY, message="x"):
    record = {"status": status, "http_status": http_status, "error": {"message": message}}
    if policy is not None:
        record["extraction_policy"] = policy
    return record


class TestSourceException:
    def test_only_permanent_failures_under_current_policy_are_exceptions(self):
        manifest = {"versions": {"v1": version("success"),
                                 "v2": version("unsafe_archive", message="Unsafe path: '../x'"),
                                 "v3": version("http_error", http_status=404)}}
        exception = audit_phase._source_exception(manifest)
        assert set(exception) == {"v2", "v3"}
        assert exception["v2"]["error"] == "Unsafe path: '../x'"

    @pytest.mark.parametrize("record", [
        version("size_limit", policy=None),          # chính sách cũ: phải thử lại trước
        version("server_error", http_status=503),    # còn thử lại được
        version("http_error", http_status=500),
        version("pending"),
    ])
    def test_retryable_or_legacy_failures_block(self, record):
        assert audit_phase._source_exception({"versions": {"v1": record}}) is None

    def test_complete_source_has_no_exception(self):
        assert audit_phase._source_exception({"versions": {"v1": version("no_tex_source")}}) is None


class FakeStore:
    def __init__(self, metadata):
        self.metadata = metadata

    def read_metadata(self, member, aid):
        if aid not in self.metadata:
            raise FileNotFoundError(aid)
        return copy.deepcopy(self.metadata[aid])


class FakeRunner:
    def __init__(self, metadata):
        self.store = FakeStore(metadata)


def references(aid, items, status="complete"):
    return {"arxiv_id": aid, "status": status, "items": items}


class TestBuildMemberTables:
    def build(self, monkeypatch, states, metadata, evidence, journal_refs=None):
        def fake_source(runner, member, aid):
            state = states[aid]
            if state == "missing_or_invalid":
                return state, None
            discovery = "not_found" if state == "not_found" else "found"
            return state, {"discovery_status": discovery, "versions": {"v1": {}}}
        monkeypatch.setattr(audit_phase, "_validate_source_paper", fake_source)
        selection = {"pairs": [("24120260", aid) for aid in states], "expected_count": len(states)}
        return audit_phase._build_member_tables(FakeRunner(metadata), selection, evidence,
                                                journal_refs or {})

    def test_source_incomplete_paper_keeps_its_papers_row(self, monkeypatch):
        ids = ["2501.02643", "2501.02644", "2501.02645", "2501.02646"]
        states = dict(zip(ids, ["found_source_complete", "source_incomplete",
                                "not_found", "missing_or_invalid"]))
        metadata = {aid: corpus_metadata(aid) for aid in ids[:2]}
        evidence = {
            ids[0]: (s2_result(ids[0], journal={"name": "PRB"}),
                     references(ids[0], [{"arxiv_id": "2401.00001", "title": "A\nB"}])),
            ids[1]: (s2_result(ids[1], status="not_found"), references(ids[1], [], status="not_found")),
        }
        built = self.build(monkeypatch, states, metadata, evidence, {ids[1]: "J. Phys. A 58 (2025)"})
        assert [row["arxiv_id"] for row in built["papers"]] == ids[:2]
        assert [row["venue"] for row in built["papers"]] == ["PRB", "J. Phys. A 58 (2025)"]
        assert built["references"][0]["ref_title"] == "A B"
        reasons = {row["arxiv_id"]: row["excluded_reason"] for row in built["coverage"]}
        assert reasons == {ids[0]: None, ids[1]: None, ids[2]: "not_found", ids[3]: "missing_or_invalid"}
        assert built["venue_sources"] == {"s2_journal": 1, "arxiv_journal_ref": 1}
        assert built["cleaned_rows"] == {"title": 2, "ref_title": 1}
        assert validate_tables(built["papers"], built["references"], expected_ids=ids)["is_valid"]

    def test_invalid_metadata_is_excluded_with_reason(self, monkeypatch):
        aid = "2501.02643"
        built = self.build(monkeypatch, {aid: "found_source_complete"},
                           {aid: corpus_metadata(aid, submission_date="5 Jan 2025")}, {})
        assert built["papers"] == []
        assert built["coverage"][0]["excluded_reason"].startswith("invalid_metadata")

    def test_incomplete_references_are_not_exported(self, monkeypatch):
        aid = "2501.02643"
        evidence = {aid: (s2_result(aid), references(aid, [{"arxiv_id": "2401.00001"}], status="partial"))}
        built = self.build(monkeypatch, {aid: "found_source_complete"}, {aid: corpus_metadata(aid)}, evidence)
        assert len(built["papers"]) == 1 and built["references"] == []


class TestOfficialBlockers:
    selection = {"pairs": [("24120260", "2501.02643"), ("24120260", "2501.02644"),
                           ("24120260", "2501.02645")]}

    def reports(self):
        validation = {"status": "completed", "rules_version": audit_phase.VALIDATION_RULES_VERSION,
                      "ready_for_m3": ["2501.02643"],
                      "source_exceptions": {"2501.02644": {"v1": {"status": "size_limit"}}},
                      "papers": {"2501.02643": {"source_status": "found_source_complete"},
                                 "2501.02644": {"source_status": "source_incomplete"},
                                 "2501.02645": {"source_status": "not_found"}},
                      "evidence_fingerprint": {"sha256": "a" * 64}}
        normalized = {"s2_incomplete_cohorts": [], "evidence_fingerprint": {"sha256": "a" * 64},
                      "table_validation": {"is_valid": True}, "excluded_ids": ["2501.02645"]}
        return validation, normalized

    def test_consistent_reports_pass(self):
        assert audit_phase._official_blockers(self.selection, *self.reports()) == []

    @pytest.mark.parametrize("mutate, expected", [
        (lambda v, n: v.update(status="interrupted"), "validation_status"),
        (lambda v, n: v.update(rules_version="old"), "validation_rules_outdated"),
        (lambda v, n: v.update(source_exceptions={}), "unresolved_ids"),
        (lambda v, n: n.update(s2_incomplete_cohorts=[180]), "s2_incomplete_cohorts"),
        (lambda v, n: n.update(evidence_fingerprint={"sha256": "b" * 64}), "evidence_fingerprint_mismatch"),
        (lambda v, n: n.update(table_validation={"is_valid": False}), "table_validation"),
        (lambda v, n: n.update(excluded_ids=["2501.02643"]), "excluded_existing_ids"),
    ])
    def test_each_inconsistency_blocks(self, mutate, expected):
        validation, normalized = self.reports()
        mutate(validation, normalized)
        blockers = audit_phase._official_blockers(self.selection, validation, normalized)
        assert any(item.startswith(expected) for item in blockers), blockers


class TestLoadEvidence:
    def test_incomplete_and_missing_s2_cohorts_are_reported_not_skipped(self, tmp_path, monkeypatch):
        from src.m1.phases import common
        selection = common.build_member_selection("24120260", 2)
        first, second = selection["cohorts"]
        aid = selection["pairs"][0][1]

        def fake_validate(phase_root, selection, cohort):
            raise common.M1PhaseError(f"S2 cohort {cohort} chưa có checkpoint hoàn tất.")
        monkeypatch.setattr(audit_phase, "_validate_s2_cohort", fake_validate)
        checkpoint = tmp_path / "s2" / f"cohort_{first:04d}" / "checkpoint.json"
        checkpoint.parent.mkdir(parents=True)
        checkpoint.write_text("{}", encoding="utf-8")
        monkeypatch.setattr(audit_phase, "_load_s2_manifest",
                            lambda path, selection, cohort: {"ids": [aid, "2501.99999"]})

        def fake_read(manifest, root, identifier):
            if identifier == aid:
                return s2_result(aid), references(aid, [])
            raise ValueError("checksum")
        monkeypatch.setattr(audit_phase, "_read_s2_paper", fake_read)
        evidence, cohorts = audit_phase._load_evidence(tmp_path, selection)
        assert set(evidence) == {aid}
        assert cohorts[str(first)]["status"] == "incomplete"
        assert cohorts[str(first)]["unreadable_ids"] == ["2501.99999"]
        assert cohorts[str(second)] == {"status": "missing", "papers_with_evidence": 0,
                                        "detail": f"S2 cohort {second} chưa có checkpoint hoàn tất."}
