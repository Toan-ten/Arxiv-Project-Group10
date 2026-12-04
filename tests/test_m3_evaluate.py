"""Tests for ``src.m3.evaluate``."""
from __future__ import annotations

import pytest

from src.m3.data import Publication
from src.m3.evaluate import error_analysis, evaluate, mrr, reciprocal_rank
from src.m3.types import Label, Partition, Source, Status


def test_reciprocal_rank_bounds_and_nulls() -> None:
    cands = ["r1", "r2", "r3", "r4", "r5", "r6"]
    assert reciprocal_rank(cands, "r1") == pytest.approx(1.0)
    assert reciprocal_rank(cands, "r2") == pytest.approx(0.5)
    assert reciprocal_rank(cands, "r5") == pytest.approx(0.2)
    assert reciprocal_rank(cands, "r6") == 0.0
    assert reciprocal_rank(["r1", None, None, None, None], None) == 0.0
    assert reciprocal_rank([], "r1") == 0.0


def test_mrr_excludes_non_matched_statuses_and_computes_hits() -> None:
    labels = {
        ("p1", "k1"): Label("p1", "k1", Source.MANUAL, Status.MATCHED, "r1", "rev", "ok"),
        ("p1", "k2"): Label("p1", "k2", Source.MANUAL, Status.MATCHED, "r2", "rev", "ok"),
        ("p1", "k3"): Label("p1", "k3", Source.MANUAL, Status.MATCHED, "r9", "rev", "miss"),
        ("p1", "k4"): Label("p1", "k4", Source.MANUAL, Status.NO_MATCH, None, "rev", "none"),
        ("p1", "k5"): Label("p1", "k5", Source.AUTO, Status.HEURISTIC_NO_MATCH, None, "rule", "none", "v1"),
        ("p1", "k6"): Label("p1", "k6", Source.AUTO, Status.UNRESOLVED, None, "rule", "empty", "v1"),
    }
    rankings = {
        ("p1", "k1"): ["r1", "r2", None, None, None],  # rank 1 -> 1.0
        ("p1", "k2"): ["r1", "r3", "r2", None, None],  # rank 3 -> 1/3
        ("p1", "k3"): ["r1", "r2", "r3", "r4", "r5"],  # not in top 5 -> 0.0
        ("p1", "k4"): ["r1", None, None, None, None],  # excluded
        ("p1", "k5"): ["r1", None, None, None, None],  # excluded
        ("p1", "k6"): [None, None, None, None, None],  # excluded
    }
    keys = [("p1", f"k{i}") for i in range(1, 7)] + [("p1", "unlabeled")]
    report = mrr(rankings, labels, keys)

    assert report["denominator"] == 3
    assert report["numerator"] == pytest.approx(1.0 + 1.0 / 3.0)
    assert report["mrr_at_5"] == pytest.approx((1.0 + 1.0 / 3.0) / 3.0)
    assert report["hits_at"][1] == pytest.approx(1.0 / 3.0)
    assert report["hits_at"][2] == pytest.approx(1.0 / 3.0)
    assert report["hits_at"][3] == pytest.approx(2.0 / 3.0)
    assert report["hits_at"][4] == pytest.approx(2.0 / 3.0)
    assert report["hits_at"][5] == pytest.approx(2.0 / 3.0)
    assert report["excluded"] == {
        "heuristic_no_match": 1,
        "no_match": 1,
        "unlabeled": 1,
        "unresolved": 1,
    }
    assert mrr(rankings, labels, [])["mrr_at_5"] == 0.0


def test_evaluate_slices_and_entries() -> None:
    labels = {
        ("p1", "k1"): Label("p1", "k1", Source.MANUAL, Status.MATCHED, "r1", "rev", "ok"),
        ("p1", "k2"): Label("p1", "k2", Source.MANUAL, Status.NO_MATCH, None, "rev", "none"),
        ("p2", "k1"): Label("p2", "k1", Source.AUTO, Status.MATCHED, "r2", "rule", "ok", "v1"),
        ("p3", "k1"): Label("p3", "k1", Source.MANUAL, Status.MATCHED, "r1", "rev", "ok"),
    }
    rankings = {
        ("p1", "k1"): ["r1", None, None, None, None],
        ("p1", "k2"): ["r1", None, None, None, None],
        ("p2", "k1"): ["r1", "r2", None, None, None],
        ("p3", "k1"): ["r2", None, None, None, None],  # train only, must not enter test
    }
    partitions = {"p1": Partition.TEST, "p2": Partition.TEST, "p3": Partition.TRAIN}
    members = {"p1": "m1", "p2": "m2", "p3": "m1"}

    rep = evaluate(rankings, labels, partitions, members, Partition.TEST)
    assert rep["partition"] == "test"
    assert rep["official"]["denominator"] == 2
    assert rep["official"]["mrr_at_5"] == pytest.approx(0.75)
    assert rep["official"]["excluded"] == {"no_match": 1}
    assert rep["by_source"]["manual"]["mrr_at_5"] == pytest.approx(1.0)
    assert rep["by_source"]["auto"]["mrr_at_5"] == pytest.approx(0.5)
    assert rep["by_member"]["m1"]["mrr_at_5"] == pytest.approx(1.0)
    assert rep["by_member"]["m2"]["mrr_at_5"] == pytest.approx(0.5)
    assert rep["by_member_source"]["m1"]["manual"]["denominator"] == 1
    assert rep["by_member_source"]["m2"]["auto"]["denominator"] == 1
    assert rep["entries"] == [
        {
            "arxiv_id": "p1",
            "citation_key": "k1",
            "member": "m1",
            "source": "manual",
            "truth": "r1",
            "rank": 1,
            "rr": 1.0,
        },
        {
            "arxiv_id": "p2",
            "citation_key": "k1",
            "member": "m2",
            "source": "auto",
            "truth": "r2",
            "rank": 2,
            "rr": 0.5,
        },
    ]


def test_error_analysis_categories_priority_and_example_cap() -> None:
    refs = (
        {"arxiv_id": "p1", "ref_arxiv_id": "r_ok", "ref_title": "Exact Match Paper"},
        {"arxiv_id": "p1", "ref_arxiv_id": "r_miss", "ref_title": "Totally Different Quantum Gravity"},
        {"arxiv_id": "p1", "ref_arxiv_id": "r_conf", "ref_title": "Deep Graph Learning"},
        {"arxiv_id": "p1", "ref_arxiv_id": "r_true", "ref_title": "Deep Graph Learning"},
        {"arxiv_id": "p1", "ref_arxiv_id": "r_other", "ref_title": "Unrelated Topic"},
    )
    entries = [
        {"arxiv_id": "p1", "citation_key": "rank1", "title": "Exact Match Paper"},
        {"arxiv_id": "p1", "citation_key": "empty", "title": ""},
        {"arxiv_id": "p1", "citation_key": "dissim", "title": "BibTeX Parser Notes"},
        {"arxiv_id": "p1", "citation_key": "confuse", "title": "Deep Graph Learning"},
        {"arxiv_id": "p1", "citation_key": "other", "title": "Deep Graph Learning"},
    ]
    # Add 6 more missing-title rows to verify the 5-example cap
    for idx in range(6):
        entries.append({"arxiv_id": "p1", "citation_key": f"empty_{idx}", "title": ""})

    pub = Publication("p1", "m1", tuple(entries), refs)
    rankings = {
        ("p1", "rank1"): ["r_ok", None, None, None, None],
        ("p1", "empty"): ["r_other", "r_true", None, None, None],
        ("p1", "dissim"): ["r_other", "r_miss", None, None, None],
        ("p1", "confuse"): ["r_conf", "r_true", None, None, None],
        ("p1", "other"): ["r_other", "r_true", None, None, None],
        **{("p1", f"empty_{i}"): ["r_other", None, None, None, None] for i in range(6)},
    }
    report_entries = [
        {"arxiv_id": "p1", "citation_key": "rank1", "truth": "r_ok", "rank": 1},
        {"arxiv_id": "p1", "citation_key": "empty", "truth": "r_true", "rank": 2},
        {"arxiv_id": "p1", "citation_key": "dissim", "truth": "r_miss", "rank": 2},
        {"arxiv_id": "p1", "citation_key": "confuse", "truth": "r_true", "rank": 2},
        {"arxiv_id": "p1", "citation_key": "other", "truth": "r_true", "rank": 2},
        *[
            {"arxiv_id": "p1", "citation_key": f"empty_{i}", "truth": "r_true", "rank": None}
            for i in range(6)
        ],
    ]

    analysis = error_analysis(report_entries, {"p1": pub}, rankings)
    assert analysis["total_errors"] == 10
    assert analysis["counts"] == {
        "entry_title_missing": 7,
        "truth_title_dissimilar": 1,
        "confusable_candidate": 1,
        "other": 1,
    }
    assert len(analysis["examples"]["entry_title_missing"]) == 5
    ex_conf = analysis["examples"]["confusable_candidate"][0]
    assert ex_conf["citation_key"] == "confuse"
    assert ex_conf["rank"] == 2
    assert ex_conf["top_candidate"] == "r_conf"
    assert ex_conf["truth_title"] == "Deep Graph Learning"
