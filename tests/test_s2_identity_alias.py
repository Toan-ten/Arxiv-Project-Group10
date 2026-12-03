"""Bản ghi S2 gộp hai arXiv ID của cùng một công trình (``s2_merged_arxiv_record_v1``).

Ví dụ thật: S2 trả ``ARXIV:2501.06206`` về bản ghi mang ``ArXiv: 2403.19664``;
hai ID trên arXiv có cùng tiêu đề và tác giả. Kiểm tra ngoại tuyến, không gọi mạng.
"""
import copy
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.m1.config import M1Config
from src import m1_phases
from src.m1.s2 import batch as s2_batch
from src.m1.s2 import integration as s2_integration
from src.m1.s2 import client as s2
from src.m1.runtime.cohort_runner import FastProductionRunner
from src.m1.phases import s2_evidence
from src.m1.phases import s2 as s2_phase
from src.m1.storage.corpus import StorageError
from test_s2_batch_optimization import batch_paper, fetch, transport  # noqa: F401
from test_semantic_scholar import Response, identifiers, paper

REQUESTED = "2501.06206"
MERGED = "2403.19664"
ARXIV_TITLE = (r"$\,_{3}F_{4}$ hypergeometric functions as a sum of a product of "
               r"$\,_{2}F_{3}$ functions")
S2_TITLE = "3F4 Hypergeometric Functions as a Sum of a Product of 2F3 Functions"
REFERENCE = {"title": ARXIV_TITLE, "authors": ["Jack C. Straton"]}


def merged_paper(identifier=REQUESTED, other=MERGED):
    value = paper(identifier)
    value.update(externalIds={"ArXiv": other}, title=S2_TITLE,
                 authors=[{"authorId": "1", "name": "J. Straton"}])
    return value


def test_alias_evidence_accepts_same_work_with_latex_title():
    evidence = s2.identity_alias_evidence(REQUESTED, merged_paper(), REFERENCE)
    assert evidence == {
        "rule": "s2_merged_arxiv_record_v1",
        "s2_arxiv_id": MERGED,
        "requested_title": ARXIV_TITLE,
        "requested_authors": ["Jack C. Straton"],
        "title_key": "3f4hypergeometricfunctionsasasumofaproductof2f3functions",
        "shared_surnames": ["straton"],
    }


@pytest.mark.parametrize("change, reference", [
    ({"title": "A different paper about hypergeometric functions"}, REFERENCE),
    ({"authors": [{"authorId": "2", "name": "Someone Else"}]}, REFERENCE),
    ({"externalIds": {"ArXiv": REQUESTED}}, REFERENCE),
    ({"externalIds": {"ArXiv": "not-an-id"}}, REFERENCE),
    ({"title": "Short"}, {"title": "Short", "authors": ["Jack C. Straton"]}),
    ({}, None),
    ({}, {"title": ARXIV_TITLE, "authors": None}),
    ({}, {"title": None, "authors": ["Jack C. Straton"]}),
])
def test_alias_evidence_rejects_unproven_identity(change, reference):
    value = merged_paper()
    value.update(change)
    assert s2.identity_alias_evidence(REQUESTED, value, reference) is None


def _fetch(state, ids, **kwargs):
    return s2.fetch_metadata(ids, limiter=state.limiter, max_attempts=1, **kwargs)


def test_fetch_metadata_without_reference_still_rejects_mismatch(transport):  # noqa: F811
    transport.outcomes.append([merged_paper()])
    row = _fetch(transport, [REQUESTED])[0]
    assert (row["status"], row["error"], row["paper"]) == (
        "invalid_response", "arxiv_identity_mismatch", None)
    assert "identity_alias" not in row


def test_fetch_metadata_accepts_merged_record_with_evidence(transport):  # noqa: F811
    transport.outcomes.append([merged_paper()])
    lookups = []

    def reference(identifier):
        lookups.append(identifier)
        return REFERENCE

    row = _fetch(transport, [REQUESTED], identity_reference=reference)[0]
    assert row["status"] == "found" and row["error"] is None
    assert row["identity_alias"]["s2_arxiv_id"] == MERGED
    assert lookups == [REQUESTED]
    assert s2_integration.metadata_result(row, REQUESTED) is row


def test_fetch_metadata_never_aliases_record_with_other_title(transport):  # noqa: F811
    transport.outcomes.append([merged_paper()])
    row = _fetch(transport, [REQUESTED], identity_reference=lambda _id: {
        "title": "Unrelated work on brain-computer interfaces", "authors": ["Jack C. Straton"]})[0]
    # Không phải alias; tiêu đề khác hẳn nên là xung đột danh tính (xem test_s2_identity_conflict).
    assert row["status"] == "not_found" and row["paper"] is None
    assert "identity_alias" not in row
    assert row["identity_conflict"]["rule"] == "s2_foreign_arxiv_record_v1"


def test_matching_identities_never_consult_reference(transport):  # noqa: F811
    ids = identifiers(2)
    transport.outcomes.append([paper(i) for i in ids])
    reference = Mock(return_value=REFERENCE)
    rows = _fetch(transport, ids, identity_reference=reference)
    assert [row["status"] for row in rows] == ["found", "found"]
    assert all("identity_alias" not in row for row in rows)
    reference.assert_not_called()


def test_enrichment_batch_attaches_alias_and_references(transport):  # noqa: F811
    ids = identifiers(2)
    other = batch_paper(REQUESTED)
    other.update(externalIds={"ArXiv": MERGED}, title=S2_TITLE,
                 authors=[{"authorId": "1", "name": "Jack Straton"}])
    transport.outcomes.append([batch_paper(ids[0]), other])
    rows = fetch(transport, [ids[0], REQUESTED],
                 identity_reference=lambda i: REFERENCE if i == REQUESTED else None)
    assert len(transport.calls) == 1
    assert "identity_alias" not in rows[0]["metadata"]
    assert rows[1]["metadata"]["identity_alias"]["s2_arxiv_id"] == MERGED
    assert rows[1]["references"]["status"] == "complete"
    s2_integration.metadata_result(rows[1]["metadata"], REQUESTED)


def _found_row():
    return {"arxiv_id": REQUESTED, "status": "found", "http_status": 200, "attempts": 1,
            "paper": merged_paper(), "error": None,
            "identity_alias": s2.identity_alias_evidence(REQUESTED, merged_paper(), REFERENCE)}


@pytest.mark.parametrize("mutate", [
    lambda row: row.update(identity_alias=None) or row.pop("identity_alias"),
    lambda row: row["identity_alias"].update(s2_arxiv_id="2403.19665"),
    lambda row: row["identity_alias"].update(requested_title="Something else entirely"),
    lambda row: row["identity_alias"].update(shared_surnames=["other"]),
    lambda row: row["paper"]["externalIds"].update(ArXiv="2403.19665"),
    lambda row: row["paper"].update(title="Edited after the alias was recorded"),
    lambda row: row.update(identity_alias="yes"),
])
def test_stored_alias_evidence_is_recomputed(mutate):
    row = _found_row()
    assert s2_integration.metadata_result(copy.deepcopy(row), REQUESTED)
    mutate(row)
    with pytest.raises(StorageError):
        s2_integration.metadata_result(row, REQUESTED)


def test_alias_is_only_allowed_on_found_rows():
    row = {"arxiv_id": REQUESTED, "status": "not_found", "http_status": 200, "attempts": 1,
           "paper": None, "error": None, "identity_alias": _found_row()["identity_alias"]}
    with pytest.raises(StorageError):
        s2_integration.metadata_result(row, REQUESTED)


def test_corpus_identity_reference_reads_arxiv_title_and_authors():
    store = Mock()
    store.read_metadata.return_value = {"title": ARXIV_TITLE, "authors": ["Jack C. Straton"]}
    runner = SimpleNamespace(store=store)
    assert s2_phase._corpus_identity_reference(runner, "24120260", REQUESTED) == REFERENCE
    store.read_metadata.side_effect = StorageError("missing")
    assert s2_phase._corpus_identity_reference(runner, "24120260", REQUESTED) is None
    store.read_metadata.side_effect = None
    store.read_metadata.return_value = {"title": None, "authors": []}
    assert s2_phase._corpus_identity_reference(runner, "24120260", REQUESTED) is None


def test_s2_resume_resolves_merged_record_and_completes_cohort(tmp_path, monkeypatch):
    """Lô kẹt ``partial`` vì identity mismatch hoàn tất ở lần chạy lại kế tiếp."""
    ids = [i for member, i in s2_phase.cohort_pairs(151) if member == "24120260"]
    alias_id = ids[-1]
    monkeypatch.setattr(m1_phases, "FastProductionRunner", lambda **kw: FastProductionRunner(
        **kw, scratch_root=tmp_path / "scratch"))
    stuck_rows = [{
        "metadata": {"arxiv_id": identifier, "status": "invalid_response", "http_status": 200,
                     "attempts": 1, "paper": None, "error": "arxiv_identity_mismatch"}
        if identifier == alias_id else
        {"arxiv_id": identifier, "status": "found", "http_status": 200, "attempts": 1,
         "paper": paper(identifier), "error": None},
        "references": s2_batch._snapshot(identifier, batch_paper(identifier))[0],
        "fallback_reason": None,
    } for identifier in ids]
    monkeypatch.setattr(s2_batch, "fetch_enrichment", Mock(return_value=stuck_rows))
    settings = dict(drive_root=tmp_path / "drive", local_root=tmp_path / "local",
                    semantic_scholar_api_key="offline-key", cohort_limit=1,
                    config=M1Config.from_options(auto_resume_429=False))
    first = m1_phases.run_m1_s2_member("24120260", **settings)
    assert (first["metadata_complete"], first["references_complete"]) == (99, 100)

    references = {"title": "Merged fixture work title", "authors": ["Ada Lovelace"]}
    looked_up = []

    def corpus_reference(runner, member, identifier):
        looked_up.append((member, identifier))
        return references if identifier == alias_id else None

    monkeypatch.setattr(s2_phase, "_corpus_identity_reference", corpus_reference)

    def metadata_only(requested, *, batch_size, identity_reference=None, **_kwargs):
        rows = []
        for identifier in requested:
            merged = paper(identifier)
            merged.update(externalIds={"ArXiv": "2310.08051"}, title="Merged fixture work title",
                          authors=[{"authorId": None, "name": "A. Lovelace"}])
            evidence = s2.identity_alias_evidence(
                identifier, merged, identity_reference(identifier) if identity_reference else None)
            if evidence is None:
                rows.append({"arxiv_id": identifier, "status": "invalid_response",
                             "http_status": 200, "attempts": 1, "paper": None,
                             "error": "arxiv_identity_mismatch"})
            else:
                rows.append({"arxiv_id": identifier, "status": "found", "http_status": 200,
                             "attempts": 1, "paper": merged, "error": None,
                             "identity_alias": evidence})
        return rows

    monkeypatch.setattr(s2, "fetch_metadata", metadata_only)
    second = m1_phases.run_m1_s2_member("24120260", **settings)
    assert (second["metadata_complete"], second["references_complete"]) == (100, 100)
    assert looked_up == [("24120260", alias_id)]
    checkpoint = next((tmp_path / "drive").rglob("cohort_0151/checkpoint.json"))
    saved = json.loads(checkpoint.read_text())
    assert saved["status"] == "complete"
    assert saved["papers"][alias_id]["metadata_status"] == "found"
    folder = s2_evidence.arxiv_id_to_folder_key(alias_id)
    stored = json.loads((checkpoint.parent / "papers" / f"{folder}/metadata.json").read_text())
    assert stored["result"]["identity_alias"]["s2_arxiv_id"] == "2310.08051"
    assert stored["history"][-1]["error"] == "arxiv_identity_mismatch"
    selection = {"mssv": "24120260", "fingerprint": saved["fingerprint"]}
    _, evidence = s2_evidence._validate_s2_cohort(checkpoint.parent.parent.parent, {
        **selection, "cohorts": [151],
    }, 151)
    assert evidence[alias_id][0]["identity_alias"]["rule"] == "s2_merged_arxiv_record_v1"


@pytest.mark.parametrize("restore_works", [True, False])
def test_s2_restores_cohort_corpus_once_when_identity_reference_is_missing(tmp_path, monkeypatch, restore_works):
    """Runtime mới chưa có corpus cục bộ: khôi phục lô từ archive rồi mới xét alias."""
    ids = [i for member, i in s2_phase.cohort_pairs(151) if member == "24120260"]
    alias_id = ids[-1]
    monkeypatch.setattr(m1_phases, "FastProductionRunner", lambda **kw: FastProductionRunner(
        **kw, scratch_root=tmp_path / "scratch"))
    restored = []

    def restore_cohort(self, number, **kwargs):
        restored.append((number, kwargs))
        if not restore_works:
            raise FileNotFoundError("no archive")
        return 100

    monkeypatch.setattr(FastProductionRunner, "restore_cohort", restore_cohort)
    references = {"title": "Merged fixture work title", "authors": ["Ada Lovelace"]}
    monkeypatch.setattr(s2_phase, "_corpus_identity_reference",
                        lambda runner, member, identifier: references if restored and restore_works else None)
    monkeypatch.setattr(s2_batch, "fetch_enrichment", Mock(return_value=[{
        "metadata": {"arxiv_id": identifier, "status": "invalid_response", "http_status": 200,
                     "attempts": 1, "paper": None, "error": "arxiv_identity_mismatch"}
        if identifier == alias_id else
        {"arxiv_id": identifier, "status": "found", "http_status": 200, "attempts": 1,
         "paper": paper(identifier), "error": None},
        "references": s2_batch._snapshot(identifier, batch_paper(identifier))[0],
        "fallback_reason": None,
    } for identifier in ids]))

    def metadata_only(requested, *, batch_size, identity_reference=None, **_kwargs):
        rows = []
        for identifier in requested:
            merged = paper(identifier)
            merged.update(externalIds={"ArXiv": "2310.08051"}, title="Merged fixture work title",
                          authors=[{"authorId": None, "name": "A. Lovelace"}])
            # Gọi hai lần: lần sau không được khôi phục lại.
            identity_reference(identifier)
            evidence = s2.identity_alias_evidence(identifier, merged, identity_reference(identifier))
            rows.append({"arxiv_id": identifier, "status": "invalid_response", "http_status": 200,
                         "attempts": 1, "paper": None, "error": "arxiv_identity_mismatch"}
                        if evidence is None else
                        {"arxiv_id": identifier, "status": "found", "http_status": 200,
                         "attempts": 1, "paper": merged, "error": None, "identity_alias": evidence})
        return rows

    monkeypatch.setattr(s2, "fetch_metadata", metadata_only)
    settings = dict(drive_root=tmp_path / "drive", local_root=tmp_path / "local",
                    semantic_scholar_api_key="offline-key", cohort_limit=1,
                    config=M1Config.from_options(auto_resume_429=False))
    first = m1_phases.run_m1_s2_member("24120260", **settings)
    assert (first["metadata_complete"], first["references_complete"]) == (99, 100)
    result = m1_phases.run_m1_s2_member("24120260", **settings)
    assert restored == [(151, {"require_manifest": True, "verify_bbl_artifacts": False})]
    expected = (100, 100) if restore_works else (99, 100)
    assert (result["metadata_complete"], result["references_complete"]) == expected
