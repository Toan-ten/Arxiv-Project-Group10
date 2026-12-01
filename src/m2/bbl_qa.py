"""Điều phối chuyển đổi BBL -> BibTeX cho Nhóm A trên các cohort của cả nhóm."""
from __future__ import annotations

import csv
from collections import Counter
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile
import time
import uuid

from ..id_ranges import ConfigError, format_arxiv_id, load_config
from . import runner
from .artifacts import MAX_ARTIFACT_BYTES, MAX_ARTIFACT_FILES, stage_bbl_artifacts
from .latex import ParseError, safe_path
from .parser import inspect_group_a


NOTES_COLUMNS = [
    "mssv",
    "arxiv_id",
    "version",
    "bbl_path",
    "bbl_sha256",
    "source_layout",
    "status",
    "entries",
    "reason",
]
_ARTIFACT_FILE_RE = re.compile(
    r"^cohort_\d{4}_bbl_artifacts\.(tar\.gz|manifest\.json|tar\.gz\.sha256)$"
)


class BlockedCohortError(ParseError):
    """Lỗi toàn vẹn hoặc thiếu tệp ở mức cohort khiến cohort bị đánh dấu blocked."""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            hasher.update(chunk)
    return hasher.hexdigest()


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _code_fingerprint() -> str:
    m2_dir = Path(__file__).resolve().parent
    return _sha256_bytes(b"".join(p.read_bytes() for p in sorted(m2_dir.glob("*.py"))))


def parse_cohort_spec(spec: str | list[str] | None) -> set[int] | None:
    """Phân tích chuỗi chọn cohort dạng '1,51,101-105' hoặc 'cohort_0001'."""
    if spec is None:
        return None
    items = [spec] if isinstance(spec, str) else list(spec)
    selected: set[int] = set()
    for chunk in items:
        for raw_part in str(chunk).split(","):
            part = raw_part.strip()
            if not part:
                continue
            if "-" in part and not part.startswith("cohort_"):
                bounds = part.split("-", 1)
                if len(bounds) != 2 or not bounds[0].strip().isdigit() or not bounds[1].strip().isdigit():
                    raise ParseError(f"Dải cohort không hợp lệ: {part}")
                start, end = int(bounds[0].strip()), int(bounds[1].strip())
                if start < 1 or end < start:
                    raise ParseError(f"Dải cohort không hợp lệ: {part}")
                selected.update(range(start, end + 1))
                continue
            if part.startswith("cohort_"):
                num_str = part[len("cohort_"):]
                if num_str.endswith("_corpus"):
                    num_str = num_str[:-len("_corpus")]
                if not num_str.isdigit():
                    raise ParseError(f"Tên cohort không hợp lệ: {part}")
                num = int(num_str)
            elif part.isdigit():
                num = int(part)
            else:
                raise ParseError(f"Giá trị cohort không hợp lệ: {part}")
            if num < 1:
                raise ParseError(f"Số thứ tự cohort phải dương: {part}")
            selected.add(num)
    if not selected:
        raise ParseError("Tham số --cohorts không chứa cohort nào hợp lệ")
    return selected


def member_cohort_assignments(config_path: Path | None = None) -> dict[str, dict]:
    """Ánh xạ MSSV -> danh sách cohort và expected arXiv IDs theo group10_id_ranges.json."""
    try:
        members = load_config() if config_path is None else load_config(config_path)
    except ConfigError as exc:
        raise ParseError(f"Không đọc được cấu hình dải ID: {exc}") from exc
    assignments: dict[str, dict] = {}
    next_cohort = 1
    for mssv, member in members.items():
        if member.start_month != member.end_month:
            raise ParseError(f"Dải tháng không đồng nhất cho {mssv}")
        total_ids = member.end_id - member.start_id + 1
        if total_ids <= 0 or total_ids % 100 != 0:
            raise ParseError(f"Số lượng ID của {mssv} không chia hết cho 100")
        cohort_count = total_ids // 100
        cohorts = []
        for offset in range(cohort_count):
            cohort_num = next_cohort + offset
            first_serial = member.start_id + offset * 100
            expected_ids = [
                format_arxiv_id(member.start_month, first_serial + j)
                for j in range(100)
            ]
            cohorts.append((cohort_num, expected_ids))
        assignments[mssv] = {
            "member": member,
            "cohorts": cohorts,
            "cohort_numbers": [num for num, _ in cohorts],
        }
        next_cohort += cohort_count
    return assignments


def _read_sha256_sidecar(path: Path, expected_filename: str) -> tuple[str, str]:
    if path.is_symlink() or not path.is_file():
        raise BlockedCohortError(f"Thiếu hoặc không hợp lệ tệp sha256: {path.name}")
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig").strip()
    except UnicodeError as exc:
        raise BlockedCohortError(f"Tệp sha256 không giải mã được UTF-8: {path.name}") from exc
    parts = text.split()
    if (len(parts) != 2 or parts[1].lstrip("*") != expected_filename
            or not re.fullmatch(r"[0-9a-f]{64}", parts[0])):
        raise BlockedCohortError(f"Định dạng sha256 sidecar không hợp lệ: {path.name}")
    return parts[0], _sha256_bytes(raw)


def _read_manifest_json(path: Path, expected_filename: str, cohort_num: int) -> tuple[dict, str]:
    if path.is_symlink() or not path.is_file():
        raise BlockedCohortError(f"Thiếu hoặc không hợp lệ manifest: {path.name}")
    raw = path.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise BlockedCohortError(f"Manifest JSON lỗi ({path.name}): {exc}") from exc
    if not isinstance(data, dict):
        raise BlockedCohortError(f"Manifest không phải JSON object: {path.name}")
    if data.get("archive_filename") != expected_filename or data.get("cohort_number") != cohort_num:
        raise BlockedCohortError(f"Manifest không khớp cohort/tên archive: {path.name}")
    return data, _sha256_bytes(raw)


def _copy_and_verify_archive(src: Path, dst: Path, expected_sha: str) -> None:
    if src.is_symlink() or not src.is_file():
        raise BlockedCohortError(f"Thiếu hoặc không hợp lệ archive: {src.name}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    hasher = hashlib.sha256()
    try:
        with src.open("rb") as inp, dst.open("xb") as out:
            while chunk := inp.read(1024 * 1024):
                hasher.update(chunk)
                out.write(chunk)
    except OSError as exc:
        raise BlockedCohortError(f"Không đọc/ghi được archive {src.name}: {exc}") from exc
    actual = hasher.hexdigest()
    if actual != expected_sha:
        raise BlockedCohortError(f"Sai sha256 cho {src.name}: kỳ vọng {expected_sha}, thực tế {actual}")


def _extract_corpus_archive(archive_path: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    total_bytes = 0
    try:
        with tarfile.open(archive_path, "r:gz") as stream:
            for member in stream:
                relative = PurePosixPath(member.name)
                if (relative.is_absolute() or ".." in relative.parts or "\\" in member.name
                        or ":" in member.name or "\x00" in member.name or not relative.parts
                        or any(part in {"", ".", ".."} or part.startswith(".") for part in relative.parts)):
                    raise BlockedCohortError(f"Đường dẫn không an toàn trong archive: {member.name}")
                if not (member.isdir() or member.isfile()) or member.name in seen:
                    raise BlockedCohortError(f"Mục archive không hợp lệ hoặc trùng lặp: {member.name}")
                seen.add(member.name)
                total_bytes += member.size
                if len(seen) > MAX_ARTIFACT_FILES or total_bytes > MAX_ARTIFACT_BYTES:
                    raise BlockedCohortError("Archive vượt giới hạn an toàn giải nén")
                target = safe_path(destination, member.name)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    handle = stream.extractfile(member)
                    if handle is None:
                        raise BlockedCohortError(f"Không đọc được tệp trong archive: {member.name}")
                    with handle, target.open("xb") as out:
                        shutil.copyfileobj(handle, out)
                    if target.stat().st_size != member.size:
                        raise BlockedCohortError(f"Sai kích thước tệp giải nén: {member.name}")
    except (tarfile.TarError, EOFError, OSError, ParseError) as exc:
        if isinstance(exc, BlockedCohortError):
            raise
        raise BlockedCohortError(f"Giải nén thất bại ({archive_path.name}): {exc}") from exc


def _verify_extracted_cohort(
    corpus_dir: Path,
    manifest: dict,
    expected_ids: list[str],
    expected_mssv: str,
) -> None:
    included = manifest.get("included_ids")
    manifest_expected = manifest.get("expected_ids")
    if (not isinstance(included, list) or not all(isinstance(a, str) for a in included)
            or len(set(included)) != len(included)
            or manifest.get("included_count") != len(included)):
        raise BlockedCohortError("Manifest thiếu hoặc sai included_ids")
    expected_set = set(expected_ids)
    if manifest_expected is not None:
        if (not isinstance(manifest_expected, list)
                or not set(manifest_expected) <= expected_set
                or manifest.get("expected_count") != len(manifest_expected)
                or not set(included) <= set(manifest_expected)
                or manifest.get("omitted_count") != len(manifest_expected) - len(included)):
            raise BlockedCohortError("Manifest expected_ids/omitted_count không khớp cấu hình MSSV")
    elif not set(included) <= expected_set:
        raise BlockedCohortError("included_ids nằm ngoài dải arXiv ID được giao")

    paper_dirs = [d for d in corpus_dir.iterdir() if d.is_dir()]
    found_ids: list[str] = []
    for pdir in paper_dirs:
        mpath = pdir / "manifest.json"
        if not mpath.is_file():
            raise BlockedCohortError(f"Thiếu manifest.json trong {pdir.name}")
        try:
            pdata = json.loads(mpath.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise BlockedCohortError(f"Lỗi đọc manifest.json trong {pdir.name}: {exc}") from exc
        aid = pdata.get("arxiv_id")
        if pdata.get("mssv") != expected_mssv or not isinstance(aid, str):
            raise BlockedCohortError(f"Sai MSSV hoặc arxiv_id trong {pdir.name}")
        found_ids.append(aid)
    if len(found_ids) != len(set(found_ids)) or set(found_ids) != set(included):
        raise BlockedCohortError("Danh sách bài giải nén không khớp included_ids của cohort")


def _select_group_a_versions(
    corpus_dir: Path,
    artifact_root: Path | None,
) -> list[dict[str, str]]:
    """Quét nguồn rẻ để chọn đúng các phiên bản Nhóm A trong cohort."""
    if not any(d.is_dir() for d in corpus_dir.iterdir()):
        return []
    try:
        rows = runner.selection(corpus_dir)
    except (ParseError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise BlockedCohortError(f"Lỗi đọc metadata/manifest của bài trong cohort: {exc}") from exc
    selected: list[dict[str, str]] = []
    for aid, _, ver, paper_dir, source_record in rows:
        if source_record.get("status") != "success":
            continue
        files = source_record.get("files") or []
        if any(str(f).lower().endswith(".bib") for f in files):
            continue
        policy = source_record.get("bbl_policy")
        has_bbl_hint = (
            any(str(f).lower().endswith(".bbl") for f in files)
            or (isinstance(policy, dict) and bool(policy.get("index_path")))
            or (paper_dir / "bbl").exists()
        )
        if not has_bbl_hint:
            continue
        group_a = inspect_group_a(
            paper_dir / f"v{ver}", aid, ver, artifact_root=artifact_root
        )
        if group_a["is_group_a"]:
            selected.append({"arxiv_id": aid, "version": f"v{ver}"})
    return selected


def _source_uses_artifacts(source_dir: Path) -> bool:
    for entry in source_dir.iterdir():
        if entry.name.startswith("."):
            continue
        if _ARTIFACT_FILE_RE.fullmatch(entry.name):
            return True
    return False


def _cohort_input_fingerprint(
    mssv: str,
    cohort_num: int,
    source_dir: Path,
    require_artifacts: bool,
) -> tuple[str, dict]:
    """Kiểm tra triplet + sidecar/manifest (trước khi tải archive) và tạo input fingerprint."""
    prefix = f"cohort_{cohort_num:04d}"
    corpus_name = f"{prefix}_corpus.tar.gz"
    corpus_tar = source_dir / corpus_name
    corpus_manifest_path = source_dir / f"{prefix}_corpus.manifest.json"
    corpus_sha_path = source_dir / f"{corpus_name}.sha256"

    if corpus_tar.is_symlink() or not corpus_tar.is_file():
        raise BlockedCohortError(f"Thiếu hoặc không hợp lệ {corpus_name}")
    corpus_expected_sha, corpus_sha_fp = _read_sha256_sidecar(corpus_sha_path, corpus_name)
    corpus_manifest, corpus_manifest_fp = _read_manifest_json(corpus_manifest_path, corpus_name, cohort_num)
    if corpus_manifest.get("archive_sha256") != corpus_expected_sha:
        raise BlockedCohortError(f"archive_sha256 trong manifest không khớp sidecar: {corpus_name}")

    art_name = f"{prefix}_bbl_artifacts.tar.gz"
    art_tar = source_dir / art_name
    art_manifest_path = source_dir / f"{prefix}_bbl_artifacts.manifest.json"
    art_sha_path = source_dir / f"{art_name}.sha256"
    art_present = any(p.exists() or p.is_symlink() for p in (art_tar, art_manifest_path, art_sha_path))
    has_artifacts = require_artifacts or art_present

    meta: dict = {
        "mssv": mssv,
        "cohort_number": cohort_num,
        "has_artifacts": has_artifacts,
        "corpus_tar": corpus_tar,
        "corpus_expected_sha": corpus_expected_sha,
        "corpus_manifest": corpus_manifest,
        "corpus_tar_size": corpus_tar.stat().st_size,
        "corpus_sha_fp": corpus_sha_fp,
        "corpus_manifest_fp": corpus_manifest_fp,
    }
    fp_payload: dict = {
        "mssv": mssv,
        "cohort_number": cohort_num,
        "has_artifacts": has_artifacts,
        "corpus_expected_sha": corpus_expected_sha,
        "corpus_sha_fp": corpus_sha_fp,
        "corpus_manifest_fp": corpus_manifest_fp,
        "corpus_tar_size": meta["corpus_tar_size"],
    }
    if has_artifacts:
        if art_tar.is_symlink() or not art_tar.is_file():
            raise BlockedCohortError(f"Thiếu hoặc không hợp lệ {art_name}")
        art_expected_sha, art_sha_fp = _read_sha256_sidecar(art_sha_path, art_name)
        art_manifest, art_manifest_fp = _read_manifest_json(art_manifest_path, art_name, cohort_num)
        if art_manifest.get("archive_sha256") != art_expected_sha:
            raise BlockedCohortError(f"archive_sha256 trong manifest không khớp sidecar: {art_name}")
        meta.update(
            art_tar=art_tar,
            art_manifest_path=art_manifest_path,
            art_sha_path=art_sha_path,
            art_expected_sha=art_expected_sha,
            art_manifest=art_manifest,
            art_tar_size=art_tar.stat().st_size,
        )
        fp_payload.update(
            art_expected_sha=art_expected_sha,
            art_sha_fp=art_sha_fp,
            art_manifest_fp=art_manifest_fp,
            art_tar_size=meta["art_tar_size"],
        )
    return _sha256_bytes(runner.encoded(fp_payload)), meta


def _verify_cached_cohort(
    checkpoint_path: Path,
    cohort_out_dir: Path,
    input_fp: str,
    code_fp: str,
) -> dict | None:
    if not checkpoint_path.is_file():
        return None
    try:
        ckpt = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    if (ckpt.get("status") != "completed"
            or ckpt.get("input_fingerprint") != input_fp
            or ckpt.get("code_fingerprint") != code_fp):
        return None
    notes_rel = ckpt.get("notes_csv_relpath")
    notes_sha = ckpt.get("notes_csv_sha256")
    if not isinstance(notes_rel, str) or not isinstance(notes_sha, str):
        return None
    notes_path = safe_path(cohort_out_dir, notes_rel)
    if not notes_path.is_file() or _sha256_file(notes_path) != notes_sha:
        return None
    parquet_rel = ckpt.get("bibtex_parquet_relpath")
    parquet_sha = ckpt.get("bibtex_parquet_sha256")
    if parquet_rel is not None:
        parquet_path = safe_path(cohort_out_dir, parquet_rel)
        if not parquet_path.is_file() or _sha256_file(parquet_path) != parquet_sha:
            return None
    return ckpt


def _read_notes_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def normalize_not_converted_reason(reason: str, bbl_path: str = "") -> str:
    """Chuẩn hóa lý do not_converted để thống kê nhóm không bị phân mảnh theo tên tệp."""
    text = (reason or "").strip()
    if not text:
        return "Không rõ lý do"
    if bbl_path and text.startswith(bbl_path + ": "):
        text = text[len(bbl_path) + 2:]
    elif re.match(r"^(?:[^:\s]+/)*[^:\s]+\.bbl:\s+", text):
        text = re.sub(r"^(?:[^:\s]+/)*[^:\s]+\.bbl:\s+", "", text)
    if text.startswith("Ambiguous .bbl files:"):
        return "Ambiguous .bbl files"
    if text.startswith("Cited bibliography entries unavailable:"):
        return "Cited bibliography entries unavailable"
    if text.startswith("Missing verified BBL evidence"):
        return "Missing verified BBL evidence"
    if text.startswith("External BBL verification failed:"):
        return "External BBL verification failed"
    return text


def _process_cohort(
    mssv: str,
    cohort_num: int,
    expected_ids: list[str],
    source_dir: Path,
    require_artifacts: bool,
    output_dir: Path,
    scratch_dir: Path,
    code_fp: str,
) -> tuple[dict, list[dict[str, str]]]:
    cohort_label = f"cohort_{cohort_num:04d}"
    cohort_out_dir = output_dir / mssv / cohort_label
    cohort_out_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = cohort_out_dir / "qa_checkpoint.json"
    archive_layout = "artifact" if require_artifacts else "corpus"
    started = time.perf_counter()

    try:
        input_fp, meta = _cohort_input_fingerprint(mssv, cohort_num, source_dir, require_artifacts)
        archive_layout = "artifact" if meta["has_artifacts"] else "corpus"
    except BlockedCohortError as exc:
        ckpt = {
            "mssv": mssv,
            "cohort": cohort_label,
            "cohort_number": cohort_num,
            "archive_layout": archive_layout,
            "status": "blocked",
            "reason": str(exc),
            "code_fingerprint": code_fp,
            "wall_seconds": round(time.perf_counter() - started, 4),
        }
        _atomic_write(checkpoint_path, runner.encoded(ckpt))
        return ckpt, []

    cached = _verify_cached_cohort(checkpoint_path, cohort_out_dir, input_fp, code_fp)
    if cached is not None:
        notes_path = safe_path(cohort_out_dir, cached["notes_csv_relpath"])
        rows = [dict(row, mssv=mssv) for row in _read_notes_csv(notes_path)]
        result = dict(cached)
        result["reused"] = True
        return result, rows

    cohort_scratch = scratch_dir / mssv / cohort_label
    if cohort_scratch.exists():
        shutil.rmtree(cohort_scratch)
    cohort_scratch.mkdir(parents=True, exist_ok=True)

    try:
        needed_bytes = meta["corpus_tar_size"] * 2 + 50 * 1024 * 1024
        if shutil.disk_usage(scratch_dir).free < needed_bytes:
            raise BlockedCohortError(
                f"Không đủ dung lượng scratch để giải nén {cohort_label}"
            )

        local_corpus_tar = cohort_scratch / meta["corpus_tar"].name
        _copy_and_verify_archive(meta["corpus_tar"], local_corpus_tar, meta["corpus_expected_sha"])
        corpus_dir = cohort_scratch / "corpus"
        _extract_corpus_archive(local_corpus_tar, corpus_dir)
        local_corpus_tar.unlink()
        _verify_extracted_cohort(corpus_dir, meta["corpus_manifest"], expected_ids, mssv)

        local_art_tar = None
        staged_art_root = None
        if meta["has_artifacts"]:
            art_dir = cohort_scratch / "artifacts"
            art_dir.mkdir(parents=True, exist_ok=True)
            local_art_tar = art_dir / meta["art_tar"].name
            _copy_and_verify_archive(meta["art_tar"], local_art_tar, meta["art_expected_sha"])
            shutil.copyfile(meta["art_manifest_path"], art_dir / meta["art_manifest_path"].name)
            shutil.copyfile(meta["art_sha_path"], art_dir / meta["art_sha_path"].name)
            bbl_stage = cohort_scratch / "bbl_stage"
            try:
                staged_art_root, _ = stage_bbl_artifacts(local_art_tar, bbl_stage)
            except ParseError as exc:
                raise BlockedCohortError(f"Lỗi xác minh bbl_artifacts ({cohort_label}): {exc}") from exc

        selected_versions = _select_group_a_versions(corpus_dir, staged_art_root)
        if not selected_versions:
            empty_notes = _render_empty_notes_csv()
            notes_path = cohort_out_dir / "bbl_conversion_notes.csv"
            _atomic_write(notes_path, empty_notes)
            ckpt = {
                "mssv": mssv,
                "cohort": cohort_label,
                "cohort_number": cohort_num,
                "archive_layout": archive_layout,
                "status": "completed",
                "reused": False,
                "input_fingerprint": input_fp,
                "code_fingerprint": code_fp,
                "group_a_versions": 0,
                "converted": 0,
                "bbl_fallback": 0,
                "not_converted": 0,
                "bibtex_entries": 0,
                "note_entries_total": 0,
                "run_root": None,
                "notes_csv_relpath": "bbl_conversion_notes.csv",
                "notes_csv_sha256": _sha256_bytes(empty_notes),
                "bibtex_parquet_relpath": None,
                "bibtex_parquet_sha256": None,
                "wall_seconds": round(time.perf_counter() - started, 4),
            }
            _atomic_write(checkpoint_path, runner.encoded(ckpt))
            return ckpt, []

        try:
            attempt = runner.run(
                corpus_dir,
                cohort_out_dir,
                selected_versions=selected_versions,
                bbl_artifacts=local_art_tar,
            )
        except ParseError as exc:
            raise BlockedCohortError(f"Runner từ chối cohort {cohort_label}: {exc}") from exc

        if attempt.get("retryable"):
            ckpt = {
                "mssv": mssv,
                "cohort": cohort_label,
                "cohort_number": cohort_num,
                "archive_layout": archive_layout,
                "status": "blocked",
                "reason": f"Timeout trong {cohort_label}; cần chạy lại",
                "input_fingerprint": input_fp,
                "code_fingerprint": code_fp,
                "wall_seconds": round(time.perf_counter() - started, 4),
            }
            _atomic_write(checkpoint_path, runner.encoded(ckpt))
            return ckpt, []

        notes_path = Path(attempt["bbl_conversion_notes_path"])
        raw_rows = _read_notes_csv(notes_path)
        group_rows = [dict(row, mssv=mssv) for row in raw_rows]
        status_counts = Counter(row["status"] for row in raw_rows)
        note_entries_total = sum(int(row["entries"] or 0) for row in raw_rows)
        pub_root = Path(attempt["publication_root"])
        bibtex_parquet = pub_root / "data" / "bibtex" / "part-00000.parquet"
        ckpt = {
            "mssv": mssv,
            "cohort": cohort_label,
            "cohort_number": cohort_num,
            "archive_layout": archive_layout,
            "status": "completed",
            "reused": False,
            "input_fingerprint": input_fp,
            "code_fingerprint": code_fp,
            "group_a_versions": len(raw_rows),
            "converted": status_counts.get("converted", 0),
            "bbl_fallback": status_counts.get("bbl_fallback", 0),
            "not_converted": status_counts.get("not_converted", 0),
            "bibtex_entries": int(attempt["tables"]["bibtex"]),
            "note_entries_total": note_entries_total,
            "run_root": str(Path(attempt["run_root"]).relative_to(cohort_out_dir).as_posix()),
            "notes_csv_relpath": notes_path.relative_to(cohort_out_dir).as_posix(),
            "notes_csv_sha256": _sha256_file(notes_path),
            "bibtex_parquet_relpath": bibtex_parquet.relative_to(cohort_out_dir).as_posix(),
            "bibtex_parquet_sha256": _sha256_file(bibtex_parquet),
            "wall_seconds": round(time.perf_counter() - started, 4),
        }
        _atomic_write(checkpoint_path, runner.encoded(ckpt))
        return ckpt, group_rows
    except BlockedCohortError as exc:
        ckpt = {
            "mssv": mssv,
            "cohort": cohort_label,
            "cohort_number": cohort_num,
            "archive_layout": archive_layout,
            "status": "blocked",
            "reason": str(exc),
            "input_fingerprint": input_fp,
            "code_fingerprint": code_fp,
            "wall_seconds": round(time.perf_counter() - started, 4),
        }
        _atomic_write(checkpoint_path, runner.encoded(ckpt))
        return ckpt, []
    finally:
        if cohort_scratch.exists():
            shutil.rmtree(cohort_scratch)


def _render_empty_notes_csv() -> bytes:
    cols = ["arxiv_id", "version", "bbl_path", "bbl_sha256", "source_layout", "status", "entries", "reason"]
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=cols, lineterminator="\n")
    writer.writeheader()
    return buffer.getvalue().encode("utf-8")


def _render_group_notes_csv(rows: list[dict[str, str]]) -> bytes:
    ordered = sorted(rows, key=lambda r: (r["mssv"], r["arxiv_id"], int(r["version"])))
    seen = set()
    for row in ordered:
        key = (row["mssv"], row["arxiv_id"], int(row["version"]))
        if key in seen:
            raise ParseError(f"Trùng dòng ghi chú Nhóm A: {key}")
        seen.add(key)
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=NOTES_COLUMNS, lineterminator="\n", extrasaction="raise")
    writer.writeheader()
    for row in ordered:
        writer.writerow({col: row.get(col, "") for col in NOTES_COLUMNS})
    return buffer.getvalue().encode("utf-8")


def _empty_bibtex_quality() -> dict:
    return {
        "bibtex_entries": 0,
        "bibtex_missing_title": 0,
        "bibtex_missing_authors": 0,
        "bibtex_missing_year": 0,
        "bibtex_entry_type_misc": 0,
        "bibtex_entry_types": {},
        "version_evidence_entries": 0,
        "missing_title": 0,
        "missing_authors": 0,
        "missing_year": 0,
        "entry_type_misc": 0,
        "entry_types": {},
        "by_format": {},
        "by_provider": {},
        "field_methods": {"title": {}, "authors": {}, "year": {}},
    }


def _classify_provider_format(provider: str | None) -> str:
    if provider == "biblatex_bbl":
        return "biblatex"
    if provider in {"bibitem_conservative", "amsrefs_bbl", "harvard_bbl"}:
        return "bibitem"
    return provider or "unknown"


def _add_counter_dict(target: dict[str, int], source: dict[str, int]) -> None:
    for key, val in source.items():
        target[key] = target.get(key, 0) + int(val)


def _merge_bucket(target_map: dict[str, dict], key: str, src: dict) -> None:
    bucket = target_map.setdefault(
        key,
        {
            "entries": 0,
            "missing_title": 0,
            "missing_authors": 0,
            "missing_year": 0,
            "entry_type_misc": 0,
            "field_methods": {"title": {}, "authors": {}, "year": {}},
        },
    )
    for field in ("entries", "missing_title", "missing_authors", "missing_year", "entry_type_misc"):
        bucket[field] += int(src.get(field, 0))
    for fname in ("title", "authors", "year"):
        _add_counter_dict(bucket["field_methods"][fname], src.get("field_methods", {}).get(fname, {}))


def _merge_bibtex_quality(target: dict, source: dict) -> None:
    for field in (
        "bibtex_entries",
        "bibtex_missing_title",
        "bibtex_missing_authors",
        "bibtex_missing_year",
        "bibtex_entry_type_misc",
        "version_evidence_entries",
        "missing_title",
        "missing_authors",
        "missing_year",
        "entry_type_misc",
    ):
        target[field] += int(source.get(field, 0))
    _add_counter_dict(target["bibtex_entry_types"], source.get("bibtex_entry_types", {}))
    _add_counter_dict(target["entry_types"], source.get("entry_types", {}))
    for fmt, bucket in source.get("by_format", {}).items():
        _merge_bucket(target["by_format"], fmt, bucket)
    for prov, bucket in source.get("by_provider", {}).items():
        _merge_bucket(target["by_provider"], prov, bucket)
    for fname in ("title", "authors", "year"):
        _add_counter_dict(target["field_methods"][fname], source.get("field_methods", {}).get(fname, {}))


def _accumulate_entry_quality(quality: dict, entry: dict) -> None:
    quality["version_evidence_entries"] += 1
    miss_t = int(not entry.get("title"))
    miss_a = int(not entry.get("authors"))
    miss_y = int(entry.get("year") is None)
    etype = entry.get("entry_type") or "unknown"
    is_misc = int(etype == "misc")

    quality["missing_title"] += miss_t
    quality["missing_authors"] += miss_a
    quality["missing_year"] += miss_y
    quality["entry_type_misc"] += is_misc
    quality["entry_types"][etype] = quality["entry_types"].get(etype, 0) + 1

    provider = entry.get("provider") or "unknown"
    fmt = _classify_provider_format(provider)
    fe = entry.get("field_evidence") if isinstance(entry.get("field_evidence"), dict) else {}
    methods = {
        fname: ((fe.get(fname) or {}).get("method") if isinstance(fe.get(fname), dict) else None) or "none"
        for fname in ("title", "authors", "year")
    }
    for fname, method in methods.items():
        quality["field_methods"][fname][method] = quality["field_methods"][fname].get(method, 0) + 1

    for map_name, key in (("by_format", fmt), ("by_provider", provider)):
        _merge_bucket(
            quality[map_name],
            key,
            {
                "entries": 1,
                "missing_title": miss_t,
                "missing_authors": miss_a,
                "missing_year": miss_y,
                "entry_type_misc": is_misc,
                "field_methods": {fname: {method: 1} for fname, method in methods.items()},
            },
        )


def _collect_cohort_bibtex_quality(
    cohort_out_dir: Path,
    ckpt: dict,
    *,
    verify_outputs: bool = False,
) -> dict:
    """Đọc thống kê chất lượng trường BibTeX từ result.json đã xuất của cohort."""
    quality = _empty_bibtex_quality()
    if ckpt.get("status") != "completed" or int(ckpt.get("group_a_versions", 0)) == 0:
        return quality

    run_root_rel = ckpt.get("run_root")
    if not isinstance(run_root_rel, str) or not run_root_rel:
        raise ParseError(f"Thiếu run_root trong checkpoint của {ckpt.get('cohort')}")
    run_root = safe_path(cohort_out_dir, run_root_rel)
    if not run_root.is_dir():
        raise ParseError(f"Thiếu thư mục run_root: {run_root}")

    if verify_outputs:
        checksums_path = run_root / "output_checksums.json"
        if checksums_path.is_symlink() or not checksums_path.is_file():
            raise ParseError(f"Thiếu output_checksums.json trong {run_root}")
        try:
            checksums = json.loads(checksums_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ParseError(f"Hỏng output_checksums.json trong {run_root}: {exc}") from exc
        if not isinstance(checksums, dict) or not checksums:
            raise ParseError(f"output_checksums.json không hợp lệ trong {run_root}")
        for rel, expected_sha in checksums.items():
            if not isinstance(rel, str) or not isinstance(expected_sha, str):
                raise ParseError(f"Mục output_checksums.json không hợp lệ trong {run_root}")
            target = safe_path(run_root, rel)
            if target.is_symlink() or not target.is_file() or _sha256_file(target) != expected_sha:
                raise ParseError(f"Sai checksum đầu ra {rel} trong {run_root}")

    papers_dir = run_root / "papers"
    if not papers_dir.is_dir():
        raise ParseError(f"Thiếu thư mục papers trong {run_root}")
    result_paths = sorted(papers_dir.glob("*/result.json"))
    if not result_paths:
        raise ParseError(f"Không có result.json nào trong {papers_dir}")

    for result_path in result_paths:
        if result_path.is_symlink():
            raise ParseError(f"result.json là symlink không hợp lệ: {result_path}")
        try:
            envelope = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ParseError(f"Hỏng result.json ({result_path}): {exc}") from exc
        if (not isinstance(envelope, dict) or not isinstance(envelope.get("payload"), dict)
                or not isinstance(envelope.get("sha256"), str)):
            raise ParseError(f"Cấu trúc result.json không hợp lệ: {result_path}")
        payload = envelope["payload"]
        if verify_outputs and runner.digest(runner.encoded(payload)) != envelope["sha256"]:
            raise ParseError(f"Sai checksum result.json: {result_path}")

        for row in payload.get("bibtex") or []:
            quality["bibtex_entries"] += 1
            if not row.get("title"):
                quality["bibtex_missing_title"] += 1
            if not row.get("authors"):
                quality["bibtex_missing_authors"] += 1
            if row.get("year") is None:
                quality["bibtex_missing_year"] += 1
            etype = row.get("entry_type") or "unknown"
            if etype == "misc":
                quality["bibtex_entry_type_misc"] += 1
            quality["bibtex_entry_types"][etype] = quality["bibtex_entry_types"].get(etype, 0) + 1

        for ver in payload.get("versions") or []:
            for entry in ver.get("bibliography_evidence") or []:
                _accumulate_entry_quality(quality, entry)

    if verify_outputs and quality["bibtex_entries"] != int(ckpt.get("bibtex_entries", -1)):
        raise ParseError(
            f"Tổng bibtex trong result.json ({quality['bibtex_entries']}) "
            f"không khớp checkpoint ({ckpt.get('bibtex_entries')}) tại {run_root}"
        )
    return quality


def _verify_local_cohort_checkpoint(
    mssv: str,
    cohort_num: int,
    cohort_out_dir: Path,
) -> tuple[dict, list[dict[str, str]], dict]:
    """Xác minh checkpoint và toàn bộ output cục bộ của một cohort (không chạm nguồn)."""
    cohort_label = f"cohort_{cohort_num:04d}"
    checkpoint_path = cohort_out_dir / "qa_checkpoint.json"
    if checkpoint_path.is_symlink() or not checkpoint_path.is_file():
        raise ParseError(f"Thiếu checkpoint cục bộ cho {mssv} {cohort_label}: {checkpoint_path}")
    try:
        ckpt = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ParseError(f"Checkpoint cục bộ bị hỏng ({checkpoint_path}): {exc}") from exc
    if not isinstance(ckpt, dict):
        raise ParseError(f"Checkpoint cục bộ không phải JSON object: {checkpoint_path}")
    if (ckpt.get("mssv") != mssv or ckpt.get("cohort") != cohort_label
            or ckpt.get("cohort_number") != cohort_num):
        raise ParseError(f"Checkpoint không khớp danh tính {mssv}/{cohort_label}: {checkpoint_path}")

    status = ckpt.get("status")
    if status == "blocked":
        return dict(ckpt), [], _empty_bibtex_quality()
    if status != "completed":
        raise ParseError(f"Trạng thái checkpoint không hợp lệ ({status}) tại {checkpoint_path}")

    notes_rel = ckpt.get("notes_csv_relpath")
    notes_sha = ckpt.get("notes_csv_sha256")
    if (not isinstance(notes_rel, str) or not isinstance(notes_sha, str)
            or not re.fullmatch(r"[0-9a-f]{64}", notes_sha)):
        raise ParseError(f"Checkpoint thiếu metadata notes_csv hợp lệ: {checkpoint_path}")
    notes_path = safe_path(cohort_out_dir, notes_rel)
    if notes_path.is_symlink() or not notes_path.is_file() or _sha256_file(notes_path) != notes_sha:
        raise ParseError(f"Sai checksum hoặc thiếu notes CSV cho {mssv} {cohort_label}: {notes_path}")

    raw_rows = _read_notes_csv(notes_path)
    counts = Counter(row.get("status", "") for row in raw_rows)
    if (len(raw_rows) != int(ckpt.get("group_a_versions", -1))
            or counts.get("converted", 0) != int(ckpt.get("converted", -1))
            or counts.get("bbl_fallback", 0) != int(ckpt.get("bbl_fallback", -1))
            or counts.get("not_converted", 0) != int(ckpt.get("not_converted", -1))):
        raise ParseError(f"Số liệu notes CSV không khớp checkpoint cho {mssv} {cohort_label}")

    parquet_rel = ckpt.get("bibtex_parquet_relpath")
    parquet_sha = ckpt.get("bibtex_parquet_sha256")
    if int(ckpt.get("group_a_versions", 0)) > 0:
        if (not isinstance(parquet_rel, str) or not isinstance(parquet_sha, str)
                or not re.fullmatch(r"[0-9a-f]{64}", parquet_sha)):
            raise ParseError(f"Checkpoint thiếu metadata bibtex parquet hợp lệ: {checkpoint_path}")
        parquet_path = safe_path(cohort_out_dir, parquet_rel)
        if parquet_path.is_symlink() or not parquet_path.is_file() or _sha256_file(parquet_path) != parquet_sha:
            raise ParseError(f"Sai checksum hoặc thiếu bibtex parquet cho {mssv} {cohort_label}: {parquet_path}")
    elif parquet_rel is not None:
        if not isinstance(parquet_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", parquet_sha):
            raise ParseError(f"Checkpoint có bibtex_parquet_sha256 không hợp lệ: {checkpoint_path}")
        parquet_path = safe_path(cohort_out_dir, parquet_rel)
        if parquet_path.is_symlink() or not parquet_path.is_file() or _sha256_file(parquet_path) != parquet_sha:
            raise ParseError(f"Sai checksum bibtex parquet cho {mssv} {cohort_label}: {parquet_path}")

    quality = _collect_cohort_bibtex_quality(cohort_out_dir, ckpt, verify_outputs=True)
    result = dict(ckpt)
    result["reused"] = True
    return result, [dict(row, mssv=mssv) for row in raw_rows], quality


def _summarize_member(
    mssv: str,
    archive_layout: str,
    cohorts: list[dict],
    rows: list[dict[str, str]],
    wall_seconds: float,
    bibtex_quality: dict | None = None,
) -> dict:
    blocked = [
        {"cohort": c["cohort"], "cohort_number": c["cohort_number"], "reason": c.get("reason", "")}
        for c in cohorts if c["status"] == "blocked"
    ]
    completed = [c for c in cohorts if c["status"] == "completed"]
    norm_reasons = Counter(
        normalize_not_converted_reason(r.get("reason", ""), r.get("bbl_path", ""))
        for r in rows if r.get("status") == "not_converted"
    )
    raw_reasons = Counter(
        r.get("reason", "") for r in rows if r.get("status") == "not_converted"
    )
    return {
        "mssv": mssv,
        "archive_layout": archive_layout,
        "cohorts_requested": len(cohorts),
        "cohorts_completed": len(completed),
        "cohorts_reused": sum(1 for c in completed if c.get("reused")),
        "cohorts_blocked": len(blocked),
        "blocked_cohorts": blocked,
        "group_a_versions": sum(int(c.get("group_a_versions", 0)) for c in completed),
        "converted": sum(int(c.get("converted", 0)) for c in completed),
        "bbl_fallback": sum(int(c.get("bbl_fallback", 0)) for c in completed),
        "not_converted": sum(int(c.get("not_converted", 0)) for c in completed),
        "bibtex_entries": sum(int(c.get("bibtex_entries", 0)) for c in completed),
        "note_entries_total": sum(int(c.get("note_entries_total", 0)) for c in completed),
        "not_converted_reasons": dict(norm_reasons.most_common()),
        "not_converted_reasons_raw": dict(raw_reasons.most_common()),
        "bibtex_quality": bibtex_quality if bibtex_quality is not None else _empty_bibtex_quality(),
        "wall_seconds": round(wall_seconds, 4),
        "cohorts": cohorts,
    }


def _render_jupyter_book_note_vi(group_summary: dict) -> str:
    totals = group_summary["totals"]
    lines = [
        "## Xử lý tệp `.bbl` cho Nhóm A (bài không có `.bib` và không có `\\bibitem` trong `.tex`)",
        "",
        "Đối với các phiên bản chỉ có tệp `.bbl` (không có `.bib` và không chứa `\\bibitem`/`thebibliography` đang hoạt động trong mã nguồn `.tex`), "
        "nhóm giữ nguyên tệp `.bbl` gốc và chạy bộ đọc `parse_bbl(..., enriched=True)` dùng chung cho cả hai layout (`corpus` và `artifact`). "
        "Các phiên bản dựng được cây TeX giữ trạng thái `converted`; các phiên bản lỗi phần thân TeX nhưng xác định duy nhất một `.bbl` (hoặc khớp duy nhất stem `document_root`) được cứu ở trạng thái `bbl_fallback` để không mất nguồn tham khảo; các ca mơ hồ, thiếu bằng chứng hoặc `.bbl` không đọc được giữ trạng thái `not_converted` kèm lý do trong `bbl_conversion_notes.csv`.",
        "",
        "| MSSV | Cohort hoàn tất | Cohort blocked | Phiên bản Nhóm A | converted | bbl_fallback | not_converted | Entry BibTeX |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for mssv in sorted(group_summary["members"]):
        m = group_summary["members"][mssv]
        lines.append(
            f"| {mssv} | {m['cohorts_completed']}/{m['cohorts_requested']} | {m['cohorts_blocked']} | "
            f"{m['group_a_versions']} | {m['converted']} | {m['bbl_fallback']} | {m['not_converted']} | {m['bibtex_entries']} |"
        )
    lines.append(
        f"| **Tổng** | **{totals['cohorts_completed']}/{totals['cohorts_requested']}** | **{totals['cohorts_blocked']}** | "
        f"**{totals['group_a_versions']}** | **{totals['converted']}** | **{totals['bbl_fallback']}** | **{totals['not_converted']}** | **{totals['bibtex_entries']}** |"
    )
    quality = group_summary.get("bibtex_quality") or {}
    ev_total = quality.get("version_evidence_entries", 0)
    if ev_total:
        lines.extend([
            "",
            f"**Chất lượng trường BibTeX (trên {ev_total} entry bằng chứng theo phiên bản):** "
            f"thiếu `title` {quality.get('missing_title', 0)}, "
            f"thiếu `authors` {quality.get('missing_authors', 0)}, "
            f"thiếu `year` {quality.get('missing_year', 0)}, "
            f"`entry_type=misc` {quality.get('entry_type_misc', 0)}.",
        ])
    top_reasons = list(group_summary["not_converted_reasons"].items())[:5]
    if top_reasons:
        lines.extend(["", "**Các lý do `not_converted` phổ biến:**", ""])
        for reason, count in top_reasons:
            lines.append(f"- `{reason}`: {count}")
    if group_summary["blocked_cohorts"]:
        lines.extend(["", f"**Cohort `blocked`:** {len(group_summary['blocked_cohorts'])} cohort (xem chi tiết trong `group_summary.json`)."])
    lines.append("")
    return "\n".join(lines)


def _write_group_outputs(
    target_dir: Path,
    *,
    code_fp: str,
    started: float,
    member_summaries: dict[str, dict],
    all_notes: list[dict[str, str]],
    group_norm_reasons: Counter[str],
    group_raw_reasons: Counter[str],
    all_blocked: list[dict],
    group_quality: dict,
) -> dict:
    group_dir = target_dir / "group"
    group_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write(group_dir / "bbl_conversion_notes.csv", _render_group_notes_csv(all_notes))

    totals = {
        "cohorts_requested": sum(m["cohorts_requested"] for m in member_summaries.values()),
        "cohorts_completed": sum(m["cohorts_completed"] for m in member_summaries.values()),
        "cohorts_reused": sum(m["cohorts_reused"] for m in member_summaries.values()),
        "cohorts_blocked": sum(m["cohorts_blocked"] for m in member_summaries.values()),
        "group_a_versions": sum(m["group_a_versions"] for m in member_summaries.values()),
        "converted": sum(m["converted"] for m in member_summaries.values()),
        "bbl_fallback": sum(m["bbl_fallback"] for m in member_summaries.values()),
        "not_converted": sum(m["not_converted"] for m in member_summaries.values()),
        "bibtex_entries": sum(m["bibtex_entries"] for m in member_summaries.values()),
        "note_entries_total": sum(m["note_entries_total"] for m in member_summaries.values()),
    }
    group_summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "code_fingerprint": code_fp,
        "wall_seconds": round(time.perf_counter() - started, 4),
        "members": member_summaries,
        "totals": totals,
        "bibtex_quality": group_quality,
        "blocked_cohorts": all_blocked,
        "not_converted_reasons": dict(group_norm_reasons.most_common()),
        "not_converted_reasons_raw": dict(group_raw_reasons.most_common()),
    }
    _atomic_write(group_dir / "group_summary.json", runner.encoded(group_summary))
    _atomic_write(
        group_dir / "jupyter_book_note_vi.md",
        _render_jupyter_book_note_vi(group_summary).encode("utf-8"),
    )
    return group_summary


def aggregate_bbl_qa(
    output: Path | str,
    *,
    aggregate_output: Path | str | None = None,
    sources: dict[str, Path | str] | None = None,
    cohorts: str | list[str] | None = None,
    limit_cohorts: int | None = None,
    config_path: Path | None = None,
    progress_callback=None,
) -> dict:
    """Dựng <MSSV>/summary.json và <output>/group/* chỉ từ checkpoint/output local đã xác minh checksum."""
    if limit_cohorts is not None and (type(limit_cohorts) is not int or limit_cohorts <= 0):
        raise ParseError("--limit-cohorts phải là số nguyên dương")

    started = time.perf_counter()
    output_dir = Path(output).resolve()
    target_dir = Path(aggregate_output).resolve() if aggregate_output is not None else output_dir
    code_root = Path(__file__).resolve().parents[2]
    if output_dir.is_relative_to(code_root) or target_dir.is_relative_to(code_root):
        raise ParseError("Thư mục output phải nằm ngoài repository mã nguồn")
    if output_dir.is_symlink() or not output_dir.is_dir():
        raise ParseError(f"Thư mục output không tồn tại hoặc không hợp lệ: {output}")

    assignments = member_cohort_assignments(config_path)
    if sources:
        for mssv in sources:
            if mssv not in assignments:
                raise ParseError(f"MSSV không có trong cấu hình: {mssv}")
        selected_mssvs = list(sources.keys())
    else:
        selected_mssvs = [
            mssv for mssv in assignments
            if (output_dir / mssv).is_dir() and not (output_dir / mssv).is_symlink()
        ]
        if not selected_mssvs:
            raise ParseError(f"Không tìm thấy thư mục MSSV hợp lệ trong {output_dir}")

    cohort_filter = parse_cohort_spec(cohorts)
    target_dir.mkdir(parents=True, exist_ok=True)
    code_fp = _code_fingerprint()

    all_notes: list[dict[str, str]] = []
    member_summaries: dict[str, dict] = {}
    group_norm_reasons: Counter[str] = Counter()
    group_raw_reasons: Counter[str] = Counter()
    all_blocked: list[dict] = []
    group_quality = _empty_bibtex_quality()

    for mssv in selected_mssvs:
        member_started = time.perf_counter()
        member_dir = output_dir / mssv
        if member_dir.is_symlink() or not member_dir.is_dir():
            raise ParseError(f"Thiếu thư mục kết quả cho MSSV {mssv}: {member_dir}")
        member_cohorts = assignments[mssv]["cohorts"]
        if cohort_filter is not None:
            member_cohorts = [(num, ids) for num, ids in member_cohorts if num in cohort_filter]
        if limit_cohorts is not None:
            member_cohorts = member_cohorts[:limit_cohorts]

        cohort_records: list[dict] = []
        member_rows: list[dict[str, str]] = []
        member_quality = _empty_bibtex_quality()
        archive_layout = None
        for cohort_num, _ in member_cohorts:
            cohort_out_dir = member_dir / f"cohort_{cohort_num:04d}"
            ckpt, rows, cohort_quality = _verify_local_cohort_checkpoint(mssv, cohort_num, cohort_out_dir)
            if archive_layout is None and ckpt.get("archive_layout") in {"corpus", "artifact"}:
                archive_layout = ckpt["archive_layout"]
            cohort_records.append(ckpt)
            member_rows.extend(rows)
            _merge_bibtex_quality(member_quality, cohort_quality)
            if progress_callback is not None:
                progress_callback(ckpt)

        if archive_layout is None:
            archive_layout = "corpus"
        summary = _summarize_member(
            mssv,
            archive_layout,
            cohort_records,
            member_rows,
            time.perf_counter() - member_started,
            bibtex_quality=member_quality,
        )
        _atomic_write(target_dir / mssv / "summary.json", runner.encoded(summary))
        member_summaries[mssv] = {k: v for k, v in summary.items() if k != "cohorts"}
        all_notes.extend(member_rows)
        _merge_bibtex_quality(group_quality, member_quality)
        group_norm_reasons.update(summary["not_converted_reasons"])
        group_raw_reasons.update(summary["not_converted_reasons_raw"])
        for blk in summary["blocked_cohorts"]:
            all_blocked.append({"mssv": mssv, **blk})

    return _write_group_outputs(
        target_dir,
        code_fp=code_fp,
        started=started,
        member_summaries=member_summaries,
        all_notes=all_notes,
        group_norm_reasons=group_norm_reasons,
        group_raw_reasons=group_raw_reasons,
        all_blocked=all_blocked,
        group_quality=group_quality,
    )


def run_bbl_qa(
    sources: dict[str, Path | str] | None,
    output: Path | str,
    *,
    scratch: Path | str | None = None,
    cohorts: str | list[str] | None = None,
    limit_cohorts: int | None = None,
    config_path: Path | None = None,
    progress_callback=None,
    aggregate_only: bool = False,
    aggregate_output: Path | str | None = None,
) -> dict:
    """Chạy convert BBL -> BibTeX cho Nhóm A trên các nguồn MSSV=DIR (hoặc chỉ gộp từ checkpoint)."""
    if aggregate_only:
        return aggregate_bbl_qa(
            output,
            aggregate_output=aggregate_output,
            sources=sources,
            cohorts=cohorts,
            limit_cohorts=limit_cohorts,
            config_path=config_path,
            progress_callback=progress_callback,
        )
    if aggregate_output is not None:
        raise ParseError("--aggregate-output chỉ dùng cùng --aggregate-only")
    if not sources:
        raise ParseError("Phải cung cấp ít nhất một --source MSSV=DIR")
    if limit_cohorts is not None and (type(limit_cohorts) is not int or limit_cohorts <= 0):
        raise ParseError("--limit-cohorts phải là số nguyên dương")

    started = time.perf_counter()
    output_dir = Path(output).resolve()
    scratch_dir = (
        Path(scratch).resolve()
        if scratch is not None
        else output_dir.with_name(output_dir.name + "_scratch")
    )
    code_root = Path(__file__).resolve().parents[2]
    if output_dir.is_relative_to(code_root) or scratch_dir.is_relative_to(code_root):
        raise ParseError("Thư mục output và scratch phải nằm ngoài repository mã nguồn")
    if output_dir.is_relative_to(scratch_dir) or scratch_dir.is_relative_to(output_dir):
        raise ParseError("Thư mục output và scratch phải tách biệt nhau")

    resolved_sources: dict[str, Path] = {}
    assignments = member_cohort_assignments(config_path)
    for mssv, raw_dir in sources.items():
        if mssv not in assignments:
            raise ParseError(f"MSSV không có trong cấu hình: {mssv}")
        src_dir = Path(raw_dir).resolve()
        if src_dir.is_symlink() or not src_dir.is_dir():
            raise ParseError(f"Thư mục nguồn không tồn tại hoặc không hợp lệ ({mssv}): {raw_dir}")
        if (output_dir.is_relative_to(src_dir) or src_dir.is_relative_to(output_dir)
                or scratch_dir.is_relative_to(src_dir) or src_dir.is_relative_to(scratch_dir)):
            raise ParseError("Thư mục output và scratch phải nằm ngoài thư mục nguồn")
        resolved_sources[mssv] = src_dir

    cohort_filter = parse_cohort_spec(cohorts)
    output_dir.mkdir(parents=True, exist_ok=True)
    scratch_dir.mkdir(parents=True, exist_ok=True)
    code_fp = _code_fingerprint()

    all_notes: list[dict[str, str]] = []
    member_summaries: dict[str, dict] = {}
    group_norm_reasons: Counter[str] = Counter()
    group_raw_reasons: Counter[str] = Counter()
    all_blocked: list[dict] = []
    group_quality = _empty_bibtex_quality()

    for mssv, src_dir in resolved_sources.items():
        member_started = time.perf_counter()
        require_artifacts = _source_uses_artifacts(src_dir)
        archive_layout = "artifact" if require_artifacts else "corpus"
        member_cohorts = assignments[mssv]["cohorts"]
        if cohort_filter is not None:
            member_cohorts = [(num, ids) for num, ids in member_cohorts if num in cohort_filter]
        if limit_cohorts is not None:
            member_cohorts = member_cohorts[:limit_cohorts]

        cohort_records: list[dict] = []
        member_rows: list[dict[str, str]] = []
        member_quality = _empty_bibtex_quality()
        for cohort_num, expected_ids in member_cohorts:
            ckpt, rows = _process_cohort(
                mssv=mssv,
                cohort_num=cohort_num,
                expected_ids=expected_ids,
                source_dir=src_dir,
                require_artifacts=require_artifacts,
                output_dir=output_dir,
                scratch_dir=scratch_dir,
                code_fp=code_fp,
            )
            cohort_out_dir = output_dir / mssv / f"cohort_{cohort_num:04d}"
            _merge_bibtex_quality(
                member_quality,
                _collect_cohort_bibtex_quality(cohort_out_dir, ckpt, verify_outputs=False),
            )
            cohort_records.append(ckpt)
            member_rows.extend(rows)
            if progress_callback is not None:
                progress_callback(ckpt)

        mssv_scratch = scratch_dir / mssv
        if mssv_scratch.is_dir() and not any(mssv_scratch.iterdir()):
            mssv_scratch.rmdir()

        summary = _summarize_member(
            mssv,
            archive_layout,
            cohort_records,
            member_rows,
            time.perf_counter() - member_started,
            bibtex_quality=member_quality,
        )
        _atomic_write(output_dir / mssv / "summary.json", runner.encoded(summary))
        member_summaries[mssv] = {k: v for k, v in summary.items() if k != "cohorts"}
        all_notes.extend(member_rows)
        _merge_bibtex_quality(group_quality, member_quality)
        group_norm_reasons.update(summary["not_converted_reasons"])
        group_raw_reasons.update(summary["not_converted_reasons_raw"])
        for blk in summary["blocked_cohorts"]:
            all_blocked.append({"mssv": mssv, **blk})

    return _write_group_outputs(
        output_dir,
        code_fp=code_fp,
        started=started,
        member_summaries=member_summaries,
        all_notes=all_notes,
        group_norm_reasons=group_norm_reasons,
        group_raw_reasons=group_raw_reasons,
        all_blocked=all_blocked,
        group_quality=group_quality,
    )
