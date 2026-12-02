"""Giữ ranh giới phiên S2 khi bỏ các đường chạy cũ, hoàn toàn ngoại tuyến."""
from types import SimpleNamespace

import pytest

from src import semantic_scholar
from src.m1_phase_modules import s2_phase
from src.m1_phase_modules.common import M1PhaseError


def test_missing_session_scope_fails_before_checkpoint_or_secret_access(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Không được ghi checkpoint hoặc đọc key ngoài request scope")

    monkeypatch.setattr(s2_phase, "_cohort_s2_paths", forbidden)
    monkeypatch.setattr(semantic_scholar, "_key_from_environment", forbidden)
    token = s2_phase._REQUEST_SCOPE.set(None)
    try:
        with pytest.raises(M1PhaseError, match="request scope"):
            s2_phase._process_s2_cohort(
                SimpleNamespace(), {}, 151, tmp_path, "offline-key", None, "fixture",
            )
    finally:
        s2_phase._REQUEST_SCOPE.reset(token)
    assert list(tmp_path.iterdir()) == []


def test_default_limiter_keeps_pacing_without_implicit_window(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(semantic_scholar.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(semantic_scholar.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    limiter = semantic_scholar.RateLimiter()
    for _ in range(120):
        with limiter.request_slot():
            pass
    assert now[0] == 119.0
    assert limiter.max_requests_per_window is None
    assert not limiter._request_timestamps
    assert semantic_scholar.DEFAULT_LIMITER.max_requests_per_window is None


def test_session_scope_restores_outer_limiter_after_exception():
    outer = (object(), "outer")
    token = s2_phase._REQUEST_SCOPE.set(outer)
    try:
        with pytest.raises(RuntimeError, match="fixture"):
            with s2_phase._s2_request_scope("batch_m1"):
                limiter, strategy = s2_phase._REQUEST_SCOPE.get()
                assert strategy == "batch_m1"
                assert limiter.max_requests_per_window is None
                raise RuntimeError("fixture")
        assert s2_phase._REQUEST_SCOPE.get() is outer
    finally:
        s2_phase._REQUEST_SCOPE.reset(token)
