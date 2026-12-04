"""Offline regression checks for audited provider gaps and interrupted cleanup."""
import copy
import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.m1.config import M1Config
from src.m1.s2 import batch as s2_batch
from src.m1.s2 import integration as s2_integration
from src.m1.runtime.resources import ResourceSampler
from src.m1.s2.quality import assess_references
from src.m1.runtime.sessions import observe_stage
from test_s2_batch_optimization import batch_paper, transport  # noqa: F401
from test_semantic_scholar import identifiers


def test_batch_fallback_persists_original_list_and_validates_reason(transport):
    identifier = identifiers(1)[0]
    original = batch_paper(identifier)
    original["referenceCount"] = 2
    transport.outcomes.append([original])
    row = s2_batch.fetch_enrichment([identifier], limiter=transport.limiter)[0]
    metadata = row["metadata"]
    assert metadata["batch_fallback"]["references"] == original["references"]
    s2_integration.metadata_result(metadata, identifier)
    bad = copy.deepcopy(metadata)
    bad["batch_fallback"]["reason"] = "references_missing_or_invalid"
    with pytest.raises(ValueError, match="batch_fallback_reason"):
        s2_integration.metadata_result(bad, identifier)


@pytest.mark.parametrize("reported,received", [(82, 81), (79, 78)])
def test_terminal_pagination_does_not_claim_count_agreement(reported, received):
    identifier = identifiers(1)[0]
    snapshot = s2_batch._snapshot(identifier, batch_paper(identifier))[0]
    snapshot["items"] *= received
    snapshot["provenance"].pop("retrieval_strategy")
    snapshot["coverage"].update(retrieved_count=received, reported_total=None)
    quality = assess_references({"paper": {"referenceCount": reported}}, snapshot)
    assert quality["pagination_complete"] is True
    assert quality["collection_complete"] is True
    assert quality["count_match"] is False
    assert quality["retrieved_count"] == received


def test_unknown_count_is_distinct_from_verified_empty_list():
    identifier = identifiers(1)[0]
    paper = batch_paper(identifier)
    paper.update(referenceCount=0, references=[])
    snapshot = s2_batch._snapshot(identifier, paper)[0]
    assert assess_references({"paper": paper}, snapshot)["count_match"] is True
    assert assess_references({"paper": {}}, snapshot)["count_match"] is None


def test_shutdown_does_not_wait_for_stuck_final_disk_or_accept_late_samples(tmp_path):
    entered, release = threading.Event(), threading.Event()
    def read(_):
        entered.set()
        release.wait(3)
        return 42
    sampler = ResourceSampler(tmp_path, disk_reader=read)
    worker = threading.Thread(target=sampler.sample_disk, daemon=True)
    worker.start()
    assert entered.wait(1)
    sampler._threads.append((worker, False))
    try:
        sampler.stop(timeout=0.01)
        before = sampler.report()
        assert before["disk"]["final_corpus_status"] == "not_collected"
        release.set()
        worker.join(timeout=1)
        sampler.sample_disk(final=True)
        assert sampler.report() == before
    finally:
        release.set()


def test_observation_closes_even_when_cleanup_is_interrupted(tmp_path, monkeypatch):
    from src.m1.storage.layout import DriveLayout
    from src.m1.runtime.sessions import start_session_envelope
    layout = DriveLayout(tmp_path / "drive" / "24120260")
    runner = SimpleNamespace(corpus_dir=tmp_path / "corpus", scratch_dir=tmp_path / "scratch", layout=layout)
    start_session_envelope(layout.sessions, "test", "s2")
    def interrupt(self):
        self._stop.set()
        raise KeyboardInterrupt
    monkeypatch.setattr(ResourceSampler, "stop", interrupt)
    with pytest.raises(KeyboardInterrupt):
        observe_stage(runner, "s2", 151, lambda: {"status": "partial"}, session_id="test")
    record = json.loads(next(layout.sessions.glob("*/stages/*.json")).read_text())
    assert record["execution_status"] == "returned"
    assert record["result"]["status"] == "partial"
    assert record["cleanup_status"] == "interrupted" and record["finished_at"]


def test_legacy_76_paper_checkpoint_resumes_only_24_without_rewriting_evidence(tmp_path, monkeypatch):
    from src import m1_phases
    from src.m1.s2 import client as semantic_scholar
    from src.m1.runtime.cohort_runner import FastProductionRunner
    from src.m1.phases.checkpoint import _persist_selection, _write_json
    from src.m1.phases.common import build_member_selection
    from src.m1.phases.s2_evidence import (
        _cohort_s2_paths,
        _new_s2_manifest,
        _save_s2_metadata,
        _save_s2_references,
    )

    drive = tmp_path / "drive"
    drive.mkdir()
    selection = build_member_selection("24120260", 1)
    root = _persist_selection(drive, selection)
    cohort_root, checkpoint = _cohort_s2_paths(root, 151)
    cohort_root.mkdir(parents=True)
    manifest = _new_s2_manifest(selection, 151)
    def row(identifier):
        parent = batch_paper(identifier)
        return {"metadata": {"arxiv_id": identifier, "status": "found", "http_status": 200,
                             "attempts": 1, "paper": {k: v for k, v in parent.items() if k != "references"},
                             "error": None},
                "references": s2_batch._snapshot(identifier, parent)[0], "fallback_reason": None}
    for identifier in manifest["ids"][:76]:
        value = row(identifier)
        if identifier == manifest["ids"][0]:
            value["metadata"]["paper"]["referenceCount"] = 2
        _save_s2_metadata(manifest, cohort_root, identifier, value["metadata"])
        _save_s2_references(manifest, cohort_root, identifier, value["references"])
    for name in list(manifest["files"]):
        if name.endswith("quality.json"):
            (cohort_root / "papers" / name).unlink()
            del manifest["files"][name]
    before = {name: (cohort_root / "papers" / name).read_bytes() for name in manifest["files"]}
    manifest.update(status="partial", metadata_complete=76, references_complete=76,
                    stopped=True, stop_reason={"type": "interrupted", "stage": "s2"})
    _write_json(checkpoint, manifest)
    fetch = Mock(side_effect=lambda ids, **_: [row(identifier) for identifier in ids])
    monkeypatch.setattr(s2_batch, "fetch_enrichment", fetch)
    monkeypatch.setattr(semantic_scholar, "fetch_references", Mock(side_effect=AssertionError("unexpected fallback")))
    monkeypatch.setattr(m1_phases, "FastProductionRunner", lambda **kw: FastProductionRunner(
        **kw, scratch_root=tmp_path / "scratch"))
    result = m1_phases.run_m1_s2_member(
        "24120260", drive_root=drive, local_root=tmp_path / "local", cohort_limit=1,
        semantic_scholar_api_key="offline-key", config=M1Config.from_options(reference_strategy="batch_m1", auto_resume_429=False),
    )
    assert result["references_complete"] == 100
    assert result["reference_quality"]["count_mismatch_papers"] == 1
    assert fetch.call_count == 1 and fetch.call_args.args[0] == manifest["ids"][76:]
    assert all((cohort_root / "papers" / name).read_bytes() == raw for name, raw in before.items())
    saved = json.loads(checkpoint.read_text())
    quality_name = next(name for name in saved["files"] if name.endswith("quality.json"))
    quality_path = cohort_root / "papers" / quality_name
    bad = json.loads(quality_path.read_text())
    bad["input_sha256"]["metadata"] = "0" * 64
    saved["files"][quality_name] = _write_json(quality_path, bad)
    _write_json(checkpoint, saved)
    with pytest.raises(m1_phases.M1PhaseError, match="quality"):
        m1_phases.run_m1_s2_member(
            "24120260", drive_root=drive, local_root=tmp_path / "local", cohort_limit=1,
            semantic_scholar_api_key="offline-key", config=M1Config.from_options(reference_strategy="batch_m1", auto_resume_429=False),
        )
    assert fetch.call_count == 1
