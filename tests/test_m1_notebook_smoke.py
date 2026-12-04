"""Smoke test ngoại tuyến thực thi trực tiếp các ô code của notebook M1.

Mục tiêu: phát hiện lỗi trong chính mã ô của
``notebooks/m1_pipeline_thu_thap_va_kiem_toan.ipynb`` (tên biến, thứ tự ô,
tham số truyền sai, import hỏng, bố cục Drive) mà không gọi mạng thật và
không sửa notebook hay mã nguồn ``src/``.

Chạy đủ 1 cohort thật (``COHORT_LIMIT = 1``, 100 ID của thành viên ``24120260``)
với 3 bài tồn tại và 97 ID Atom rỗng; không cần thu nhỏ phạm vi chọn vì thời
gian chạy thực tế chỉ vài giây (mục tiêu < 60 giây).
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib
import importlib.util
import io
import json
import os
from pathlib import Path
import platform
import re
import socket
import subprocess
import sys
import tempfile
import time
from types import ModuleType, SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from tests.test_pipeline import BIB, TEX, Response, archive, atom
from tests.test_s2_batch_optimization import batch_paper
from tests.test_semantic_scholar import Response as S2Response

REPO_ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK_PATH = REPO_ROOT / "notebooks" / "m1_pipeline_thu_thap_va_kiem_toan.ipynb"
MEMBER = "24120260"
FOUND_IDS = ("2501.02642", "2501.02643", "2501.02644")
REQUIRED_SECRET_NAMES = ("KAGGLE_API_TOKEN", "SEMANTIC_SCHOLAR_API_KEY")
EXPECTED_DRIVE_TOP_LEVEL = {
    "00_inputs",
    "01_archives",
    "02_bbl_artifacts",
    "03_sessions",
    "04_arxiv_batches",
    "05_checkpoints",
    "06_validation",
    "07_tables",
    ".locks",
    "README.md",
}


def _load_code_cells() -> list[str]:
    notebook = json.loads(NOTEBOOK_PATH.read_text(encoding="utf-8"))
    return [
        "".join(cell["source"])
        for cell in notebook["cells"]
        if cell.get("cell_type") == "code"
    ]


def _extract_pinned_sha(cell1_source: str) -> str:
    match = re.search(r'M1_RUNTIME_COMMIT\s*=\s*"([0-9a-f]{40})"', cell1_source)
    assert match is not None, "Không tìm thấy M1_RUNTIME_COMMIT 40 ký tự trong Ô 1"
    return match.group(1)


def _rewrite_cell1_for_smoke(
    cell1_source: str,
    *,
    tmp_path: Path,
    mssv: str = MEMBER,
    cohort_limit: int = 1,
) -> str:
    """Chuyển cấu hình người dùng và đường dẫn /content trong bộ nhớ sang tmp_path."""
    replacements = [
        ('MSSV = ""', f'MSSV = "{mssv}"'),
        ("COHORT_LIMIT = None", f"COHORT_LIMIT = {cohort_limit}"),
        (
            "/content/drive/MyDrive/",
            f"{(tmp_path / 'content' / 'drive' / 'MyDrive').as_posix()}/",
        ),
        (
            "/content/m1-pipeline-optimization-",
            f"{(tmp_path / 'content' / 'm1-pipeline-optimization-').as_posix()}",
        ),
        (
            "/content/Arxiv-Project-Group10",
            REPO_ROOT.as_posix(),
        ),
    ]
    rewritten = cell1_source
    for old, new in replacements:
        assert old in rewritten, f"Ô 1 không còn đoạn cấu hình mong đợi: {old!r}"
        rewritten = rewritten.replace(old, new)
    return rewritten


def _make_fake_colab_modules(
    mounted_paths: list[str],
    requested_secrets: list[str],
) -> dict[str, ModuleType]:
    google_mod = ModuleType("google")
    colab_mod = ModuleType("google.colab")
    drive_mod = ModuleType("google.colab.drive")
    userdata_mod = ModuleType("google.colab.userdata")

    def mount(path: str) -> None:
        mounted_paths.append(path)

    def get(name: str) -> str | None:
        requested_secrets.append(name)
        return "offline-fixture" if name in REQUIRED_SECRET_NAMES else None

    drive_mod.mount = mount
    userdata_mod.get = get
    colab_mod.drive = drive_mod
    colab_mod.userdata = userdata_mod
    google_mod.colab = colab_mod
    return {
        "google": google_mod,
        "google.colab": colab_mod,
        "google.colab.drive": drive_mod,
        "google.colab.userdata": userdata_mod,
    }


def _make_pyarrow_pandas_stub() -> ModuleType:
    """Stub tối giản cho pandas dựa trên pyarrow.parquet thật khi môi trường CI không cài pandas."""
    pandas_mod = ModuleType("pandas")

    class _FakeColumns(list):
        def tolist(self) -> list[str]:
            return list(self)

    class _FakeSeries:
        def __init__(self, data: dict[str, int], name: str | None = None):
            self.data = data
            self.name = name

        def rename(self, name: str) -> "_FakeSeries":
            return _FakeSeries(self.data, name=name)

        def to_frame(self) -> dict[str, dict[str, int]]:
            return {self.name or "value": dict(self.data)}

    class _FakeDataFrame:
        def __init__(self, table):
            self._table = table
            self.shape = (table.num_rows, table.num_columns)
            self.columns = _FakeColumns(table.column_names)

        def head(self, count: int = 5) -> "_FakeDataFrame":
            return _FakeDataFrame(self._table.slice(0, count))

        def isna(self) -> "_FakeMissing":
            return _FakeMissing(self._table)

    class _FakeMissing:
        def __init__(self, table):
            self._table = table

        def sum(self) -> _FakeSeries:
            return _FakeSeries(
                {name: self._table.column(name).null_count for name in self._table.column_names}
            )

    def read_parquet(path: str | Path) -> _FakeDataFrame:
        return _FakeDataFrame(pq.read_table(path))

    pandas_mod.read_parquet = read_parquet
    return pandas_mod


def _seed_fake_kaggle_snapshot(drive_root: Path) -> Path:
    cache = drive_root.parent / "shared" / "kaggle_snapshot"
    cache.mkdir(parents=True, exist_ok=True)
    rows = [
        {
            "id": aid,
            "authors_parsed": [["Author", "Smoke", ""]],
            "journal-ref": "Journal of Offline Smoke 1 (2025)",
            "versions": [
                {"version": "v1", "created": "2025-02-12"},
                *([{"version": "v2", "created": "2025-02-13"}] if aid == FOUND_IDS[0] else []),
            ],
        }
        for aid in FOUND_IDS
    ]
    snapshot = cache / "arxiv-metadata-oai-snapshot.json"
    snapshot.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    (cache / "snapshot.manifest.json").write_text(
        json.dumps(
            {
                "sha256": hashlib.sha256(snapshot.read_bytes()).hexdigest(),
                "downloaded_at": "2026-12-01T00:00:00Z",
                "provider_updated_at": None,
            }
        ),
        encoding="utf-8",
    )
    return cache


def _build_fake_arxiv_opener():
    def arxiv_open(request, timeout):
        url = request.full_url
        parsed = urlsplit(url)
        if "/api/query" in parsed.path:
            ids = parse_qs(parsed.query)["id_list"][0].split(",")
            entries = []
            for identifier in ids:
                aid = identifier.split("v")[0]
                if aid in FOUND_IDS:
                    version = (
                        int(identifier.split("v")[1])
                        if "v" in identifier
                        else (2 if aid == FOUND_IDS[0] else 1)
                    )
                    raw = atom(aid, version).decode("utf-8")
                    entries.append(raw[raw.index("<entry>") : raw.index("</entry>") + 8])
            feed = (
                '<feed xmlns="http://www.w3.org/2005/Atom" '
                'xmlns:arxiv="http://arxiv.org/schemas/atom" '
                'xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">'
                f"<opensearch:totalResults>{len(entries)}</opensearch:totalResults>"
                + "".join(entries)
                + "</feed>"
            )
            return Response(feed.encode("utf-8"), "application/atom+xml")

        target = parsed.path.rsplit("/", 1)[-1]
        aid = target.split("v")[0]
        assert "/src/" in parsed.path and aid in FOUND_IDS, f"URL arXiv ngoài phạm vi: {url}"
        entries = {"main.tex": TEX, "refs.bib": BIB, "image.png": b"PNG"}
        if aid == FOUND_IDS[0]:
            # Có cả .bib và .bbl để kích hoạt luồng đưa BBL sang 02_bbl_artifacts/.
            entries["paper.bbl"] = b"\\begin{thebibliography}{1}\\bibitem{x} X.\\end{thebibliography}"
        return Response(archive(entries))

    return arxiv_open


def _build_fake_s2_opener():
    def s2_open(request, timeout):
        url = request.full_url
        if request.data:
            ids = [aid.removeprefix("ARXIV:") for aid in json.loads(request.data)["ids"]]
            rows = [batch_paper(aid) if aid in FOUND_IDS else None for aid in ids]
            return S2Response(rows)
        raise HTTPError(url, 404, "offline smoke not found", {}, io.BytesIO())

    return s2_open


def test_m1_notebook_executes_all_cells_offline_in_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Thực thi tuần tự cả 4 ô code notebook M1 ngoại tuyến và xác minh hợp đồng đầu ra."""
    code_cells = _load_code_cells()
    assert len(code_cells) == 4
    pinned_sha = _extract_pinned_sha(code_cells[0])

    # Cô lập hoàn toàn thư mục tạm và biến môi trường Colab CPU.
    smoke_tmp = tmp_path / "tmp"
    smoke_tmp.mkdir()
    monkeypatch.setenv("COLAB_RELEASE_TAG", "release-colab-smoke")
    monkeypatch.setenv("COLAB_GPU", "0")
    monkeypatch.delenv("COLAB_TPU_ADDR", raising=False)
    monkeypatch.setenv("TMPDIR", str(smoke_tmp))
    monkeypatch.setenv("TEMP", str(smoke_tmp))
    monkeypatch.setenv("TMP", str(smoke_tmp))
    monkeypatch.setattr(tempfile, "tempdir", str(smoke_tmp))

    original_cwd = Path.cwd()
    original_sys_path = list(sys.path)
    saved_src_modules = {
        name: mod for name, mod in sys.modules.items() if name == "src" or name.startswith("src.")
    }
    saved_extra_modules = {
        name: sys.modules.get(name)
        for name in ("google", "google.colab", "google.colab.drive", "google.colab.userdata", "pandas")
    }

    mounted_paths: list[str] = []
    requested_secrets: list[str] = []
    subprocess_calls: list[list[str]] = []
    displayed: list[object] = []
    phase_calls: list[tuple[str, tuple, dict]] = []
    elapsed = [1000.0]

    def fake_sleep(seconds: float) -> None:
        elapsed[0] += max(0.0, float(seconds))

    def forbidden_network(*args, **kwargs):
        raise AssertionError("Smoke test notebook cấm kết nối mạng thật")

    def fake_subprocess_run(command, *args, **kwargs):
        cmd = [str(part) for part in command]
        subprocess_calls.append(cmd)
        allowed = (
            cmd[:2] == ["git", "clone"],
            cmd == ["git", "fetch", "origin"],
            cmd == ["git", "checkout", "--detach", pinned_sha],
            cmd == [sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"],
        )
        assert any(allowed), f"Lệnh subprocess ngoài dự kiến từ notebook: {cmd}"
        return subprocess.CompletedProcess(cmd, 0)

    def fake_check_output(command, *args, **kwargs):
        cmd = [str(part) for part in command]
        if cmd == ["git", "rev-parse", "HEAD"]:
            value = pinned_sha + "\n"
        elif cmd == ["git", "status", "--porcelain", "--untracked-files=normal"]:
            value = ""
        else:
            raise AssertionError(f"Lệnh subprocess.check_output ngoài dự kiến: {cmd}")
        return value if kwargs.get("text") else value.encode("utf-8")

    # Lưu danh sách mục cấp một của repo để khẳng định notebook không ghi gì ra repo.
    repo_entries_before = {p.name for p in REPO_ROOT.iterdir()}

    try:
        # Xóa src.* khỏi sys.modules để kiểm đúng điều kiện "kernel sạch" ở Ô 1.
        for name in list(saved_src_modules):
            sys.modules.pop(name, None)

        sys.modules.update(_make_fake_colab_modules(mounted_paths, requested_secrets))
        if importlib.util.find_spec("pandas") is None:
            # Kích hoạt cache nội bộ của pyarrow trước khi gắn stub pandas để pyarrow không coi stub là pandas thật.
            pa.array([1])
            sys.modules["pandas"] = _make_pyarrow_pandas_stub()

        with contextlib.ExitStack() as smoke_patches:
            for context in (
                patch.object(socket, "create_connection", forbidden_network),
                patch.object(socket.socket, "connect", forbidden_network),
                patch.object(socket.socket, "connect_ex", forbidden_network),
                patch.object(socket, "getaddrinfo", forbidden_network),
                patch.object(subprocess, "run", fake_subprocess_run),
                patch.object(subprocess, "check_output", fake_check_output),
                patch.object(subprocess, "Popen", forbidden_network),
                patch.object(platform, "platform", lambda: "smoke-linux"),
                patch.object(time, "monotonic", lambda: elapsed[0]),
                patch.object(time, "perf_counter", lambda: elapsed[0]),
                patch.object(time, "sleep", fake_sleep),
            ):
                smoke_patches.enter_context(context)
            ns: dict[str, object] = {"display": displayed.append}

            # Ô 1: Cấu hình Colab, kiểm SHA ghim, nạp M1Config và SELECTION.
            cell1 = _rewrite_cell1_for_smoke(code_cells[0], tmp_path=tmp_path)
            exec(compile(cell1, "cell-1-m1-config", "exec"), ns)

            drive_root = ns["DRIVE_ROOT"]
            local_root = ns["LOCAL_ROOT"]
            assert isinstance(drive_root, Path) and drive_root.resolve().is_relative_to(tmp_path.resolve())
            assert isinstance(local_root, Path) and local_root.resolve().is_relative_to(tmp_path.resolve())
            assert mounted_paths == ["/content/drive"]
            assert os.environ.get("M1_RUNTIME_COMMIT") == pinned_sha
            assert str(REPO_ROOT) in sys.path
            assert ["git", "fetch", "origin"] in subprocess_calls
            assert ["git", "checkout", "--detach", pinned_sha] in subprocess_calls
            assert [sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"] in subprocess_calls
            assert ns["COHORT_LIMIT"] == 1
            assert ns["MSSV"] == MEMBER
            assert ns["SELECTION"]["expected_count"] == 100

            # Chuẩn bị snapshot Kaggle giả trong tmp_path và nối HTTP giả cho arXiv/S2.
            _seed_fake_kaggle_snapshot(drive_root)
            arxiv_client = importlib.import_module("src.m1.arxiv.client")
            s2_client = importlib.import_module("src.m1.s2.client")
            workflow = importlib.import_module("src.m1_workflow")

            def _wrap_phase(stage_name: str, func):
                def _wrapped(*args, **kwargs):
                    phase_calls.append((stage_name, args, dict(kwargs)))
                    return func(*args, **kwargs)

                return _wrapped

            with contextlib.ExitStack() as phase_patches:
                for context in (
                    patch.object(arxiv_client, "_opener", SimpleNamespace(open=_build_fake_arxiv_opener())),
                    patch.object(arxiv_client, "_next_request_at", 0.0),
                    patch.object(s2_client, "_opener", SimpleNamespace(open=_build_fake_s2_opener())),
                    patch.object(s2_client, "DEFAULT_LIMITER", s2_client.RateLimiter()),
                    patch.object(
                        workflow,
                        "run_m1_arxiv_member",
                        _wrap_phase("arxiv", workflow.run_m1_arxiv_member),
                    ),
                    patch.object(
                        workflow,
                        "run_m1_s2_member",
                        _wrap_phase("s2", workflow.run_m1_s2_member),
                    ),
                    patch.object(
                        workflow,
                        "run_m1_validation_member",
                        _wrap_phase("validation", workflow.run_m1_validation_member),
                    ),
                    patch.object(
                        workflow,
                        "run_m1_normalization_member",
                        _wrap_phase("normalization", workflow.run_m1_normalization_member),
                    ),
                ):
                    phase_patches.enter_context(context)
                # Ô 2 → Ô 3 → Ô 4 chạy đúng thứ tự trong cùng namespace.
                for idx, cell_source in enumerate(code_cells[1:], start=2):
                    exec(compile(cell_source, f"cell-{idx}-m1", "exec"), ns)

            # 1. Xác minh thứ tự pha và cấu hình M1Config thống nhất.
            assert [name for name, _, _ in phase_calls] == [
                "arxiv",
                "s2",
                "validation",
                "normalization",
            ]
            m1_config = ns["M1_CONFIG"]
            for stage_name, args, kwargs in phase_calls:
                assert args == (MEMBER,)
                assert kwargs["drive_root"] == drive_root
                assert kwargs["local_root"] == local_root
                assert kwargs["cohort_limit"] == 1
                if stage_name in ("arxiv", "s2", "validation"):
                    assert kwargs["config"] is m1_config

            # 2. Xác minh secret được xóa khỏi namespace sau các ô thu thập.
            assert ns["KAGGLE_API_TOKEN"] is None
            assert ns["S2_API_KEY"] is None
            assert set(requested_secrets) == {"KAGGLE_API_TOKEN", "SEMANTIC_SCHOLAR_API_KEY"}

            # 3. Xác minh kết quả từng pha và phần hiển thị bảng ở Ô 4.
            arxiv_result = ns["ARXIV_RESULT"]
            s2_result = ns["S2_RESULT"]
            validation_result = ns["VALIDATION_RESULT"]
            working_result = ns["WORKING_RESULT"]
            assert arxiv_result["stopped"] is False
            assert arxiv_result["expected_id_count"] == 100
            assert s2_result["stopped"] is False
            assert s2_result["metadata_complete"] == 100
            assert s2_result["references_complete"] == 100
            assert validation_result["status"] == "completed"
            assert validation_result["issues"] == []
            assert working_result["is_working_data"] is True
            assert working_result["papers_count"] == len(FOUND_IDS)
            assert working_result["references_count"] == len(FOUND_IDS)
            assert len(displayed) == 2

            # 4. Xác minh bố cục Drive đúng chuẩn src/m1/storage/layout.py (00_inputs…07_tables).
            layout_mod = importlib.import_module("src.m1.storage.layout")
            layout = layout_mod.DriveLayout(drive_root)
            actual_top_level = {entry.name for entry in layout.root.iterdir()}
            assert actual_top_level == EXPECTED_DRIVE_TOP_LEVEL
            assert layout.readme.is_file()
            for directory in (
                layout.inputs,
                layout.archives,
                layout.bbl_artifacts,
                layout.sessions,
                layout.arxiv_batches,
                layout.checkpoints,
                layout.validation,
                layout.tables,
            ):
                assert directory.is_dir(), f"Thiếu thư mục bố cục Drive: {directory}"

            # 5. Xác minh xuất xứ Colab CPU và SHA ghim trong session.json.
            session_files = sorted(layout.sessions.glob("*/session.json"))
            assert len(session_files) >= 3
            for session_file in session_files:
                envelope = json.loads(session_file.read_text(encoding="utf-8"))
                assert envelope["runtime_commit"] == pinned_sha
                assert envelope["environment"]["is_colab"] is True
                assert envelope["environment"]["accelerator"] == "cpu"

            # 6. Xác minh mọi đường dẫn đầu ra nằm trong tmp_path và repo không có tệp mới.
            output_dir = Path(working_result["output_dir"]).resolve()
            report_path = Path(validation_result["report_path"]).resolve()
            assert output_dir.is_relative_to(tmp_path.resolve())
            assert report_path.is_relative_to(tmp_path.resolve())
            assert (output_dir / "papers.parquet").is_file()
            assert (output_dir / "references.parquet").is_file()
            assert {p.name for p in REPO_ROOT.iterdir()} == repo_entries_before
    finally:
        os.chdir(original_cwd)
        sys.path[:] = original_sys_path
        for name in list(sys.modules):
            if name == "src" or name.startswith("src."):
                sys.modules.pop(name, None)
        sys.modules.update(saved_src_modules)
        for name, previous in saved_extra_modules.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous


def test_m1_notebook_cell1_guards_reject_invalid_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Ô 1 phải dừng ngay khi kernel đã nạp src, bật GPU hoặc thiếu MSSV."""
    cell1_raw = _load_code_cells()[0]

    # 1. Kernel đã nạp src -> RuntimeError.
    with pytest.raises(RuntimeError, match="Kernel đã nạp src"):
        exec(compile(cell1_raw, "cell-1-guard-src", "exec"), {})

    # 2. Runtime GPU -> RuntimeError (khi sys.modules không có src).
    saved_src = {
        name: mod for name, mod in sys.modules.items() if name == "src" or name.startswith("src.")
    }
    try:
        for name in list(saved_src):
            sys.modules.pop(name, None)
        monkeypatch.setenv("COLAB_GPU", "1")
        with pytest.raises(RuntimeError, match="CPU"):
            exec(compile(cell1_raw, "cell-1-guard-gpu", "exec"), {})

        # 3. MSSV rỗng trên CPU -> ValueError.
        monkeypatch.setenv("COLAB_GPU", "0")
        monkeypatch.delenv("COLAB_TPU_ADDR", raising=False)
        with pytest.raises(ValueError, match="MSSV"):
            exec(compile(cell1_raw, "cell-1-guard-mssv", "exec"), {})
    finally:
        for name in list(sys.modules):
            if name == "src" or name.startswith("src."):
                sys.modules.pop(name, None)
        sys.modules.update(saved_src)
