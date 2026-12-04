"""Kiểm toàn vẹn một phiên bản ``vN``: trạng thái, manifest, tệp nguồn, checksum, BBL và bằng chứng withdrawn.

Thứ tự vi phạm trả về là một phần hợp đồng (báo cáo và test so cả danh sách), nên mỗi
hàm con phát vi phạm theo đúng trình tự kiểm tra ghi trong docstring của nó.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from src.m1.storage.contract import StorageError, VERSION_STATES, _version
from src.m1.storage.safe_io import SHA256_HEX_RE, _inspect_path, _open_and_hash_source_file
from src.m1.validation.models import IntegrityCode, IntegrityViolation

Flag = Callable[..., None]

_SOURCE_SUFFIXES = {".tex", ".bib", ".bbl"}
_BIB_SUFFIXES = {".bib", ".bbl"}


def audit_version_integrity(
    paper_dir: Path,
    arxiv_id: str,
    version_name: str,
    version_record: Dict[str, Any],
) -> List[IntegrityViolation]:
    """Kiểm một phiên bản: tên, ID, trạng thái, thư mục ``vN/`` rồi bất biến riêng của trạng thái."""
    violations: List[IntegrityViolation] = []

    def flag(**fields: Any) -> None:
        """Ghi một vi phạm mức lỗi của phiên bản này."""
        violations.append(IntegrityViolation(
            arxiv_id=arxiv_id, severity="error", version=version_name, **fields))

    # R12: kiểm tra chặt định dạng tên phiên bản bằng _version() trước khi tạo hoặc kiểm tra đường dẫn.
    try:
        _version(version_name)
    except (StorageError, Exception) as exc:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                version=str(version_name),
                expected="valid version name matching v1, v2, ...",
                actual=version_name,
                message=f"Invalid version name format: {exc}",
                code=IntegrityCode.INVALID_VERSION_NAME,
            )
        )
        return violations

    expected_versioned_id = arxiv_id + version_name
    actual_versioned_id = version_record.get("versioned_id")
    if actual_versioned_id != expected_versioned_id:
        flag(
            category="invalid",
            expected=expected_versioned_id,
            actual=actual_versioned_id,
            message=f"Version ID mismatch in manifest: expected {expected_versioned_id}, got {actual_versioned_id}",
            code=IntegrityCode.VERSION_ID_MISMATCH,
        )

    st = version_record.get("status")
    if st not in VERSION_STATES:
        flag(
            category="invalid",
            expected=list(VERSION_STATES),
            actual=st,
            message=f"Unknown version status '{st}'",
            code=IntegrityCode.UNKNOWN_VERSION_STATUS,
        )
        return violations

    version_dir = paper_dir / version_name
    inspected = _inspect_version_dir(flag, paper_dir, version_dir, version_name)
    if inspected is None:
        return violations
    v_exists, v_is_d = inspected

    if st == "success":
        src_st = version_record.get("source_status")
        if src_st != "success":
            flag(
                category="invalid",
                expected="success",
                actual=src_st,
                message="source_status must match status 'success'",
                code=IntegrityCode.SOURCE_STATUS_MISMATCH,
            )
        _audit_source_version(flag, version_dir, version_name, version_record,
                              v_exists=v_exists, v_is_d=v_is_d, bib_only=False)
    elif st == "no_tex_source":
        # Xác thực đầy đủ no_tex_source (R4, R7, R8, R9).
        if not set(version_record.get("files") or []):
            _audit_empty_no_tex(flag, version_dir, version_name, version_record, v_exists=v_exists)
        else:
            _audit_source_version(flag, version_dir, version_name, version_record,
                                  v_exists=v_exists, v_is_d=v_is_d, bib_only=True)
    elif st == "withdrawn_version":
        _audit_withdrawn(flag, arxiv_id, version_dir, version_name, version_record, v_exists=v_exists)
    elif v_exists:
        # Phiên bản chưa kết thúc: thư mục phiên bản KHÔNG được tồn tại trên đĩa.
        flag(
            category="corrupted",
            file_path=str(version_dir),
            expected="no directory for non-terminal version",
            actual="directory exists",
            message=f"Uncommitted or orphaned source directory {version_name}/ exists while status is '{st}'",
            code=IntegrityCode.UNEXPECTED_VERSION_DIR,
        )
    return violations


def _inspect_version_dir(
    flag: Flag, paper_dir: Path, version_dir: Path, version_name: str,
) -> Optional[Tuple[bool, bool]]:
    """Kiểm an toàn ``vN/``: lỗi đọc → symlink → thoát khỏi thư mục bài.

    Trả ``(tồn tại, là thư mục)``; ``None`` khi đã gặp vi phạm phải dừng kiểm phiên bản.
    """
    try:
        v_link, v_is_d, _ = _inspect_path(version_dir)
        v_exists = True
    except FileNotFoundError:
        v_exists, v_link, v_is_d = False, False, False
    except PermissionError as exc:
        flag(
            category="invalid",
            file_path=str(version_dir),
            message=f"Permission denied inspecting version directory {version_name}: {exc}",
            code=IntegrityCode.FILESYSTEM_ERROR,
        )
        return None
    except (OSError, RuntimeError) as exc:
        flag(
            category="invalid",
            file_path=str(version_dir),
            message=f"Filesystem error inspecting version directory {version_name}: {exc}",
            code=IntegrityCode.FILESYSTEM_ERROR,
        )
        return None

    # Từ chối version_dir nếu là symlink (R5, R12: kiểm tra symlink trước resolve để tránh vòng lặp).
    if v_link:
        flag(
            category="corrupted",
            file_path=str(version_dir),
            message=f"Version directory {version_name} is a symbolic link",
            code=IntegrityCode.SYMLINK_VERSION_DIR,
        )
        return None

    # R12: luôn kiểm tra đường dẫn nằm trong phạm vi, dù có tồn tại trên đĩa hay không.
    try:
        if not version_dir.resolve().is_relative_to(paper_dir.resolve()):
            flag(
                category="corrupted",
                file_path=str(version_dir),
                message=f"Version directory {version_name} resolves outside paper directory",
                code=IntegrityCode.PATH_TRAVERSAL,
            )
            return None
    except (OSError, RuntimeError) as exc:
        flag(
            category="corrupted",
            file_path=str(version_dir),
            message=f"Filesystem error resolving version directory {version_name}: {exc}",
            code=IntegrityCode.FILESYSTEM_ERROR,
        )
        return None
    return v_exists, v_is_d


def _audit_source_version(
    flag: Flag,
    version_dir: Path,
    version_name: str,
    version_record: Dict[str, Any],
    *,
    v_exists: bool,
    v_is_d: bool,
    bib_only: bool,
) -> None:
    """Phiên bản có tệp nguồn: ``success`` (``bib_only=False``) hoặc ``no_tex_source`` chỉ có bib.

    Trình tự: thư mục ``vN/`` → danh sách tệp → checksum trong manifest → duyệt đĩa →
    đối chiếu tệp/checksum → ``kept_bytes`` → ``completed_at``.
    """
    if not v_exists:
        if bib_only:
            flag(
                category="missing",
                file_path=str(version_dir),
                message=f"Source directory {version_name}/ missing for bib-only no_tex_source",
                code=IntegrityCode.MISSING_SOURCE_DIR,
            )
        else:
            flag(
                category="missing",
                file_path=str(version_dir),
                expected="directory",
                actual="missing",
                message=f"Source directory {version_name}/ is missing for status 'success'",
                code=IntegrityCode.MISSING_SOURCE_DIR,
            )
        return

    if not v_is_d:
        detail = {} if bib_only else {"expected": "directory", "actual": "file"}
        flag(
            category="corrupted",
            file_path=str(version_dir),
            **detail,
            message=f"Source path {version_name} is not a directory",
            code=IntegrityCode.NON_DIR_SOURCE_PATH,
        )
        return

    # Xác minh tệp và metadata checksum trong manifest (R3).
    if bib_only:
        expected_files = set(version_record.get("files") or [])
        # Mọi tệp trong manifest bắt buộc phải có đuôi .bib hoặc .bbl.
        for f in expected_files:
            if Path(f).suffix.lower() not in _BIB_SUFFIXES:
                flag(
                    category="invalid",
                    expected=".bib or .bbl file",
                    actual=Path(f).suffix.lower(),
                    message=f"no_tex_source cannot contain non-.bib file '{f}' in files list",
                    code=IntegrityCode.NON_BIB_IN_NO_TEX,
                )
    else:
        raw_files = version_record.get("files")
        if not isinstance(raw_files, list) or not raw_files:
            flag(
                category="invalid",
                message="Version marked 'success' must have non-empty files list in manifest",
                code=IntegrityCode.MISSING_FILES_LIST,
            )
            expected_files = set()
        else:
            expected_files = set(raw_files)

    expected_checksums = _manifest_checksums(flag, version_dir, version_record, expected_files,
                                             bib_only=bib_only)
    actual_files, actual_checksums, total_bytes, has_tex, traversal_failed = _scan_source_tree(
        flag, version_dir, version_name, bib_only=bib_only)

    if traversal_failed:
        flag(
            category="corrupted",
            file_path=str(version_dir),
            message=f"Filesystem traversal failed to inspect full subtree of {version_name}/",
            code=IntegrityCode.FILESYSTEM_TRAVERSAL_ERROR,
        )

    if not bib_only and not has_tex:
        flag(
            category="invalid",
            expected="at least one .tex file",
            actual="no .tex files found",
            message="Version marked 'success' must contain at least one .tex file",
            code=IntegrityCode.NO_TEX_IN_SUCCESS,
        )

    # Kiểm tra tệp bị thiếu trên đĩa (R3).
    missing_files = expected_files - actual_files
    if missing_files:
        label = "Expected bib files" if bib_only else "Expected files"
        flag(
            category="missing",
            expected=sorted(missing_files),
            actual="not on disk",
            message=f"{label} missing from {version_name}/: {sorted(missing_files)}",
            code=IntegrityCode.MISSING_SOURCE_FILES,
        )

    # Kiểm tra tệp thừa ngoài quản lý trên đĩa (R3).
    extra_files = actual_files - expected_files
    if extra_files:
        flag(
            category="unmanaged",
            expected="files recorded in manifest",
            actual=sorted(extra_files),
            message=f"Unmanaged files found in {version_name}/: {sorted(extra_files)}",
            code=IntegrityCode.UNMANAGED_SOURCE_FILES,
        )

    # Kiểm tra checksum của các tệp dự kiến đang có (R3).
    for fname in sorted(expected_files & actual_files):
        if fname in expected_checksums and fname in actual_checksums:
            exp_sha = expected_checksums[fname]
            act_sha = actual_checksums[fname]
            if act_sha != exp_sha:
                flag(
                    category="corrupted",
                    file_path=str(version_dir / fname),
                    expected=exp_sha,
                    actual=act_sha,
                    message=f"SHA-256 checksum mismatch for {version_name}/{fname}",
                    code=IntegrityCode.CHECKSUM_MISMATCH,
                )

    # Kiểm tra kept_bytes (R7).
    if "kept_bytes" not in version_record or version_record["kept_bytes"] is None:
        scope = f"bib-only no_tex_source in {version_name}" if bib_only else f"terminal version {version_name}"
        flag(
            category="incomplete",
            expected="non-null integer",
            actual=None,
            message=f"Missing or null kept_bytes for {scope}",
            code=IntegrityCode.MISSING_KEPT_BYTES,
        )
    else:
        exp_kept = version_record["kept_bytes"]
        if type(exp_kept) is not int or isinstance(exp_kept, bool):
            flag(
                category="invalid",
                expected="exact integer type (reject bool)",
                actual=type(exp_kept).__name__,
                message=f"kept_bytes must be exact integer (got {type(exp_kept).__name__}: {exp_kept!r})",
                code=IntegrityCode.INVALID_KEPT_BYTES,
            )
        elif exp_kept < 0:
            flag(
                category="invalid",
                expected="non-negative integer",
                actual=exp_kept,
                message=f"kept_bytes cannot be negative (got {exp_kept})",
                code=IntegrityCode.NEGATIVE_KEPT_BYTES,
            )
        elif exp_kept != total_bytes:
            flag(
                category="corrupted",
                expected=exp_kept,
                actual=total_bytes,
                message=f"Kept bytes mismatch for {version_name}: expected {exp_kept}, got {total_bytes}",
                code=IntegrityCode.KEPT_BYTES_MISMATCH,
            )

    if not version_record.get("completed_at"):
        flag(
            category="incomplete",
            expected="ISO-8601 timestamp",
            actual=None,
            message=f"Missing completed_at timestamp for terminal version {version_name}",
            code=IntegrityCode.MISSING_COMPLETED_AT,
        )


def _manifest_checksums(
    flag: Flag,
    version_dir: Path,
    version_record: Dict[str, Any],
    expected_files: Set[str],
    *,
    bib_only: bool,
) -> Dict[str, Any]:
    """Kiểm ``file_checksums``: kiểu dict → định dạng SHA-256 → khớp một-một với ``files`` (R3)."""
    raw_checksums = version_record.get("file_checksums")
    if not isinstance(raw_checksums, dict):
        flag(
            category="invalid",
            message="file_checksums must be a dictionary in manifest",
            code=IntegrityCode.FILE_CHECKSUMS_NOT_DICT,
        )
        expected_checksums: Dict[str, Any] = {}
    else:
        expected_checksums = raw_checksums

    for fname, sha in expected_checksums.items():
        if not isinstance(sha, str) or not SHA256_HEX_RE.match(sha):
            flag(
                category="invalid",
                file_path=str(version_dir / str(fname)),
                expected="64-character lowercase hex string",
                actual=sha,
                message=f"Malformed SHA-256 checksum for {fname}: '{sha}'",
                code=IntegrityCode.MALFORMED_CHECKSUM,
            )

    missing_checksums = expected_files - set(expected_checksums.keys())
    if missing_checksums:
        scope = "every .bib file" if bib_only else "every file"
        flag(
            category="incomplete",
            expected=f"SHA-256 checksum for {scope} in files list",
            actual=sorted(missing_checksums),
            message=f"Files missing checksum entries in manifest: {sorted(missing_checksums)}",
            code=IntegrityCode.MISSING_CHECKSUM_ENTRIES,
        )

    unexpected_checksums = set(expected_checksums.keys()) - expected_files
    if unexpected_checksums:
        flag(
            category="invalid",
            expected="checksums only for files in files list",
            actual=sorted(unexpected_checksums),
            message=f"Unexpected checksum entries in manifest not in files list: {sorted(unexpected_checksums)}",
            code=IntegrityCode.UNEXPECTED_CHECKSUM_ENTRIES,
        )
    return expected_checksums


def _scan_source_tree(
    flag: Flag, version_dir: Path, version_name: str, *, bib_only: bool,
) -> Tuple[Set[str], Dict[str, str], int, bool, bool]:
    """Duyệt ``vN/`` không theo symlink, băm từng tệp qua descriptor (R4, R5, R8, R9).

    Trả ``(tệp thấy, checksum, tổng byte, có .tex, duyệt lỗi)``.
    """
    actual_files: Set[str] = set()
    actual_checksums: Dict[str, str] = {}
    total_bytes = 0
    has_tex = False
    traversal_failed = False

    def walk_onerror(err: OSError) -> None:
        nonlocal traversal_failed
        traversal_failed = True
        flag(
            category="corrupted",
            file_path=str(getattr(err, "filename", version_dir)),
            message=f"Filesystem traversal error: {err}",
            code=IntegrityCode.FILESYSTEM_TRAVERSAL_ERROR,
        )

    try:
        for root, dirs, files in os.walk(version_dir, followlinks=False, onerror=walk_onerror):
            root_path = Path(root)
            try:
                r_link, _, _ = _inspect_path(root_path)
            except (PermissionError, OSError, RuntimeError) as exc:
                flag(
                    category="corrupted",
                    file_path=str(root_path),
                    message=f"Filesystem error inspecting directory {root_path}: {exc}",
                    code=IntegrityCode.FILESYSTEM_ERROR,
                )
                dirs.clear()
                continue

            if r_link:
                flag(
                    category="corrupted",
                    file_path=str(root_path),
                    message=f"Directory {root_path} is a symbolic link",
                    code=IntegrityCode.SYMLINK_VERSION_DIR,
                )
                dirs.clear()
                continue

            # Loại khỏi lượt quét và báo cáo thư mục con là symlink; không đi vào.
            symlink_dirs = []
            for d in list(dirs):
                dpath = root_path / d
                try:
                    d_link, _, _ = _inspect_path(dpath)
                    if d_link:
                        symlink_dirs.append(d)
                except (PermissionError, OSError, RuntimeError) as exc:
                    flag(
                        category="corrupted",
                        file_path=str(dpath),
                        message=f"Filesystem error inspecting subdirectory {d}: {exc}",
                        code=IntegrityCode.FILESYSTEM_ERROR,
                    )
                    dirs.remove(d)

            for d in symlink_dirs:
                flag(
                    category="corrupted",
                    file_path=str(root_path / d),
                    message=f"Subdirectory {d} is a symbolic link",
                    code=IntegrityCode.SYMLINK_SUBDIR,
                )
                dirs.remove(d)

            for fname in sorted(files):
                fpath = root_path / fname
                try:
                    rel_posix = fpath.relative_to(version_dir).as_posix()
                except ValueError:
                    flag(
                        category="corrupted",
                        file_path=str(fpath),
                        message=f"Path {fpath} outside version dir",
                        code=IntegrityCode.PATH_TRAVERSAL,
                    )
                    continue

                try:
                    f_link, _, _ = _inspect_path(fpath)
                except (PermissionError, OSError, RuntimeError) as exc:
                    flag(
                        category="corrupted",
                        file_path=str(fpath),
                        message=f"Filesystem error inspecting file {rel_posix}: {exc}",
                        code=IntegrityCode.FILESYSTEM_ERROR,
                    )
                    actual_files.add(rel_posix)
                    continue

                # Từ chối ngay tệp symlink; không theo liên kết hoặc mở tệp (R5).
                if f_link:
                    flag(
                        category="corrupted",
                        file_path=str(fpath),
                        message=f"Source file {rel_posix} is a symbolic link",
                        code=IntegrityCode.SYMLINK_SOURCE_FILE,
                    )
                    actual_files.add(rel_posix)
                    continue

                # Kiểm tra đường dẫn vẫn nằm trong version_dir (R5).
                try:
                    if not fpath.resolve().is_relative_to(version_dir.resolve()):
                        flag(
                            category="corrupted",
                            file_path=str(fpath),
                            message=f"Source file {rel_posix} resolves outside version directory",
                            code=IntegrityCode.PATH_TRAVERSAL,
                        )
                        continue
                except (OSError, RuntimeError) as exc:
                    flag(
                        category="corrupted",
                        file_path=str(fpath),
                        message=f"Filesystem error resolving {rel_posix}: {exc}",
                        code=IntegrityCode.FILESYSTEM_ERROR,
                    )
                    continue

                suffix = fpath.suffix.lower()
                if bib_only and suffix not in _BIB_SUFFIXES:
                    flag(
                        category="invalid",
                        file_path=str(fpath),
                        expected=[".bib", ".bbl"],
                        actual=suffix,
                        message=f"no_tex_source cannot contain non-.bib file '{rel_posix}' (found '{suffix}')",
                        code=IntegrityCode.NON_BIB_IN_NO_TEX,
                    )
                elif not bib_only and suffix not in _SOURCE_SUFFIXES:
                    flag(
                        category="invalid",
                        file_path=str(fpath),
                        expected=[".tex", ".bib", ".bbl"],
                        actual=suffix,
                        message=f"Forbidden source file extension '{suffix}' in {rel_posix}",
                        code=IntegrityCode.FORBIDDEN_SOURCE_EXTENSION,
                    )
                if suffix == ".tex":
                    has_tex = True

                # Mở tệp và tính hash an toàn thông qua descriptor (R9).
                sha, fstat_res, err_msg = _open_and_hash_source_file(fpath)
                if err_msg or fstat_res is None or sha is None:
                    flag(
                        category="corrupted",
                        file_path=str(fpath),
                        message=f"Source file {rel_posix} validation failed: {err_msg}",
                        code=IntegrityCode.SOURCE_VALIDATION_FAILED,
                    )
                    actual_files.add(rel_posix)
                    continue

                actual_files.add(rel_posix)
                actual_checksums[rel_posix] = sha
                total_bytes += fstat_res.st_size
    except OSError as exc:
        flag(
            category="corrupted",
            file_path=str(version_dir),
            message=f"Filesystem error traversing {version_name}/: {exc}",
            code=IntegrityCode.FILESYSTEM_TRAVERSAL_ERROR,
        )
    return actual_files, actual_checksums, total_bytes, has_tex, traversal_failed


def _audit_empty_no_tex(
    flag: Flag, version_dir: Path, version_name: str, version_record: Dict[str, Any], *, v_exists: bool,
) -> None:
    """``no_tex_source`` rỗng: không có ``vN/``, không checksum, ``kept_bytes`` đúng số nguyên 0 (R7)."""
    if v_exists:
        flag(
            category="unmanaged",
            file_path=str(version_dir),
            expected="directory should not exist for empty no_tex_source",
            actual="directory exists",
            message=f"Unexpected version directory {version_name}/ for empty no_tex_source",
            code=IntegrityCode.UNEXPECTED_VERSION_DIR,
        )
    if version_record.get("file_checksums"):
        flag(
            category="invalid",
            message="Empty no_tex_source must not have file_checksums",
            code=IntegrityCode.UNEXPECTED_CHECKSUM_ENTRIES,
        )
    if "kept_bytes" not in version_record or version_record["kept_bytes"] is None:
        flag(
            category="incomplete",
            expected=0,
            actual=None,
            message=f"Missing or null kept_bytes for empty no_tex_source in {version_name}",
            code=IntegrityCode.MISSING_KEPT_BYTES,
        )
    else:
        exp_kept = version_record["kept_bytes"]
        if type(exp_kept) is not int or isinstance(exp_kept, bool) or exp_kept != 0:
            flag(
                category="invalid",
                expected=0,
                actual=exp_kept,
                message=f"Empty no_tex_source must have exact integer kept_bytes=0, got {exp_kept!r}",
                code=IntegrityCode.NONZERO_KEPT_BYTES_EMPTY,
            )


def _audit_withdrawn(
    flag: Flag,
    arxiv_id: str,
    version_dir: Path,
    version_name: str,
    version_record: Dict[str, Any],
    *,
    v_exists: bool,
) -> None:
    """Phiên bản bị rút: bằng chứng hợp lệ, không có tệp, ``kept_bytes=0`` và có ``completed_at``."""
    evidence = version_record.get("withdrawal_evidence")
    detail = evidence.get("details") if isinstance(evidence, dict) else None
    try:
        from src.m1.validation.withdrawal_evidence import confirmed_withdrawal
        valid_withdrawal_evidence = (
            isinstance(evidence, dict)
            and evidence.get("classification") == "withdrawn_version"
            and evidence.get("original_http_status") == 404
            and confirmed_withdrawal(detail, arxiv_id, version_name)
        )
    except (ImportError, TypeError, ValueError):
        valid_withdrawal_evidence = False
    if not valid_withdrawal_evidence:
        flag(
            category="invalid",
            expected="version-scoped official withdrawal evidence",
            actual=evidence,
            message=f"Missing or invalid withdrawal evidence for {version_name}",
            code=IntegrityCode.WITHDRAWAL_EVIDENCE_INVALID,
        )
    if v_exists:
        flag(
            category="unmanaged",
            file_path=str(version_dir),
            expected="directory should not exist for withdrawn_version",
            actual="directory exists",
            message=f"Unexpected version directory {version_name}/ for withdrawn_version",
            code=IntegrityCode.UNEXPECTED_VERSION_DIR,
        )
    raw_files = version_record.get("files") or []
    if raw_files:
        flag(
            category="invalid",
            expected=[],
            actual=raw_files,
            message="Withdrawn version must have empty files list",
            code=IntegrityCode.UNEXPECTED_SOURCE_FILES,
        )
    if version_record.get("file_checksums") or {}:
        flag(
            category="invalid",
            message="Withdrawn version must not have file_checksums",
            code=IntegrityCode.UNEXPECTED_CHECKSUM_ENTRIES,
        )
    if "kept_bytes" not in version_record or version_record["kept_bytes"] is None:
        flag(
            category="incomplete",
            expected=0,
            actual=None,
            message=f"Missing or null kept_bytes for withdrawn_version in {version_name}",
            code=IntegrityCode.MISSING_KEPT_BYTES,
        )
    else:
        exp_kept = version_record["kept_bytes"]
        if type(exp_kept) is not int or isinstance(exp_kept, bool) or exp_kept != 0:
            flag(
                category="invalid",
                expected=0,
                actual=exp_kept,
                message=f"kept_bytes must be 0 for withdrawn_version in {version_name} (got {exp_kept})",
                code=IntegrityCode.INVALID_KEPT_BYTES,
            )
    if not version_record.get("completed_at"):
        flag(
            category="incomplete",
            expected="ISO-8601 timestamp",
            actual=None,
            message=f"Missing completed_at timestamp for withdrawn version {version_name}",
            code=IntegrityCode.MISSING_COMPLETED_AT,
        )
