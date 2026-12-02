"""Benchmark the M1 crawling pipeline.

The benchmark measures elapsed wall time, sampled process-tree RSS, corpus size,
and filesystem usage. ``psutil`` is used when available; on Linux the module
falls back to ``/proc`` and ``resource`` so it still runs in minimal Colab or
WSL environments.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

try:
    import psutil
except ImportError:  # pragma: no cover - depends on the environment
    psutil = None

from src.benchmark_metrics import ResourceSampler

CrawlerCallable = Callable[[], None]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _mb(value_bytes: float) -> float:
    return round(value_bytes / (1024 * 1024), 3)


def _existing_path(path: Path) -> Path:
    """Return the path itself or its nearest existing parent."""

    candidate = path.expanduser().resolve()
    for current in (candidate, *candidate.parents):
        if current.exists():
            return current
    return Path.cwd()


def _total_ram_bytes() -> int | None:
    if psutil is not None:
        try:
            return psutil.virtual_memory().total
        except (psutil.Error, OSError):
            return None
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, OSError, ValueError):
        return None


def _git_commit() -> str | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parents[3],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return result.stdout.strip() or None


def _write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _print_report(report: dict) -> None:
    print("\n" + "=" * 40)
    print("        KẾT QUẢ ĐO HIỆU NĂNG M1")
    print("=" * 40)
    print(f"Trạng thái: {report['status']}")
    print(
        "Thời gian: "
        f"{report['elapsed_seconds']} giây (~{report['elapsed_minutes']} phút)"
    )
    print(f"RAM ban đầu: {report['initial_ram_mb']} MB")
    print(f"RAM kết thúc: {report['final_ram_mb']} MB")
    print(f"RAM đỉnh điểm: {report['peak_ram_mb']} MB ({report['ram_source']})")
    print(f"Dung lượng corpus: {report['disk_corpus_size_mb']} MB")
    print("=" * 40)


def benchmark_pipeline(
    crawler_main_func: CrawlerCallable,
    corpus_output_dir: str | os.PathLike[str] = "./data/corpus",
    report_path: str | os.PathLike[str] = "./benchmark_results/m1_benchmark.json",
    sample_interval: float = 0.1,
    verbose: bool = True,
    disk_interval: float = 30.0,
    disk_roots=None,
) -> dict:
    """Run ``crawler_main_func`` and write a benchmark report.

    The crawler exception is recorded in the report and re-raised; failures are
    never silently converted into a successful measurement.
    """

    if not callable(crawler_main_func):
        raise TypeError("crawler_main_func must be callable")

    corpus_dir = Path(corpus_output_dir)
    report_file = Path(report_path)
    filesystem_root = _existing_path(corpus_dir)

    if verbose:
        print("=" * 60)
        print("   BẮT ĐẦU ĐO HIỆU NĂNG CRAWLER M1")
        print("=" * 60)
        print(f"--> Đang thực thi: {getattr(crawler_main_func, '__name__', 'crawler')}")

    monitor = ResourceSampler(
        corpus_dir, sample_interval=sample_interval,
        disk_interval=disk_interval, disk_roots=disk_roots,
    )
    def filesystem_used():
        try:
            return shutil.disk_usage(filesystem_root).used
        except OSError:
            return None
    initial_disk_used = filesystem_used()
    monitor.start()
    started_at = _utc_now()
    started_perf = time.perf_counter()
    failure: BaseException | None = None
    failure_info: dict | None = None

    try:
        crawler_main_func()
    except BaseException as exc:  # ghi nhận rồi phát sinh lại lỗi sau khi lưu báo cáo.
        failure = exc
        failure_info = {
            "type": type(exc).__name__,
            "message": str(exc),
            "traceback": "".join(
                traceback.format_exception(type(exc), exc, exc.__traceback__)
            ),
        }
    finally:
        elapsed = time.perf_counter() - started_perf
        ended_at = _utc_now()
        monitor.stop()
        sampled = monitor.report()
        ram, disk = sampled["ram"], sampled["disk"]
        final_disk_used = filesystem_used()
        def optional_mb(value):
            return _mb(value) if value is not None else None
        total_ram = _total_ram_bytes()
        system_ram = sampled.get("system_ram") or {}
        report = {
            "status": "failed" if failure is not None else "success",
            "crawler": getattr(crawler_main_func, "__name__", repr(crawler_main_func)),
            "started_at": started_at,
            "ended_at": ended_at,
            "elapsed_seconds": round(elapsed, 3),
            "elapsed_minutes": round(elapsed / 60, 3),
            "initial_ram_mb": optional_mb(ram["initial_bytes"]),
            "final_ram_mb": optional_mb(ram["final_bytes"]),
            "peak_ram_mb": optional_mb(ram["sampled_peak_bytes"]),
            "average_ram_mb": optional_mb(ram["average_bytes"]),
            "ram_source": ram["source"],
            "system_peak_ram_mb": optional_mb(
                system_ram.get("sampled_peak_bytes")
            ),
            "system_average_ram_mb": optional_mb(
                system_ram.get("average_bytes")
            ),
            "system_ram_scope": system_ram.get("scope"),
            "ram_sample_interval_seconds": sampled["sampling"]["ram_interval_seconds"],
            "disk_corpus_size_mb": optional_mb(disk["final_corpus_bytes"]),
            "disk_used_diff_mb": (_mb(final_disk_used - initial_disk_used)
                                  if final_disk_used is not None and initial_disk_used is not None else None),
            "metrics_v2": dict(
                **sampled, wall_seconds=elapsed,
                wall_scope="whole crawler callback, including Batch setup, pacing, retry and final Batch log; excludes sampler setup/final probes and report serialization",
            ),
            "corpus_output_dir": str(corpus_dir.expanduser().resolve()),
            "filesystem_path": str(filesystem_root),
            "report_path": str(report_file.expanduser().resolve()),
            "environment": {
                "python": platform.python_version(),
                "platform": platform.platform(),
                "cpu_count": os.cpu_count(),
                "total_ram_mb": _mb(total_ram) if total_ram is not None else None,
                "git_commit": _git_commit(),
                "cwd": str(Path.cwd()),
            },
            "error": failure_info,
        }
        _write_report(report_file, report)
        if verbose:
            _print_report(report)
            print(f"-> Đã xuất kết quả đo ra file: {report['report_path']}")

    if failure is not None:
        raise failure
    return report
