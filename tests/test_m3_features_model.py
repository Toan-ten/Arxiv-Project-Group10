"""Tests for ``src.m3.features`` and ``src.m3.model``."""
from __future__ import annotations

import json
import joblib
import numpy as np
import pytest

from src.m3.data import Publication
from src.m3.features import FEATURE_GROUPS, FEATURES, entry_features
from src.m3.model import (
    MODEL_CONFIG_SCHEMA,
    ModelSpec,
    Ranker,
    ablation,
    default_grid,
    load_model_spec,
    predict,
    rank,
    save_model,
    select_model,
    training_rows,
)
from src.m3.types import Label, Source, Status


def _ref(
    rid: str,
    title: str = "",
    authors: list[str] | None = None,
    date: str = "",
) -> dict:
    return {
        "arxiv_id": "2501.00001",
        "ref_arxiv_id": rid,
        "ref_title": title,
        "ref_authors": [] if authors is None else authors,
        "ref_submission_date": date,
        "ref_s2_id": f"s2-{rid}",
    }


def _entry(
    ckey: str = "k1",
    title: str = "",
    authors: list[str] | str | None = None,
    year: int | None = None,
    url: str = "",
    doi: str = "",
    journal: str = "",
    arxiv_id: str = "2501.00001",
) -> dict:
    return {
        "arxiv_id": arxiv_id,
        "citation_key": ckey,
        "entry_type": "article",
        "title": title,
        "authors": [] if authors is None else authors,
        "year": year,
        "doi": doi,
        "journal": journal,
        "url": url,
    }


def _synthetic_publications() -> tuple[list[Publication], list[Publication], dict]:
    """Build deterministic train & valid publications with clear positive/negative signals."""
    refs_template = [
        ("2101.00001", "Graph Neural Networks for Citations", ["Alice Smith", "Bob Jones"], "2021-03-01"),
        ("2101.00002", "Attention Is All You Need", ["Ashish Vaswani"], "2017-06-12"),
        ("2101.00003", "Deep Residual Learning for Image Recognition", ["Kaiming He"], "2015-12-10"),
        ("2101.00004", "Graph Neural Networks for Molecules", ["Carol White"], "2020-01-15"),
        ("2101.00005", "BERT Pretraining of Deep Bidirectional Transformers", ["Jacob Devlin"], "2018-10-11"),
        ("2101.00006", "Scaling Laws for Neural Language Models", ["Jared Kaplan"], "2020-01-23"),
    ]

    def make_pub(aid: str, member: str, include_missing_year: bool = False) -> Publication:
        refs = tuple(
            {
                "arxiv_id": aid,
                "ref_arxiv_id": rid,
                "ref_title": title,
                "ref_authors": authors,
                "ref_submission_date": date,
                "ref_s2_id": f"s2-{rid}",
            }
            for rid, title, authors, date in refs_template
        )
        entries = (
            _entry(
                "e1",
                r"\textbf{Graph Neural Networks} for Citations",
                ["A. Smith", "B. Jones"],
                2021,
                arxiv_id=aid,
            ),
            _entry(
                "e2",
                "Attention Is All You Need",
                ["A. Vaswani"],
                None if include_missing_year else 2017,
                url="https://arxiv.org/abs/2101.00002",
                arxiv_id=aid,
            ),
            _entry(
                "e3",
                "Deep Residual Learning",
                ["K. He"],
                2016,
                arxiv_id=aid,
            ),
            _entry(
                "e4",
                "Completely Unrelated Textbook on Calculus",
                ["J. Stewart"],
                1999,
                arxiv_id=aid,
            ),
            _entry(
                "e5",
                "",
                [],
                None,
                arxiv_id=aid,
            ),
        )
        return Publication(arxiv_id=aid, member=member, entries=entries, references=refs)

    train_m = make_pub("2501.00001", "m1")
    train_a = make_pub("2501.00002", "m1")
    valid_m = make_pub("2501.00003", "m1", include_missing_year=True)
    valid_a = make_pub("2501.00004", "m1")

    labels = {
        # train manual: matched, matched, matched, no_match, unresolved
        ("2501.00001", "e1"): Label("2501.00001", "e1", Source.MANUAL, Status.MATCHED, "2101.00001", "rev", "ok"),
        ("2501.00001", "e2"): Label("2501.00001", "e2", Source.MANUAL, Status.MATCHED, "2101.00002", "rev", "ok"),
        ("2501.00001", "e3"): Label("2501.00001", "e3", Source.MANUAL, Status.MATCHED, "2101.00003", "rev", "ok"),
        ("2501.00001", "e4"): Label("2501.00001", "e4", Source.MANUAL, Status.NO_MATCH, None, "rev", "none"),
        ("2501.00001", "e5"): Label("2501.00001", "e5", Source.MANUAL, Status.UNRESOLVED, None, "rev", "empty"),
        # train auto: matched + heuristic_no_match + unresolved
        ("2501.00002", "e1"): Label("2501.00002", "e1", Source.AUTO, Status.MATCHED, "2101.00001", "rule", "ok", "v1"),
        ("2501.00002", "e2"): Label("2501.00002", "e2", Source.AUTO, Status.MATCHED, "2101.00002", "rule", "ok", "v1"),
        ("2501.00002", "e3"): Label("2501.00002", "e3", Source.AUTO, Status.MATCHED, "2101.00003", "rule", "ok", "v1"),
        ("2501.00002", "e4"): Label("2501.00002", "e4", Source.AUTO, Status.HEURISTIC_NO_MATCH, None, "rule", "none", "v1"),
        ("2501.00002", "e5"): Label("2501.00002", "e5", Source.AUTO, Status.UNRESOLVED, None, "rule", "empty", "v1"),
        # valid manual
        ("2501.00003", "e1"): Label("2501.00003", "e1", Source.MANUAL, Status.MATCHED, "2101.00001", "rev", "ok"),
        ("2501.00003", "e2"): Label("2501.00003", "e2", Source.MANUAL, Status.MATCHED, "2101.00002", "rev", "ok"),
        ("2501.00003", "e3"): Label("2501.00003", "e3", Source.MANUAL, Status.MATCHED, "2101.00003", "rev", "ok"),
        ("2501.00003", "e4"): Label("2501.00003", "e4", Source.MANUAL, Status.NO_MATCH, None, "rev", "none"),
        ("2501.00003", "e5"): Label("2501.00003", "e5", Source.MANUAL, Status.UNRESOLVED, None, "rev", "empty"),
        # valid auto
        ("2501.00004", "e1"): Label("2501.00004", "e1", Source.AUTO, Status.MATCHED, "2101.00001", "rule", "ok", "v1"),
        ("2501.00004", "e2"): Label("2501.00004", "e2", Source.AUTO, Status.MATCHED, "2101.00002", "rule", "ok", "v1"),
        ("2501.00004", "e3"): Label("2501.00004", "e3", Source.AUTO, Status.MATCHED, "2101.00003", "rule", "ok", "v1"),
        ("2501.00004", "e4"): Label("2501.00004", "e4", Source.AUTO, Status.HEURISTIC_NO_MATCH, None, "rule", "none", "v1"),
        ("2501.00004", "e5"): Label("2501.00004", "e5", Source.AUTO, Status.UNRESOLVED, None, "rule", "empty", "v1"),
    }
    return [train_m, train_a], [valid_m, valid_a], labels


def test_features_order_groups_and_baseline_parity() -> None:
    expected = (
        "title_exact",
        "title_jaccard",
        "title_ratio",
        "author_jaccard",
        "year_exact",
        "year_near",
        "title_missing",
        "authors_missing",
        "year_missing",
        "arxiv_id_in_entry",
        "title_token_set",
        "first_author_match",
        "title_ratio_gap",
        "title_ratio_rank",
    )
    assert FEATURES == expected
    grouped = [f for feats in FEATURE_GROUPS.values() for f in feats]
    assert set(grouped) == set(FEATURES)
    assert len(grouped) == len(FEATURES)

    entry = _entry(
        title=r"\textbf{Định lý: Étude} on Graphs",
        authors=["John Smith", "Van der Berg"],
        year=2021,
        doi="10.48550/arXiv.2101.00001",
    )
    refs = [
        _ref("2101.00001", "Định lý: Étude on Graphs", ["J. Smith", "A. Berg"], "2020-05-01"),
        _ref("2101.00002", "Graphs Study", ["A. Jones"], "2018-01-01"),
    ]
    mat = entry_features(entry, refs)
    assert mat.shape == (2, len(FEATURES))
    assert mat.dtype == np.float64

    # Frozen results from the retired nine-feature implementation.
    expected_baseline = [
        [1., 1., 1., 1., 0., 1., 0., 0., 0.],
        [0., 1 / 6, 12 / 35, 0., 0., 0., 0., 0., 0.],
    ]
    for idx, expected_row in enumerate(expected_baseline):
        assert mat[idx, :9].tolist() == pytest.approx(expected_row)

    # Row 0: arXiv ID matched via DOI, exact token set, first author match
    idx_id = FEATURES.index("arxiv_id_in_entry")
    idx_tset = FEATURES.index("title_token_set")
    idx_ratio = FEATURES.index("title_ratio")
    idx_first = FEATURES.index("first_author_match")
    assert mat[0, idx_id] == 1.0
    assert mat[1, idx_id] == 0.0
    assert mat[0, idx_tset] == pytest.approx(1.0)
    assert mat[0, idx_first] == 1.0
    assert mat[1, idx_first] == 0.0

    # Truncated/reordered title yields title_token_set == 1.0 even when title_ratio < 1.0
    trunc_entry = _entry(title="Graphs Study")
    trunc_mat = entry_features(trunc_entry, [_ref("2101.00003", "A Comprehensive Study on Graphs")])
    assert trunc_mat[0, idx_tset] == pytest.approx(1.0)
    assert trunc_mat[0, idx_ratio] < 0.8

    # Empty references -> (0, 14)
    empty = entry_features(entry, [])
    assert empty.shape == (0, len(FEATURES))


def test_features_missing_fields_and_invariance() -> None:
    entry = _entry(ckey="orig_key", arxiv_id="2501.00001", title="", authors=None, year=None)
    refs = [_ref("2101.00001", "", [], "")]
    mat = entry_features(entry, refs)
    row = dict(zip(FEATURES, mat[0]))
    assert row["title_missing"] == 1.0
    assert row["authors_missing"] == 1.0
    assert row["year_missing"] == 1.0
    assert row["title_exact"] == 0.0
    assert row["title_ratio"] == 0.0
    assert row["title_token_set"] == 0.0
    assert row["first_author_match"] == 0.0
    assert row["arxiv_id_in_entry"] == 0.0

    # Changing citation_key / arxiv_id does not change any feature
    entry_a = _entry(ckey="key_a", arxiv_id="2501.00001", title="Neural Nets", authors="Alice Smith and Bob Jones", year=2022, journal="arXiv:2101.00001")
    entry_b = _entry(ckey="completely_different", arxiv_id="2599.99999", title="Neural Nets", authors="Alice Smith and Bob Jones", year=2022, journal="arXiv:2101.00001")
    refs2 = [_ref("2101.00001", "Neural Nets", ["Smith, Alice"], "2022-01-01"), _ref("2101.00002", "Other", ["Z. Lee"], "2019")]
    np.testing.assert_allclose(entry_features(entry_a, refs2), entry_features(entry_b, refs2))


def test_features_listwise_gap_and_rank_ties() -> None:
    entry = _entry(title="Graph Neural Networks")
    idx_gap = FEATURES.index("title_ratio_gap")
    idx_rank = FEATURES.index("title_ratio_rank")
    idx_ratio = FEATURES.index("title_ratio")

    # Single candidate: gap = 0, rank = 1
    single = entry_features(entry, [_ref("2101.00001", "Graph Neural Networks")])
    assert single[0, idx_gap] == 0.0
    assert single[0, idx_rank] == 1.0

    # Tied top candidates share rank 1 (1/1 = 1.0), third gets rank 3 (1/3)
    refs = [
        _ref("2101.00001", "Graph Neural Networks"),
        _ref("2101.00002", "Graph Neural Networks"),
        _ref("2101.00003", "Unrelated Paper"),
    ]
    mat = entry_features(entry, refs)
    assert mat[0, idx_gap] == pytest.approx(0.0)
    assert mat[1, idx_gap] == pytest.approx(0.0)
    assert mat[2, idx_gap] == pytest.approx(mat[2, idx_ratio] - mat[0, idx_ratio])
    assert mat[0, idx_rank] == pytest.approx(1.0)
    assert mat[1, idx_rank] == pytest.approx(1.0)
    assert mat[2, idx_rank] == pytest.approx(1.0 / 3.0)

    # Unique winner has strictly positive gap
    refs_unique = [
        _ref("2101.00001", "Graph Neural Networks"),
        _ref("2101.00002", "Graph Neural"),
    ]
    mat_u = entry_features(entry, refs_unique)
    assert mat_u[0, idx_gap] > 0.0
    assert mat_u[1, idx_gap] == pytest.approx(-mat_u[0, idx_gap])
    assert mat_u[0, idx_rank] == pytest.approx(1.0)
    assert mat_u[1, idx_rank] == pytest.approx(0.5)


def test_training_rows_d5_filtering() -> None:
    train, _, labels = _synthetic_publications()
    X, y = training_rows(train, labels)
    # train_m contributes e1, e2, e3 (matched) + e4 (no_match); e5 (unresolved) skipped -> 4 * 6 = 24
    # train_a contributes e1, e2, e3 (matched); e4 (heuristic_no_match) & e5 (unresolved) skipped -> 3 * 6 = 18
    assert X.shape == (42, len(FEATURES))
    assert y.shape == (42,)
    assert int(y.sum()) == 6  # 3 manual matched + 3 auto matched
    # e4 rows in train_m (rows 18..24) are all-negative
    assert int(y[18:24].sum()) == 0


def test_rank_tie_break_and_padding() -> None:
    ranked = rank([0.5, 0.9, 0.9, 0.2], ["2101.0004", "2101.0002", "2101.0001", "2101.0003"], k=5)
    assert ranked == ["2101.0001", "2101.0002", "2101.0004", "2101.0003", None]
    assert rank([], [], k=5) == [None, None, None, None, None]


def test_select_model_valid_only_determinism_and_ablation() -> None:
    train, valid, labels = _synthetic_publications()

    with pytest.raises(ValueError, match="overlap"):
        select_model(train, [train[0]], labels, default_grid(), seed=42)

    grid = [
        ModelSpec("title_baseline"),
        ModelSpec("logreg", {"C": 0.1}),
        ModelSpec("logreg", {"C": 1.0}),
        ModelSpec("hgb", {"max_iter": 20, "learning_rate": 0.1, "max_leaf_nodes": 15}),
    ]
    sel1 = select_model(train, valid, labels, grid, seed=42)
    sel2 = select_model(train, valid, labels, grid, seed=42)
    assert len(sel1.table) == len(grid)
    assert sel1.best == sel2.best
    assert predict(sel1.ranker, valid) == predict(sel2.ranker, valid)

    # Tie-break on valid MRR chooses earlier spec in grid
    tie_grid = [
        ModelSpec("title_baseline"),
        ModelSpec("logreg", {"C": 0.1}),
        ModelSpec("logreg", {"C": 1.0}),
    ]
    tie_sel = select_model(train, valid, labels, tie_grid, seed=42)
    top_mrr = max(row["valid_mrr_at_5"] for row in tie_sel.table)
    first_best = next(spec for spec, row in zip(tie_grid, tie_sel.table) if row["valid_mrr_at_5"] == top_mrr)
    assert tie_sel.best == first_best

    # default_grid has 1 title_baseline + 4 logreg + 4 hgb specs, simpler first
    full_grid = default_grid()
    assert len(full_grid) == 9
    assert [s.kind for s in full_grid] == ["title_baseline"] + ["logreg"] * 4 + ["hgb"] * 4

    # predict emits every entry even when a publication has no references
    no_ref_pub = Publication("2501.00099", "m1", (_entry("only", "Title", arxiv_id="2501.00099"),), ())
    preds = predict(sel1.ranker, [no_ref_pub])
    assert preds == {("2501.00099", "only"): [None, None, None, None, None]}

    abl = ablation(train, valid, labels, ModelSpec("logreg", {"C": 1.0}), seed=42)
    assert [row["group"] for row in abl] == list(FEATURE_GROUPS.keys())


def test_save_and_load_model_round_trip(tmp_path) -> None:
    train, valid, labels = _synthetic_publications()
    X_train, y_train = training_rows(train, labels)
    spec = ModelSpec("logreg", {"C": 0.1})
    ranker = Ranker(spec, seed=123).fit(X_train, y_train)

    save_dir = tmp_path / "artifacts"
    save_model(ranker, spec, save_dir, seed=123, extra={"note": "synthetic"})

    cfg = json.loads((save_dir / "model_config.json").read_text(encoding="utf-8"))
    assert cfg["schema"] == MODEL_CONFIG_SCHEMA
    assert cfg["top_k"] == 5
    assert cfg["seed"] == 123
    assert cfg["features"] == list(FEATURES)
    assert cfg["extra"] == {"note": "synthetic"}

    loaded_ranker = joblib.load(save_dir / "model.joblib")
    assert predict(loaded_ranker, valid) == predict(ranker, valid)

    loaded_spec, loaded_seed = load_model_spec(save_dir)
    assert loaded_spec == spec
    assert loaded_seed == 123
    assert load_model_spec(save_dir / "model_config.json") == (spec, 123)

    retrained = Ranker(loaded_spec, seed=loaded_seed).fit(X_train, y_train)
    assert predict(retrained, valid) == predict(ranker, valid)
