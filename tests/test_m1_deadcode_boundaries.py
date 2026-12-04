"""Giữ ranh giới phiên S2 khi bỏ các đường chạy cũ, hoàn toàn ngoại tuyến."""
from types import SimpleNamespace

import pytest

from src.m1.config import S2Settings
from src.m1.s2 import client as semantic_scholar
from src.m1.phases import s2 as s2_phase
from src.m1.phases.common import M1PhaseError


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
            with s2_phase._s2_request_scope(S2Settings(min_interval_seconds=2.0)):
                limiter, settings = s2_phase._REQUEST_SCOPE.get()
                assert settings.reference_strategy == "batch_m1"
                assert s2_phase._scope_settings() is settings
                assert limiter.max_requests_per_window is None
                raise RuntimeError("fixture")
        assert s2_phase._REQUEST_SCOPE.get() is outer
    finally:
        s2_phase._REQUEST_SCOPE.reset(token)


def test_arxiv_runtime_has_no_semantic_scholar_path():
    """S2 chỉ chạy ở pha S2: lớp runtime arXiv không import hay nhận cấu hình S2."""
    import ast
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "src/m1/runtime"
    for name in ("paper_pipeline.py", "batch.py", "measured_run.py", "cohort_runner.py"):
        tree = ast.parse((root / name).read_text(encoding="utf-8"))
        imported = {alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                    for alias in node.names}
        assert not imported & {"semantic_scholar", "s2_integration", "s2_batch"}, name
        arguments = {arg.arg for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
                     for arg in node.args.args + node.args.kwonlyargs}
        assert "s2_config" not in arguments, name


def test_no_direct_print_calls_in_m1_outside_log_progress():
    """Mọi log tiến độ trong `src/m1/` phải đi qua `src.m1.common.log_progress`."""
    import ast
    from pathlib import Path

    m1_root = Path(__file__).resolve().parents[1] / "src/m1"
    common_path = (m1_root / "common.py").resolve()
    violations = []
    common_print_calls = 0

    for path in sorted(m1_root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        allowed_node = None
        if path.resolve() == common_path:
            for item in tree.body:
                if isinstance(item, ast.FunctionDef) and item.name == "log_progress":
                    allowed_node = item
                    break
        allowed_ids = {id(n) for n in ast.walk(allowed_node)} if allowed_node is not None else set()

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            is_print = (
                (isinstance(node.func, ast.Name) and node.func.id == "print")
                or (isinstance(node.func, ast.Attribute) and node.func.attr == "print")
            )
            if not is_print:
                continue
            if id(node) in allowed_ids:
                common_print_calls += 1
            else:
                violations.append(f"{path.relative_to(m1_root)}:{node.lineno}")

    assert violations == [], f"Phát hiện lời gọi print() trực tiếp ngoài common.log_progress: {violations}"
    assert common_print_calls == 1
