"""``ARXIV:<id>`` trỏ sang bản ghi S2 của công trình khác (``s2_foreign_arxiv_record_v1``).

Ví dụ thật (24120035, 30/11/2026): S2 trả ``ARXIV:2507.16687`` về bản ghi mang
``ArXiv: 2508.11089`` với tiêu đề khác hẳn; DOI arXiv và tìm theo tiêu đề đều 404.
Ví dụ thật cho ``s2_other_arxiv_record_v1`` (24120232, 30/11/2026): S2 gộp
``ARXIV:2502.12527`` vào bản ghi ``ArXiv: 2505.15450`` cùng tác giả, tiêu đề gần
giống (độ giống 0,88) nhưng không trùng, nên không đạt alias.
Kiểm tra ngoại tuyến, không gọi mạng.
"""
import copy
import json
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
from src.m1.phases.common import M1PhaseError
from src.m1.storage.corpus import StorageError
from test_s2_batch_optimization import batch_paper, fetch, transport  # noqa: F401
from test_semantic_scholar import identifiers, paper

REQUESTED = "2507.16687"
FOREIGN = "2508.11089"
ARXIV_TITLE = ("Assessing robustness and bias in 1D retrievals of 3D Global Circulation "
               "Models at high spectral resolution: a WASP-76 b simulation case study in "
               "emission")
S2_TITLE = ("First Results from WINERED: Detection of Emission Lines from Neutral Iron and "
            "a Combined Set of Trace Species on the Dayside of WASP-189 b")
REFERENCE = {"title": ARXIV_TITLE, "authors": ["Lennart van Sluijs", "Hayley Beltz"]}


def foreign_paper(identifier=REQUESTED, other=FOREIGN, title=S2_TITLE):
    value = paper(identifier)
    value.update(externalIds={"ArXiv": other}, title=title,
                 authors=[{"authorId": "1", "name": "Lennart van Sluijs"}])
    return value


def _fetch(state, ids, **kwargs):
    return s2.fetch_metadata(ids, limiter=state.limiter, max_attempts=1, **kwargs)


def test_conflict_evidence_for_real_foreign_record():
    evidence = s2.identity_conflict_evidence(REQUESTED, foreign_paper(), REFERENCE)
    assert evidence["rule"] == "s2_foreign_arxiv_record_v1"
    assert evidence["s2_arxiv_id"] == FOREIGN
    assert evidence["s2_title"] == S2_TITLE
    assert evidence["requested_title"] == ARXIV_TITLE
    assert evidence["title_similarity"] < s2.IDENTITY_CONFLICT_MAX_SIMILARITY
    assert s2.identity_conflict_evidence(
        REQUESTED, s2.conflict_record(evidence), REFERENCE) == evidence


@pytest.mark.parametrize("change, reference", [
    ({"title": ARXIV_TITLE}, REFERENCE),  # cùng công trình: thuộc quy tắc alias
    ({"externalIds": {"ArXiv": REQUESTED}}, REFERENCE),
    ({"externalIds": {"ArXiv": "not-an-id"}}, REFERENCE),
    ({"externalIds": {}}, REFERENCE),
    ({"title": None}, REFERENCE),
    ({"title": "!!!"}, REFERENCE),
    ({}, None),
    ({}, {"title": ARXIV_TITLE, "authors": None}),
])
def test_conflict_evidence_requires_other_arxiv_record(change, reference):
    value = foreign_paper()
    value.update(change)
    assert s2.identity_conflict_evidence(REQUESTED, value, reference) is None


@pytest.mark.parametrize("change, reference", [
    ({"title": ARXIV_TITLE.replace("emission", "transmission")
      .replace("Assessing", "Testing")}, {**REFERENCE, "authors": ["Someone Else"]}),
    ({"title": "Short"}, REFERENCE),
    ({}, {"title": "Short", "authors": []}),
])
def test_similar_or_short_titles_are_other_arxiv_records(change, reference):
    value = foreign_paper()
    value.update(change)
    evidence = s2.identity_conflict_evidence(REQUESTED, value, reference)
    assert evidence["rule"] == s2.IDENTITY_OTHER_RECORD_RULE
    assert s2.identity_conflict_evidence(REQUESTED, s2.conflict_record(evidence), reference) == evidence


def test_real_merged_resubmission_is_other_arxiv_record():
    requested = "2502.12527"
    authors = ["Die Chen", "Zhiwen Li", "Cen Chen", "Yuexiang Xie", "Xiaodan Li", "Jinyan Ye"]
    reference = {"title": "Comprehensive Assessment and Analysis for NSFW Content Erasure in "
                          "Text-to-Image Diffusion Models", "authors": authors}
    value = paper(requested)
    value.update(externalIds={"ArXiv": "2505.15450"},
                 title="Comprehensive Evaluation and Analysis for NSFW Concept Erasure in "
                       "Text-to-Image Diffusion Models",
                 authors=[{"authorId": str(i), "name": n} for i, n in enumerate(
                     ["Die Chen", "Zhi-Wen Li", "Cen Chen", "Yue-Xiang Xie", "Xiao-Dan Li", "Jin-Yan Ye"])])
    assert s2.identity_alias_evidence(requested, value, reference) is None
    evidence = s2.identity_conflict_evidence(requested, value, reference)
    assert evidence["rule"] == "s2_other_arxiv_record_v1"
    assert evidence["s2_arxiv_id"] == "2505.15450"
    assert evidence["title_similarity"] >= s2.IDENTITY_CONFLICT_MAX_SIMILARITY


def test_fetch_metadata_marks_foreign_record_not_found(transport):  # noqa: F811
    transport.outcomes.append([foreign_paper()])
    row = _fetch(transport, [REQUESTED], identity_reference=lambda _id: REFERENCE)[0]
    assert (row["status"], row["paper"], row["error"]) == ("not_found", None, None)
    assert row["identity_conflict"]["s2_arxiv_id"] == FOREIGN
    assert "identity_alias" not in row
    assert s2_integration.metadata_result(row, REQUESTED) is row


def test_fetch_metadata_marks_similar_other_record_not_found(transport):  # noqa: F811
    similar = ARXIV_TITLE.replace("emission", "transmission").replace("Assessing", "Testing")
    transport.outcomes.append([foreign_paper(title=similar)])
    row = _fetch(transport, [REQUESTED], identity_reference=lambda _id: REFERENCE)[0]
    assert (row["status"], row["paper"], row["error"]) == ("not_found", None, None)
    assert row["identity_conflict"]["rule"] == s2.IDENTITY_OTHER_RECORD_RULE
    assert s2_integration.metadata_result(row, REQUESTED) is row


def test_fetch_metadata_without_reference_still_blocks(transport):  # noqa: F811
    transport.outcomes.append([foreign_paper()])
    row = _fetch(transport, [REQUESTED])[0]
    assert (row["status"], row["error"]) == ("invalid_response", "arxiv_identity_mismatch")


def test_conflict_only_drops_its_own_position(transport):  # noqa: F811
    ids = identifiers(2)
    transport.outcomes.append([paper(ids[0]), foreign_paper(ids[1])])
    rows = _fetch(transport, ids, identity_reference=lambda _id: REFERENCE)
    assert [row["status"] for row in rows] == ["found", "not_found"]
    assert "identity_conflict" not in rows[0]
    assert rows[1]["identity_conflict"]["s2_arxiv_id"] == FOREIGN


def test_enrichment_conflict_has_no_references(transport):  # noqa: F811
    ids = identifiers(1)
    other = batch_paper(REQUESTED)
    other.update(externalIds={"ArXiv": FOREIGN}, title=S2_TITLE)
    transport.outcomes.append([batch_paper(ids[0]), other])
    rows = fetch(transport, [ids[0], REQUESTED],
                 identity_reference=lambda i: REFERENCE if i == REQUESTED else None)
    assert len(transport.calls) == 1
    assert rows[0]["metadata"]["status"] == "found"
    assert rows[1]["metadata"]["status"] == "not_found"
    assert rows[1]["metadata"]["identity_conflict"]["s2_arxiv_id"] == FOREIGN
    assert rows[1]["references"] is None
    s2_integration.metadata_result(rows[1]["metadata"], REQUESTED)


def _conflict_row():
    return {"arxiv_id": REQUESTED, "status": "not_found", "http_status": 200, "attempts": 1,
            "paper": None, "error": None,
            "identity_conflict": s2.identity_conflict_evidence(
                REQUESTED, foreign_paper(), REFERENCE)}


@pytest.mark.parametrize("mutate", [
    lambda row: row["identity_conflict"].update(s2_title=ARXIV_TITLE),
    lambda row: row["identity_conflict"].update(s2_arxiv_id=REQUESTED),
    lambda row: row["identity_conflict"].update(title_similarity=0.01),
    lambda row: row["identity_conflict"].update(rule="other"),
    lambda row: row["identity_conflict"].update(rule="s2_other_arxiv_record_v1"),
    lambda row: row["identity_conflict"].pop("requested_title"),
    lambda row: row.update(identity_conflict="yes"),
    lambda row: row.update(status="found", paper=foreign_paper()),
    lambda row: row.update(status="invalid_response", http_status=200,
                           error="arxiv_identity_mismatch"),
])
def test_stored_conflict_evidence_is_recomputed(mutate):
    row = _conflict_row()
    assert s2_integration.metadata_result(copy.deepcopy(row), REQUESTED)
    mutate(row)
    with pytest.raises(StorageError):
        s2_integration.metadata_result(row, REQUESTED)


def test_conflict_references_snapshot_is_terminal_evidence():
    snapshot = s2_integration.identity_conflict_references(REQUESTED)
    assert s2_integration.references_evidence(snapshot, REQUESTED) == "fresh"
    assert s2_integration.is_identity_conflict_references(snapshot)
    tampered = copy.deepcopy(snapshot)
    tampered["error"]["message"] = "something_else"
    with pytest.raises(StorageError):
        s2_integration.references_evidence(tampered, REQUESTED)
    assert not s2_integration.is_identity_conflict_references(tampered)


def test_other_record_references_snapshot_keeps_its_rule():
    snapshot = s2_integration.identity_conflict_references(REQUESTED, s2.IDENTITY_OTHER_RECORD_RULE)
    assert s2_integration.references_evidence(snapshot, REQUESTED) == "fresh"
    assert s2_integration.is_identity_conflict_references(snapshot)
    assert s2_integration.is_identity_conflict_references(snapshot, s2.IDENTITY_OTHER_RECORD_RULE)
    assert not s2_integration.is_identity_conflict_references(snapshot, s2.IDENTITY_CONFLICT_RULE)


def test_s2_resume_replaces_foreign_references_and_completes_cohort(tmp_path, monkeypatch):
    """Lô kẹt vì bản ghi S2 của công trình khác hoàn tất ở lần chạy lại kế tiếp."""
    ids = [i for member, i in s2_phase.cohort_pairs(151) if member == "24120260"]
    foreign_id = ids[-1]
    monkeypatch.setattr(m1_phases, "FastProductionRunner", lambda **kw: FastProductionRunner(
        **kw, scratch_root=tmp_path / "scratch"))
    stuck_rows = [{
        "metadata": {"arxiv_id": identifier, "status": "invalid_response", "http_status": 200,
                     "attempts": 1, "paper": None, "error": "arxiv_identity_mismatch"}
        if identifier == foreign_id else
        {"arxiv_id": identifier, "status": "found", "http_status": 200, "attempts": 1,
         "paper": paper(identifier), "error": None},
        # references "complete" của ID lệch là references của công trình khác.
        "references": s2_batch._snapshot(identifier, batch_paper(identifier))[0],
        "fallback_reason": None,
    } for identifier in ids]
    monkeypatch.setattr(s2_batch, "fetch_enrichment", Mock(return_value=stuck_rows))
    settings = dict(drive_root=tmp_path / "drive", local_root=tmp_path / "local",
                    semantic_scholar_api_key="offline-key", cohort_limit=1,
                    config=M1Config.from_options(auto_resume_429=False))
    first = m1_phases.run_m1_s2_member("24120260", **settings)
    assert (first["metadata_complete"], first["references_complete"]) == (99, 100)

    monkeypatch.setattr(s2_phase, "_corpus_identity_reference",
                        lambda runner, member, identifier: REFERENCE
                        if identifier == foreign_id else None)

    def metadata_only(requested, *, batch_size, identity_reference=None, **_kwargs):
        rows = []
        for identifier in requested:
            evidence = s2.identity_conflict_evidence(
                identifier, foreign_paper(identifier), identity_reference(identifier))
            assert evidence is not None
            rows.append({"arxiv_id": identifier, "status": "not_found", "http_status": 200,
                         "attempts": 1, "paper": None, "error": None,
                         "identity_conflict": evidence})
        return rows

    monkeypatch.setattr(s2, "fetch_metadata", metadata_only)
    references = Mock(side_effect=AssertionError("must not page ARXIV:<id> references"))
    monkeypatch.setattr(s2, "fetch_references", references)
    second = m1_phases.run_m1_s2_member("24120260", **settings)
    assert (second["metadata_complete"], second["references_complete"]) == (100, 100)
    references.assert_not_called()

    checkpoint = next((tmp_path / "drive").rglob("cohort_0151/checkpoint.json"))
    saved = json.loads(checkpoint.read_text())
    assert saved["status"] == "complete"
    record = saved["papers"][foreign_id]
    assert (record["metadata_status"], record["references_status"]) == ("not_found", "not_found")
    folder = checkpoint.parent / "papers" / s2_evidence.arxiv_id_to_folder_key(foreign_id)
    stored_refs = json.loads((folder / "references.json").read_text())
    assert s2_integration.is_identity_conflict_references(stored_refs["snapshot"])
    assert stored_refs["history"][-1]["status"] == "complete"  # bản cũ được giữ
    stored_meta = json.loads((folder / "metadata.json").read_text())
    assert stored_meta["result"]["identity_conflict"]["s2_arxiv_id"] == FOREIGN

    selection = {"mssv": "24120260", "fingerprint": saved["fingerprint"], "cohorts": [151]}
    phase_root = checkpoint.parent.parent.parent
    _, evidence = s2_evidence._validate_s2_cohort(phase_root, selection, 151)
    assert evidence[foreign_id][1]["status"] == "not_found"

    # Bằng chứng không khớp giữa metadata và references bị từ chối.
    meta_payload = json.loads((folder / "metadata.json").read_text())
    meta_payload["result"].pop("identity_conflict")
    real_read = s2_evidence._read_s2_paper
    monkeypatch.setattr(s2_evidence, "_read_s2_paper", lambda manifest, root, identifier: (
        (meta_payload["result"], stored_refs["snapshot"]) if identifier == foreign_id
        else real_read(manifest, root, identifier)))
    with pytest.raises(M1PhaseError):
        s2_evidence._validate_s2_cohort(phase_root, selection, 151)
