"""Lớp chạy cohort production M1: discovery/source qua batch, rồi archive và restore qua mixin."""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    Optional,
    Tuple,
)

from src import arxiv_client
from src.m1.runtime import measured_run
from src.m1.archive.backup import CohortArchiveMixin
from src.m1.archive.restore import CohortRestoreMixin
from src.m1.runtime.cohort import cohort_pairs
from src.m1.runtime.progress import CohortProgressMixin
from src.storage import CorpusStorage
from src.m1.storage.layout import DriveLayout
from src.m1.storage.safe_io import _inspect_path, _read_bytes_safely


class FastProductionRunner(CohortProgressMixin, CohortArchiveMixin, CohortRestoreMixin):
    """High-throughput cohort runner with SSD acceleration and automated Drive backup."""

    def __init__(
        self,
        local_root: str | Path,
        drive_root: str | Path,
        *,
        scratch_root: Optional[str | Path] = None,
        retry_429: bool = True,
        retry_wait_budget: float = 300.0,
        timeout: float = 30.0,
    ):
        self.local_root = Path(local_root).resolve()
        self.drive_root = Path(drive_root).resolve()
        self.layout = DriveLayout(self.drive_root)
        self.corpus_dir = self.local_root / "corpus"
        self.logs_dir = self.layout.arxiv_batch_logs
        self.experiments_dir = self.layout.arxiv_experiments
        self.archives_dir = self.layout.archives
        self.bbl_artifact_dir = self.layout.bbl_artifacts

        if scratch_root is not None:
            self.scratch_dir = Path(scratch_root).resolve()
        elif Path("/dev/shm").exists() and os.access("/dev/shm", os.W_OK):
            self.scratch_dir = Path("/dev/shm/arxiv_scratch")
        else:
            self.scratch_dir = self.local_root / "scratch"

        self.corpus_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.experiments_dir.mkdir(parents=True, exist_ok=True)
        self.archives_dir.mkdir(parents=True, exist_ok=True)
        self.scratch_dir.mkdir(parents=True, exist_ok=True)

        self.retry_429 = retry_429
        self.retry_wait_budget = float(retry_wait_budget)
        self.timeout = float(timeout)
        self.store = CorpusStorage(
            self.corpus_dir, bbl_artifact_root=self.bbl_artifact_dir,
        )


    def _resolve_batch_id(
        self,
        number: int,
        max_attempts: int,
        revision_history: bool,
        timeout: Optional[float] = None,
        s2_config: Optional[dict] = None,
        discovery_batch_size: int = 1,
        force_discovery_refresh: bool = False,
    ) -> Tuple[str, bool]:
        """Resolve a non-destructive batch_id and determine if it can safely resume."""
        from src import s2_integration

        effective_timeout = timeout if timeout is not None else self.timeout

        def _is_compatible_definition(saved_def: dict) -> bool:
            if not isinstance(saved_def, dict):
                return False
            if saved_def.get("max_attempts") != max_attempts:
                return False
            if saved_def.get("revision_history", False) != bool(revision_history):
                return False
            if saved_def.get("timeout") != effective_timeout:
                return False
            if saved_def.get("discovery_batch_size", 1) != discovery_batch_size:
                return False
            if saved_def.get("force_discovery_refresh", False) != force_discovery_refresh:
                return False

            try:
                norm_target_s2 = s2_integration.configuration(s2_config)
            except Exception:
                norm_target_s2 = None

            raw_saved_s2 = saved_def.get("s2") if "s2" in saved_def else saved_def.get("s2_config")
            try:
                norm_saved_s2 = s2_integration.configuration(raw_saved_s2)
            except Exception:
                norm_saved_s2 = None

            return norm_saved_s2 == norm_target_s2

        base_id = f"cohort_{number:04d}" if s2_config is None else f"cohort_{number:04d}_s2"
        base_dir = self.logs_dir / base_id
        batch_json_path = base_dir / "batch.json"

        def _can_resume(batch_id, directory):
            """Resume only when the complete benchmark history passes validation."""
            try:
                saved_def, history = measured_run._load(
                    directory, batch_id, self.corpus_dir,
                )
                return bool(history) and _is_compatible_definition(saved_def)
            except (measured_run.BenchmarkError, OSError, ValueError, KeyError,
                    TypeError, AttributeError):
                return False

        try:
            is_l, _, is_f = _inspect_path(batch_json_path)
            if not is_l and is_f:
                saved_def = json.loads(_read_bytes_safely(batch_json_path).decode("utf-8")).get("definition", {})
                if _is_compatible_definition(saved_def) and _can_resume(base_id, base_dir):
                    return base_id, True
        except Exception:
            pass

        s2_flag = 1 if s2_config is not None else 0
        refresh_flag = "_refresh" if force_discovery_refresh else ""
        variant_id = (f"cohort_{number:04d}_attempts-{max_attempts}"
                      f"_history-{'on' if revision_history else 'off'}"
                      f"_s2-{'on' if s2_flag else 'off'}{refresh_flag}")
        variant_dir = self.logs_dir / variant_id
        variant_json = variant_dir / "batch.json"
        try:
            is_l_v, _, is_f_v = _inspect_path(variant_json)
            if not is_l_v and is_f_v:
                saved_def_v = json.loads(_read_bytes_safely(variant_json).decode("utf-8")).get("definition", {})
                if _is_compatible_definition(saved_def_v) and _can_resume(variant_id, variant_dir):
                    return variant_id, True
        except Exception:
            pass

        # Nếu variant_dir đã tồn tại nhưng không tương thích, phải trả về batch_id mới không trùng.
        if variant_dir.exists():
            counter = 1
            while (self.logs_dir / f"{variant_id}_{counter}").exists():
                counter += 1
            return f"{variant_id}_{counter}", False

        return variant_id, False


    def run_cohort(
        self,
        number: int,
        *,
        resume: bool = True,
        revision_history: bool = True,
        s2_config: Optional[dict] = None,
        max_ids: Optional[int] = None,
        should_stop=None,
        on_progress: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        on_discovery_progress: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        discovery_batch_size: int = 1,
        force_discovery_refresh: bool = False,
    ) -> dict:
        """Execute one cohort (100 papers) with SSD acceleration, backoff retries, Drive sync, and revision history."""
        if should_stop is not None and not callable(should_stop):
            raise ValueError("should_stop must be callable or None")
        if on_progress is not None and not callable(on_progress):
            raise ValueError("on_progress must be callable or None")
        if on_discovery_progress is not None and not callable(on_discovery_progress):
            raise ValueError("on_discovery_progress must be callable or None")
        self._reset_recoverable_archive_conflicts(number)
        pairs = cohort_pairs(number)
        target_limit = min(max_ids, len(pairs)) if max_ids is not None else len(pairs)
        max_attempts = 6 if (self.retry_429 and self.retry_wait_budget > 0) else 1
        batch_id, can_resume = self._resolve_batch_id(
            number, max_attempts, revision_history, timeout=self.timeout, s2_config=s2_config,
            discovery_batch_size=discovery_batch_size,
            force_discovery_refresh=force_discovery_refresh,
        )
        effective_resume = can_resume if resume else False
        experiment_id = f"cohort_{number:04d}_{time.strftime('%Y%m%d-%H%M%S', time.gmtime(time.time()))}"

        already_done = self.count_completed_papers(number)
        if already_done > 0:
            print(f"Lô {number}: Đã có {already_done}/{len(pairs)} bài báo hoàn thành từ phiên trước, tiếp tục thu thập các bài còn lại.")

        started = time.time()
        archive_name = f"cohort_{number:04d}_corpus.tar.gz"
        archive_dest = self.archives_dir / archive_name
        report = {}
        interrupted = False
        old_temp, old_tmpdir = tempfile.tempdir, os.environ.get("TMPDIR")
        try:
            tempfile.tempdir = os.environ["TMPDIR"] = str(self.scratch_dir)
            with arxiv_client.golden_ratio_backoff_policy(
                base_seconds=8.0,
                cap_seconds=60.0,
                wait_budget_seconds=self.retry_wait_budget if self.retry_429 else 0.0,
            ):
                report = measured_run.run_benchmark(
                    pairs=pairs,
                    corpus_root=self.corpus_dir,
                    batch_id=batch_id,
                    max_ids=target_limit,
                    log_root=self.logs_dir,
                    report_root=self.experiments_dir,
                    experiment_id=experiment_id,
                    resume=effective_resume,
                    max_attempts=max_attempts,
                    timeout=self.timeout,
                    disk_roots=[self.corpus_dir, self.scratch_dir],
                    s2_config=s2_config,
                    revision_history=revision_history,
                    bbl_artifact_dir=self.bbl_artifact_dir,
                    discovery_batch_size=discovery_batch_size,
                    force_discovery_refresh=force_discovery_refresh,
                    should_stop=should_stop,
                    **({"on_progress": on_progress} if on_progress is not None else {}),
                    **({"on_discovery_progress": on_discovery_progress}
                       if on_discovery_progress is not None else {}),
                )
        except KeyboardInterrupt:
            interrupted = True
            done_now = self.count_completed_papers(number)
            print(f"\nĐã tạm dừng lô {number} tại bài báo {done_now}/{len(pairs)}. Chạy lại ô lệnh để tiếp tục từ bài {done_now + 1}.")
        finally:
            tempfile.tempdir = old_temp
            if old_tmpdir is None:
                os.environ.pop("TMPDIR", None)
            else:
                os.environ["TMPDIR"] = old_tmpdir
            self._archive_cohort(number, archive_dest)

        elapsed = time.time() - started
        completed_final = self.count_completed_papers(number)
        newly_done = max(0, completed_final - already_done)
        avg_seconds = (elapsed / newly_done) if newly_done > 0 else None
        batch_stopped = bool(
            interrupted
            or report.get("stopped")
            or report.get("batch_status") in {"stopped", "interrupted", "failed"}
            or report.get("execution_status") == "raised"
        )
        was_interrupted = interrupted or report.get("batch_status") == "interrupted"
        stop_reason = report.get("stop_reason")
        if was_interrupted and not stop_reason:
            stop_reason = {"type": "interrupted", "stage": "source"}
        report["fast_runner"] = {
            "cohort": number,
            "batch_id": batch_id,
            "effective_resume": effective_resume,
            "can_resume": can_resume,
            "s2_enabled": bool(s2_config is not None),
            "interrupted": was_interrupted,
            "stopped": batch_stopped,
            "stop_reason": stop_reason,
            "completed_papers": completed_final,
            "target_papers": target_limit,
            "newly_completed_papers": newly_done,
            "elapsed_seconds": elapsed,
            "avg_seconds_per_paper": avg_seconds,
            "archive_path": str(archive_dest),
        }
        return report
