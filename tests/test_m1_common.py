"""Kiểm tra hash nhiều khối, định dạng UTC và các điểm gọi tương thích."""

import hashlib
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.m1 import common
from src.m1.archive.backup import CohortArchiveMixin
from src.m1.arxiv.kaggle import snapshot as kaggle_candidates
from src.m1.phases import checkpoint
from src.m1.runtime import batch, benchmark, sessions
from src.m1.storage import contract
from src.m1.tables import projection


@pytest.mark.parametrize("chunk_size", [7, 65536, 1024 * 1024])
@pytest.mark.parametrize("size", [0, 2 * 1024 * 1024 + 17])
def test_file_sha256_matches_hashlib(tmp_path: Path, chunk_size: int, size: int):
    data = (bytes(range(256)) * ((size + 255) // 256))[:size]
    path = tmp_path / "payload.bin"
    path.write_bytes(data)
    expected = hashlib.sha256(data).hexdigest()
    assert common.file_sha256(path, chunk_size) == expected
    assert common.file_sha256(str(path), chunk_size) == expected
    for helper in (kaggle_candidates.file_sha256, projection.file_sha256,
                   checkpoint._sha256_file, CohortArchiveMixin._compute_sha256):
        assert helper(path) == expected


def test_file_sha256_preserves_missing_file_error(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        common.file_sha256(tmp_path / "missing")


@pytest.mark.parametrize("microsecond", [0, 123456])
def test_utc_formats_remain_distinct(monkeypatch, microsecond: int):
    moment = datetime(2026, 12, 3, 1, 2, 3, microsecond, tzinfo=timezone.utc)

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is timezone.utc
            return moment

    for module in (common, contract, benchmark):
        monkeypatch.setattr(module, "datetime", FrozenDateTime)
    expected = moment.isoformat()
    assert common.utc_now_iso() == expected
    assert batch._now() == sessions._now() == expected
    assert batch._now is sessions._now is common.utc_now_iso
    assert contract._now() == expected.replace("+00:00", "Z")
    assert benchmark._utc_now() == "2026-12-03T01:02:03Z"
    assert datetime.fromisoformat(expected).utcoffset().total_seconds() == 0


def test_log_progress_forwards_all_args_and_honors_print_patch(monkeypatch):
    import builtins
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    common.log_progress("a", "b", sep="|", end="!\n", file=buf, flush=True)
    assert buf.getvalue() == "a|b!\n"

    captured_stdout = io.StringIO()
    with redirect_stdout(captured_stdout):
        common.log_progress("tien-do", 42)
    assert captured_stdout.getvalue() == "tien-do 42\n"

    calls = []
    monkeypatch.setattr(builtins, "print", lambda *a, **kw: calls.append((a, kw)))
    common.log_progress("x", 1, sep=":", end="", flush=True, file=buf)
    assert calls == [(("x", 1), {"sep": ":", "end": "", "flush": True, "file": buf})]
