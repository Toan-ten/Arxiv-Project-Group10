"""Kiểm toàn vẹn một phiên bản ``vN``: trạng thái, manifest, tệp nguồn, checksum, BBL và bằng chứng withdrawn."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List

from src.m1.storage.safe_io import SHA256_HEX_RE, _inspect_path, _open_and_hash_source_file
from src.m1.validation.models import IntegrityCode, IntegrityViolation
from src.m1.storage.contract import StorageError, VERSION_STATES, _version


def audit_version_integrity(
    paper_dir: Path,
    arxiv_id: str,
    version_name: str,
    version_record: Dict[str, Any],
) -> List[IntegrityViolation]:
    """Verify filesystem source files, checksums, and invariants for a single version."""
    violations: List[IntegrityViolation] = []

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
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                version=version_name,
                expected=expected_versioned_id,
                actual=actual_versioned_id,
                message=f"Version ID mismatch in manifest: expected {expected_versioned_id}, got {actual_versioned_id}",
                code=IntegrityCode.VERSION_ID_MISMATCH,
            )
        )

    st = version_record.get("status")
    if st not in VERSION_STATES:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                version=version_name,
                expected=list(VERSION_STATES),
                actual=st,
                message=f"Unknown version status '{st}'",
                code=IntegrityCode.UNKNOWN_VERSION_STATUS,
            )
        )
        return violations

    version_dir = paper_dir / version_name

    # Kiểm tra an toàn sự tồn tại và kiểu của version_dir bằng _inspect_path.
    try:
        v_link, v_is_d, _ = _inspect_path(version_dir)
        v_exists = True
    except FileNotFoundError:
        v_exists = False
        v_link = False
        v_is_d = False
    except PermissionError as exc:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                file_path=str(version_dir),
                version=version_name,
                message=f"Permission denied inspecting version directory {version_name}: {exc}",
                code=IntegrityCode.FILESYSTEM_ERROR,
            )
        )
        return violations
    except (OSError, RuntimeError) as exc:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                file_path=str(version_dir),
                version=version_name,
                message=f"Filesystem error inspecting version directory {version_name}: {exc}",
                code=IntegrityCode.FILESYSTEM_ERROR,
            )
        )
        return violations

    # Từ chối version_dir nếu là symlink (R5, R12: kiểm tra symlink trước resolve để tránh vòng lặp).
    if v_link:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="corrupted",
                severity="error",
                file_path=str(version_dir),
                version=version_name,
                message=f"Version directory {version_name} is a symbolic link",
                code=IntegrityCode.SYMLINK_VERSION_DIR,
            )
        )
        return violations

    # R12: luôn kiểm tra đường dẫn nằm trong phạm vi, dù có tồn tại trên đĩa hay không (bắt cả OSError và RuntimeError).
    try:
        if not version_dir.resolve().is_relative_to(paper_dir.resolve()):
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="corrupted",
                    severity="error",
                    file_path=str(version_dir),
                    version=version_name,
                    message=f"Version directory {version_name} resolves outside paper directory",
                    code=IntegrityCode.PATH_TRAVERSAL,
                )
            )
            return violations
    except (OSError, RuntimeError) as exc:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="corrupted",
                severity="error",
                file_path=str(version_dir),
                version=version_name,
                message=f"Filesystem error resolving version directory {version_name}: {exc}",
                code=IntegrityCode.FILESYSTEM_ERROR,
            )
        )
        return violations

    src_st = version_record.get("source_status")

    if st == "success":
        if src_st != "success":
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    version=version_name,
                    expected="success",
                    actual=src_st,
                    message="source_status must match status 'success'",
                    code=IntegrityCode.SOURCE_STATUS_MISMATCH,
                )
            )

        if not v_exists:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="missing",
                    severity="error",
                    file_path=str(version_dir),
                    version=version_name,
                    expected="directory",
                    actual="missing",
                    message=f"Source directory {version_name}/ is missing for status 'success'",
                    code=IntegrityCode.MISSING_SOURCE_DIR,
                )
            )
            return violations

        if not v_is_d:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="corrupted",
                    severity="error",
                    file_path=str(version_dir),
                    version=version_name,
                    expected="directory",
                    actual="file",
                    message=f"Source path {version_name} is not a directory",
                    code=IntegrityCode.NON_DIR_SOURCE_PATH,
                )
            )
            return violations

        # Xác minh tệp và metadata checksum trong manifest (R3).
        raw_files = version_record.get("files")
        if not isinstance(raw_files, list) or not raw_files:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    version=version_name,
                    message="Version marked 'success' must have non-empty files list in manifest",
                    code=IntegrityCode.MISSING_FILES_LIST,
                )
            )
            expected_files = set()
        else:
            expected_files = set(raw_files)

        raw_checksums = version_record.get("file_checksums")
        if not isinstance(raw_checksums, dict):
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    version=version_name,
                    message="file_checksums must be a dictionary in manifest",
                    code=IntegrityCode.FILE_CHECKSUMS_NOT_DICT,
                )
            )
            expected_checksums = {}
        else:
            expected_checksums = raw_checksums

        # Kiểm tra định dạng checksum của từng mục (R3).
        for fname, sha in expected_checksums.items():
            if not isinstance(sha, str) or not SHA256_HEX_RE.match(sha):
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="invalid",
                        severity="error",
                        file_path=str(version_dir / str(fname)),
                        version=version_name,
                        expected="64-character lowercase hex string",
                        actual=sha,
                        message=f"Malformed SHA-256 checksum for {fname}: '{sha}'",
                        code=IntegrityCode.MALFORMED_CHECKSUM,
                    )
                )

        # Đảm bảo tệp dự kiến khớp một-một với khóa checksum (R3).
        missing_checksums = expected_files - set(expected_checksums.keys())
        if missing_checksums:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="incomplete",
                    severity="error",
                    version=version_name,
                    expected="SHA-256 checksum for every file in files list",
                    actual=sorted(missing_checksums),
                    message=f"Files missing checksum entries in manifest: {sorted(missing_checksums)}",
                    code=IntegrityCode.MISSING_CHECKSUM_ENTRIES,
                )
            )

        unexpected_checksums = set(expected_checksums.keys()) - expected_files
        if unexpected_checksums:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    version=version_name,
                    expected="checksums only for files in files list",
                    actual=sorted(unexpected_checksums),
                    message=f"Unexpected checksum entries in manifest not in files list: {sorted(unexpected_checksums)}",
                    code=IntegrityCode.UNEXPECTED_CHECKSUM_ENTRIES,
                )
            )

        actual_files = set()
        actual_checksums = {}
        total_bytes = 0
        has_tex = False
        traversal_failed = False

        def walk_onerror(err: OSError):
            nonlocal traversal_failed
            traversal_failed = True
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="corrupted",
                    severity="error",
                    file_path=str(getattr(err, "filename", version_dir)),
                    version=version_name,
                    message=f"Filesystem traversal error: {err}",
                    code=IntegrityCode.FILESYSTEM_TRAVERSAL_ERROR,
                )
            )

        # Duyệt thư mục không theo symlink; từ chối an toàn khi gặp lỗi (R5, R8).
        try:
            for root, dirs, files in os.walk(version_dir, followlinks=False, onerror=walk_onerror):
                root_path = Path(root)
                try:
                    r_link, _, _ = _inspect_path(root_path)
                except (PermissionError, OSError, RuntimeError) as exc:
                    violations.append(
                        IntegrityViolation(
                            arxiv_id=arxiv_id,
                            category="corrupted",
                            severity="error",
                            file_path=str(root_path),
                            version=version_name,
                            message=f"Filesystem error inspecting directory {root_path}: {exc}",
                            code=IntegrityCode.FILESYSTEM_ERROR,
                        )
                    )
                    dirs.clear()
                    continue

                if r_link:
                    violations.append(
                        IntegrityViolation(
                            arxiv_id=arxiv_id,
                            category="corrupted",
                            severity="error",
                            file_path=str(root_path),
                            version=version_name,
                            message=f"Directory {root_path} is a symbolic link",
                            code=IntegrityCode.SYMLINK_VERSION_DIR,
                        )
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
                        violations.append(
                            IntegrityViolation(
                                arxiv_id=arxiv_id,
                                category="corrupted",
                                severity="error",
                                file_path=str(dpath),
                                version=version_name,
                                message=f"Filesystem error inspecting subdirectory {d}: {exc}",
                                code=IntegrityCode.FILESYSTEM_ERROR,
                            )
                        )
                        dirs.remove(d)

                for d in symlink_dirs:
                    violations.append(
                        IntegrityViolation(
                            arxiv_id=arxiv_id,
                            category="corrupted",
                            severity="error",
                            file_path=str(root_path / d),
                            version=version_name,
                            message=f"Subdirectory {d} is a symbolic link",
                            code=IntegrityCode.SYMLINK_SUBDIR,
                        )
                    )
                    dirs.remove(d)

                for fname in sorted(files):
                    fpath = root_path / fname
                    try:
                        rel_posix = fpath.relative_to(version_dir).as_posix()
                    except ValueError:
                        violations.append(
                            IntegrityViolation(
                                arxiv_id=arxiv_id,
                                category="corrupted",
                                severity="error",
                                file_path=str(fpath),
                                version=version_name,
                                message=f"Path {fpath} outside version dir",
                                code=IntegrityCode.PATH_TRAVERSAL,
                            )
                        )
                        continue

                    try:
                        f_link, _, _ = _inspect_path(fpath)
                    except (PermissionError, OSError, RuntimeError) as exc:
                        violations.append(
                            IntegrityViolation(
                                arxiv_id=arxiv_id,
                                category="corrupted",
                                severity="error",
                                file_path=str(fpath),
                                version=version_name,
                                message=f"Filesystem error inspecting file {rel_posix}: {exc}",
                                code=IntegrityCode.FILESYSTEM_ERROR,
                            )
                        )
                        actual_files.add(rel_posix)
                        continue

                    # Từ chối ngay tệp symlink; không theo liên kết hoặc mở tệp (R5).
                    if f_link:
                        violations.append(
                            IntegrityViolation(
                                arxiv_id=arxiv_id,
                                category="corrupted",
                                severity="error",
                                file_path=str(fpath),
                                version=version_name,
                                message=f"Source file {rel_posix} is a symbolic link",
                                code=IntegrityCode.SYMLINK_SOURCE_FILE,
                            )
                        )
                        actual_files.add(rel_posix)
                        continue

                    # Kiểm tra đường dẫn vẫn nằm trong version_dir (R5).
                    try:
                        if not fpath.resolve().is_relative_to(version_dir.resolve()):
                            violations.append(
                                IntegrityViolation(
                                    arxiv_id=arxiv_id,
                                    category="corrupted",
                                    severity="error",
                                    file_path=str(fpath),
                                    version=version_name,
                                    message=f"Source file {rel_posix} resolves outside version directory",
                                    code=IntegrityCode.PATH_TRAVERSAL,
                                )
                            )
                            continue
                    except (OSError, RuntimeError) as exc:
                        violations.append(
                            IntegrityViolation(
                                arxiv_id=arxiv_id,
                                category="corrupted",
                                severity="error",
                                file_path=str(fpath),
                                version=version_name,
                                message=f"Filesystem error resolving {rel_posix}: {exc}",
                                code=IntegrityCode.FILESYSTEM_ERROR,
                            )
                        )
                        continue

                    suffix = fpath.suffix.lower()
                    if suffix not in {".tex", ".bib", ".bbl"}:
                        violations.append(
                            IntegrityViolation(
                                arxiv_id=arxiv_id,
                                category="invalid",
                                severity="error",
                                file_path=str(fpath),
                                version=version_name,
                                expected=[".tex", ".bib", ".bbl"],
                                actual=suffix,
                                message=f"Forbidden source file extension '{suffix}' in {rel_posix}",
                                code=IntegrityCode.FORBIDDEN_SOURCE_EXTENSION,
                            )
                        )

                    if suffix == ".tex":
                        has_tex = True

                    # Mở tệp và tính hash an toàn thông qua descriptor (R9).
                    sha, fstat_res, err_msg = _open_and_hash_source_file(fpath)
                    if err_msg or fstat_res is None or sha is None:
                        violations.append(
                            IntegrityViolation(
                                arxiv_id=arxiv_id,
                                category="corrupted",
                                severity="error",
                                file_path=str(fpath),
                                version=version_name,
                                message=f"Source file {rel_posix} validation failed: {err_msg}",
                                code=IntegrityCode.SOURCE_VALIDATION_FAILED,
                            )
                        )
                        actual_files.add(rel_posix)
                        continue

                    actual_files.add(rel_posix)
                    actual_checksums[rel_posix] = sha
                    total_bytes += fstat_res.st_size
        except OSError as exc:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="corrupted",
                    severity="error",
                    file_path=str(version_dir),
                    version=version_name,
                    message=f"Filesystem error traversing {version_name}/: {exc}",
                    code=IntegrityCode.FILESYSTEM_TRAVERSAL_ERROR,
                )
            )

        if traversal_failed:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="corrupted",
                    severity="error",
                    file_path=str(version_dir),
                    version=version_name,
                    message=f"Filesystem traversal failed to inspect full subtree of {version_name}/",
                    code=IntegrityCode.FILESYSTEM_TRAVERSAL_ERROR,
                )
            )

        if not has_tex:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    version=version_name,
                    expected="at least one .tex file",
                    actual="no .tex files found",
                    message="Version marked 'success' must contain at least one .tex file",
                    code=IntegrityCode.NO_TEX_IN_SUCCESS,
                )
            )

        # Kiểm tra tệp bị thiếu trên đĩa (R3).
        missing_files = expected_files - actual_files
        if missing_files:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="missing",
                    severity="error",
                    version=version_name,
                    expected=sorted(missing_files),
                    actual="not on disk",
                    message=f"Expected files missing from {version_name}/: {sorted(missing_files)}",
                    code=IntegrityCode.MISSING_SOURCE_FILES,
                )
            )

        # Kiểm tra tệp thừa ngoài quản lý trên đĩa (R3).
        extra_files = actual_files - expected_files
        if extra_files:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="unmanaged",
                    severity="error",
                    version=version_name,
                    expected="files recorded in manifest",
                    actual=sorted(extra_files),
                    message=f"Unmanaged files found in {version_name}/: {sorted(extra_files)}",
                    code=IntegrityCode.UNMANAGED_SOURCE_FILES,
                )
            )

        # Kiểm tra checksum của các tệp dự kiến đang có (R3).
        for fname in sorted(expected_files & actual_files):
            if fname in expected_checksums and fname in actual_checksums:
                exp_sha = expected_checksums[fname]
                act_sha = actual_checksums[fname]
                if act_sha != exp_sha:
                    violations.append(
                        IntegrityViolation(
                            arxiv_id=arxiv_id,
                            category="corrupted",
                            severity="error",
                            file_path=str(version_dir / fname),
                            version=version_name,
                            expected=exp_sha,
                            actual=act_sha,
                            message=f"SHA-256 checksum mismatch for {version_name}/{fname}",
                            code=IntegrityCode.CHECKSUM_MISMATCH,
                        )
                    )

        # Kiểm tra kept_bytes (R7).
        if "kept_bytes" not in version_record or version_record["kept_bytes"] is None:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="incomplete",
                    severity="error",
                    version=version_name,
                    expected="non-null integer",
                    actual=None,
                    message=f"Missing or null kept_bytes for terminal version {version_name}",
                    code=IntegrityCode.MISSING_KEPT_BYTES,
                )
            )
        else:
            exp_kept = version_record["kept_bytes"]
            if type(exp_kept) is not int or isinstance(exp_kept, bool):
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="invalid",
                        severity="error",
                        version=version_name,
                        expected="exact integer type (reject bool)",
                        actual=type(exp_kept).__name__,
                        message=f"kept_bytes must be exact integer (got {type(exp_kept).__name__}: {exp_kept!r})",
                        code=IntegrityCode.INVALID_KEPT_BYTES,
                    )
                )
            elif exp_kept < 0:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="invalid",
                        severity="error",
                        version=version_name,
                        expected="non-negative integer",
                        actual=exp_kept,
                        message=f"kept_bytes cannot be negative (got {exp_kept})",
                        code=IntegrityCode.NEGATIVE_KEPT_BYTES,
                    )
                )
            elif exp_kept != total_bytes:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="corrupted",
                        severity="error",
                        version=version_name,
                        expected=exp_kept,
                        actual=total_bytes,
                        message=f"Kept bytes mismatch for {version_name}: expected {exp_kept}, got {total_bytes}",
                        code=IntegrityCode.KEPT_BYTES_MISMATCH,
                    )
                )

        if not version_record.get("completed_at"):
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="incomplete",
                    severity="error",
                    version=version_name,
                    expected="ISO-8601 timestamp",
                    actual=None,
                    message=f"Missing completed_at timestamp for terminal version {version_name}",
                    code=IntegrityCode.MISSING_COMPLETED_AT,
                )
            )

    elif st == "no_tex_source":
        # Xác thực đầy đủ no_tex_source (R4, R7, R8, R9).
        raw_files = version_record.get("files") or []
        expected_files = set(raw_files)

        if not expected_files:
            # no_tex_source rỗng: thư mục vN/ không được tồn tại trên đĩa.
            if v_exists:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="unmanaged",
                        severity="error",
                        file_path=str(version_dir),
                        version=version_name,
                        expected="directory should not exist for empty no_tex_source",
                        actual="directory exists",
                        message=f"Unexpected version directory {version_name}/ for empty no_tex_source",
                        code=IntegrityCode.UNEXPECTED_VERSION_DIR,
                    )
                )
            raw_checksums = version_record.get("file_checksums")
            if raw_checksums:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="invalid",
                        severity="error",
                        version=version_name,
                        message="Empty no_tex_source must not have file_checksums",
                        code=IntegrityCode.UNEXPECTED_CHECKSUM_ENTRIES,
                    )
                )
            # R7: yêu cầu giá trị nguyên 0 chính xác khi no_tex_source rỗng.
            if "kept_bytes" not in version_record or version_record["kept_bytes"] is None:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="incomplete",
                        severity="error",
                        version=version_name,
                        expected=0,
                        actual=None,
                        message=f"Missing or null kept_bytes for empty no_tex_source in {version_name}",
                        code=IntegrityCode.MISSING_KEPT_BYTES,
                    )
                )
            else:
                exp_kept = version_record["kept_bytes"]
                if type(exp_kept) is not int or isinstance(exp_kept, bool) or exp_kept != 0:
                    violations.append(
                        IntegrityViolation(
                            arxiv_id=arxiv_id,
                            category="invalid",
                            severity="error",
                            version=version_name,
                            expected=0,
                            actual=exp_kept,
                            message=f"Empty no_tex_source must have exact integer kept_bytes=0, got {exp_kept!r}",
                            code=IntegrityCode.NONZERO_KEPT_BYTES_EMPTY,
                        )
                    )
        else:
            # no_tex_source không rỗng (chỉ có bib): thư mục phiên bản phải tồn tại và đúng kiểu thư mục.
            if not v_exists:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="missing",
                        severity="error",
                        file_path=str(version_dir),
                        version=version_name,
                        message=f"Source directory {version_name}/ missing for bib-only no_tex_source",
                        code=IntegrityCode.MISSING_SOURCE_DIR,
                    )
                )
                return violations

            if not v_is_d:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="corrupted",
                        severity="error",
                        file_path=str(version_dir),
                        version=version_name,
                        message=f"Source path {version_name} is not a directory",
                        code=IntegrityCode.NON_DIR_SOURCE_PATH,
                    )
                )
                return violations

            # Mọi tệp trong manifest bắt buộc phải có đuôi .bib hoặc .bbl.
            for f in expected_files:
                if Path(f).suffix.lower() not in {".bib", ".bbl"}:
                    violations.append(
                        IntegrityViolation(
                            arxiv_id=arxiv_id,
                            category="invalid",
                            severity="error",
                            version=version_name,
                            expected=".bib or .bbl file",
                            actual=Path(f).suffix.lower(),
                            message=f"no_tex_source cannot contain non-.bib file '{f}' in files list",
                            code=IntegrityCode.NON_BIB_IN_NO_TEX,
                        )
                    )

            raw_checksums = version_record.get("file_checksums")
            if not isinstance(raw_checksums, dict):
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="invalid",
                        severity="error",
                        version=version_name,
                        message="file_checksums must be a dictionary in manifest",
                        code=IntegrityCode.FILE_CHECKSUMS_NOT_DICT,
                    )
                )
                expected_checksums = {}
            else:
                expected_checksums = raw_checksums

            # Kiểm tra định dạng checksum.
            for fname, sha in expected_checksums.items():
                if not isinstance(sha, str) or not SHA256_HEX_RE.match(sha):
                    violations.append(
                        IntegrityViolation(
                            arxiv_id=arxiv_id,
                            category="invalid",
                            severity="error",
                            file_path=str(version_dir / str(fname)),
                            version=version_name,
                            expected="64-character lowercase hex string",
                            actual=sha,
                            message=f"Malformed SHA-256 checksum for {fname}: '{sha}'",
                            code=IntegrityCode.MALFORMED_CHECKSUM,
                        )
                    )

            missing_checksums = expected_files - set(expected_checksums.keys())
            if missing_checksums:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="incomplete",
                        severity="error",
                        version=version_name,
                        expected="SHA-256 checksum for every .bib file in files list",
                        actual=sorted(missing_checksums),
                        message=f"Files missing checksum entries in manifest: {sorted(missing_checksums)}",
                        code=IntegrityCode.MISSING_CHECKSUM_ENTRIES,
                    )
                )

            unexpected_checksums = set(expected_checksums.keys()) - expected_files
            if unexpected_checksums:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="invalid",
                        severity="error",
                        version=version_name,
                        expected="checksums only for files in files list",
                        actual=sorted(unexpected_checksums),
                        message=f"Unexpected checksum entries in manifest not in files list: {sorted(unexpected_checksums)}",
                        code=IntegrityCode.UNEXPECTED_CHECKSUM_ENTRIES,
                    )
                )

            actual_files = set()
            actual_checksums = {}
            total_bytes = 0
            traversal_failed = False

            def walk_onerror_bib(err: OSError):
                nonlocal traversal_failed
                traversal_failed = True
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="corrupted",
                        severity="error",
                        file_path=str(getattr(err, "filename", version_dir)),
                        version=version_name,
                        message=f"Filesystem traversal error: {err}",
                        code=IntegrityCode.FILESYSTEM_TRAVERSAL_ERROR,
                    )
                )

            # Duyệt version_dir không theo symlink; từ chối an toàn khi gặp lỗi (R4, R5, R8).
            try:
                for root, dirs, files in os.walk(version_dir, followlinks=False, onerror=walk_onerror_bib):
                    root_path = Path(root)
                    try:
                        r_link, _, _ = _inspect_path(root_path)
                    except (PermissionError, OSError, RuntimeError) as exc:
                        violations.append(
                            IntegrityViolation(
                                arxiv_id=arxiv_id,
                                category="corrupted",
                                severity="error",
                                file_path=str(root_path),
                                version=version_name,
                                message=f"Filesystem error inspecting directory {root_path}: {exc}",
                                code=IntegrityCode.FILESYSTEM_ERROR,
                            )
                        )
                        dirs.clear()
                        continue

                    if r_link:
                        violations.append(
                            IntegrityViolation(
                                arxiv_id=arxiv_id,
                                category="corrupted",
                                severity="error",
                                file_path=str(root_path),
                                version=version_name,
                                message=f"Directory {root_path} is a symbolic link",
                                code=IntegrityCode.SYMLINK_VERSION_DIR,
                            )
                        )
                        dirs.clear()
                        continue

                    symlink_dirs = []
                    for d in list(dirs):
                        dpath = root_path / d
                        try:
                            d_link, _, _ = _inspect_path(dpath)
                            if d_link:
                                symlink_dirs.append(d)
                        except (PermissionError, OSError, RuntimeError) as exc:
                            violations.append(
                                IntegrityViolation(
                                    arxiv_id=arxiv_id,
                                    category="corrupted",
                                    severity="error",
                                    file_path=str(dpath),
                                    version=version_name,
                                    message=f"Filesystem error inspecting subdirectory {d}: {exc}",
                                    code=IntegrityCode.FILESYSTEM_ERROR,
                                )
                            )
                            dirs.remove(d)

                    for d in symlink_dirs:
                        violations.append(
                            IntegrityViolation(
                                arxiv_id=arxiv_id,
                                category="corrupted",
                                severity="error",
                                file_path=str(root_path / d),
                                version=version_name,
                                message=f"Subdirectory {d} is a symbolic link",
                                code=IntegrityCode.SYMLINK_SUBDIR,
                            )
                        )
                        dirs.remove(d)

                    for fname in sorted(files):
                        fpath = root_path / fname
                        try:
                            rel_posix = fpath.relative_to(version_dir).as_posix()
                        except ValueError:
                            violations.append(
                                IntegrityViolation(
                                    arxiv_id=arxiv_id,
                                    category="corrupted",
                                    severity="error",
                                    file_path=str(fpath),
                                    version=version_name,
                                    message=f"Path {fpath} outside version dir",
                                    code=IntegrityCode.PATH_TRAVERSAL,
                                )
                            )
                            continue

                        try:
                            f_link, _, _ = _inspect_path(fpath)
                        except (PermissionError, OSError, RuntimeError) as exc:
                            violations.append(
                                IntegrityViolation(
                                    arxiv_id=arxiv_id,
                                    category="corrupted",
                                    severity="error",
                                    file_path=str(fpath),
                                    version=version_name,
                                    message=f"Filesystem error inspecting file {rel_posix}: {exc}",
                                    code=IntegrityCode.FILESYSTEM_ERROR,
                                )
                            )
                            actual_files.add(rel_posix)
                            continue

                        # Từ chối ngay tệp symlink; không theo liên kết hoặc mở tệp (R5).
                        if f_link:
                            violations.append(
                                IntegrityViolation(
                                    arxiv_id=arxiv_id,
                                    category="corrupted",
                                    severity="error",
                                    file_path=str(fpath),
                                    version=version_name,
                                    message=f"Source file {rel_posix} is a symbolic link",
                                    code=IntegrityCode.SYMLINK_SOURCE_FILE,
                                )
                            )
                            actual_files.add(rel_posix)
                            continue

                        try:
                            if not fpath.resolve().is_relative_to(version_dir.resolve()):
                                violations.append(
                                    IntegrityViolation(
                                        arxiv_id=arxiv_id,
                                        category="corrupted",
                                        severity="error",
                                        file_path=str(fpath),
                                        version=version_name,
                                        message=f"Source file {rel_posix} resolves outside version directory",
                                        code=IntegrityCode.PATH_TRAVERSAL,
                                    )
                                )
                                continue
                        except (OSError, RuntimeError) as exc:
                            violations.append(
                                IntegrityViolation(
                                    arxiv_id=arxiv_id,
                                    category="corrupted",
                                    severity="error",
                                    file_path=str(fpath),
                                    version=version_name,
                                    message=f"Filesystem error resolving {rel_posix}: {exc}",
                                    code=IntegrityCode.FILESYSTEM_ERROR,
                                )
                            )
                            continue

                        suffix = fpath.suffix.lower()
                        if suffix not in {".bib", ".bbl"}:
                            violations.append(
                                IntegrityViolation(
                                    arxiv_id=arxiv_id,
                                    category="invalid",
                                    severity="error",
                                    file_path=str(fpath),
                                    version=version_name,
                                    expected=[".bib", ".bbl"],
                                    actual=suffix,
                                    message=f"no_tex_source cannot contain non-.bib file '{rel_posix}' (found '{suffix}')",
                                    code=IntegrityCode.NON_BIB_IN_NO_TEX,
                                )
                            )

                        # Mở tệp và tính hash an toàn thông qua descriptor (R9).
                        sha, fstat_res, err_msg = _open_and_hash_source_file(fpath)
                        if err_msg or fstat_res is None or sha is None:
                            violations.append(
                                IntegrityViolation(
                                    arxiv_id=arxiv_id,
                                    category="corrupted",
                                    severity="error",
                                    file_path=str(fpath),
                                    version=version_name,
                                    message=f"Source file {rel_posix} validation failed: {err_msg}",
                                    code=IntegrityCode.SOURCE_VALIDATION_FAILED,
                                )
                            )
                            actual_files.add(rel_posix)
                            continue

                        actual_files.add(rel_posix)
                        actual_checksums[rel_posix] = sha
                        total_bytes += fstat_res.st_size
            except OSError as exc:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="corrupted",
                        severity="error",
                        file_path=str(version_dir),
                        version=version_name,
                        message=f"Filesystem error traversing {version_name}/: {exc}",
                        code=IntegrityCode.FILESYSTEM_TRAVERSAL_ERROR,
                    )
                )

            if traversal_failed:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="corrupted",
                        severity="error",
                        file_path=str(version_dir),
                        version=version_name,
                        message=f"Filesystem traversal failed to inspect full subtree of {version_name}/",
                        code=IntegrityCode.FILESYSTEM_TRAVERSAL_ERROR,
                    )
                )

            missing_files = expected_files - actual_files
            if missing_files:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="missing",
                        severity="error",
                        version=version_name,
                        expected=sorted(missing_files),
                        actual="not on disk",
                        message=f"Expected bib files missing from {version_name}/: {sorted(missing_files)}",
                        code=IntegrityCode.MISSING_SOURCE_FILES,
                    )
                )

            extra_files = actual_files - expected_files
            if extra_files:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="unmanaged",
                        severity="error",
                        version=version_name,
                        expected="files recorded in manifest",
                        actual=sorted(extra_files),
                        message=f"Unmanaged files found in {version_name}/: {sorted(extra_files)}",
                        code=IntegrityCode.UNMANAGED_SOURCE_FILES,
                    )
                )

            for fname in sorted(expected_files & actual_files):
                if fname in expected_checksums and fname in actual_checksums:
                    exp_sha = expected_checksums[fname]
                    act_sha = actual_checksums[fname]
                    if act_sha != exp_sha:
                        violations.append(
                            IntegrityViolation(
                                arxiv_id=arxiv_id,
                                category="corrupted",
                                severity="error",
                                file_path=str(version_dir / fname),
                                version=version_name,
                                expected=exp_sha,
                                actual=act_sha,
                                message=f"SHA-256 checksum mismatch for {version_name}/{fname}",
                                code=IntegrityCode.CHECKSUM_MISMATCH,
                            )
                        )

            # Kiểm tra kept_bytes (R7).
            if "kept_bytes" not in version_record or version_record["kept_bytes"] is None:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="incomplete",
                        severity="error",
                        version=version_name,
                        expected="non-null integer",
                        actual=None,
                        message=f"Missing or null kept_bytes for bib-only no_tex_source in {version_name}",
                        code=IntegrityCode.MISSING_KEPT_BYTES,
                    )
                )
            else:
                exp_kept = version_record["kept_bytes"]
                if type(exp_kept) is not int or isinstance(exp_kept, bool):
                    violations.append(
                        IntegrityViolation(
                            arxiv_id=arxiv_id,
                            category="invalid",
                            severity="error",
                            version=version_name,
                            expected="exact integer type (reject bool)",
                            actual=type(exp_kept).__name__,
                            message=f"kept_bytes must be exact integer (got {type(exp_kept).__name__}: {exp_kept!r})",
                            code=IntegrityCode.INVALID_KEPT_BYTES,
                        )
                    )
                elif exp_kept < 0:
                    violations.append(
                        IntegrityViolation(
                            arxiv_id=arxiv_id,
                            category="invalid",
                            severity="error",
                            version=version_name,
                            expected="non-negative integer",
                            actual=exp_kept,
                            message=f"kept_bytes cannot be negative (got {exp_kept})",
                            code=IntegrityCode.NEGATIVE_KEPT_BYTES,
                        )
                    )
                elif exp_kept != total_bytes:
                    violations.append(
                        IntegrityViolation(
                            arxiv_id=arxiv_id,
                            category="corrupted",
                            severity="error",
                            version=version_name,
                            expected=exp_kept,
                            actual=total_bytes,
                            message=f"Kept bytes mismatch for {version_name}: expected {exp_kept}, got {total_bytes}",
                            code=IntegrityCode.KEPT_BYTES_MISMATCH,
                        )
                    )

            if not version_record.get("completed_at"):
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="incomplete",
                        severity="error",
                        version=version_name,
                        expected="ISO-8601 timestamp",
                        actual=None,
                        message=f"Missing completed_at timestamp for terminal version {version_name}",
                        code=IntegrityCode.MISSING_COMPLETED_AT,
                    )
                )

    elif st == "withdrawn_version":
        # Phiên bản bị rút: bản ghi rỗng, không có tệp trên đĩa, kept_bytes=0 và bắt buộc có completed_at.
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
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    version=version_name,
                    expected="version-scoped official withdrawal evidence",
                    actual=evidence,
                    message=f"Missing or invalid withdrawal evidence for {version_name}",
                    code=IntegrityCode.WITHDRAWAL_EVIDENCE_INVALID,
                )
            )
        if v_exists:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="unmanaged",
                    severity="error",
                    file_path=str(version_dir),
                    version=version_name,
                    expected="directory should not exist for withdrawn_version",
                    actual="directory exists",
                    message=f"Unexpected version directory {version_name}/ for withdrawn_version",
                    code=IntegrityCode.UNEXPECTED_VERSION_DIR,
                )
            )
        raw_files = version_record.get("files") or []
        if raw_files:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    version=version_name,
                    expected=[],
                    actual=raw_files,
                    message="Withdrawn version must have empty files list",
                    code=IntegrityCode.UNEXPECTED_SOURCE_FILES,
                )
            )
        raw_checksums = version_record.get("file_checksums") or {}
        if raw_checksums:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    version=version_name,
                    message="Withdrawn version must not have file_checksums",
                    code=IntegrityCode.UNEXPECTED_CHECKSUM_ENTRIES,
                )
            )
        if "kept_bytes" not in version_record or version_record["kept_bytes"] is None:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="incomplete",
                    severity="error",
                    version=version_name,
                    expected=0,
                    actual=None,
                    message=f"Missing or null kept_bytes for withdrawn_version in {version_name}",
                    code=IntegrityCode.MISSING_KEPT_BYTES,
                )
            )
        else:
            exp_kept = version_record["kept_bytes"]
            if type(exp_kept) is not int or isinstance(exp_kept, bool) or exp_kept != 0:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="invalid",
                        severity="error",
                        version=version_name,
                        expected=0,
                        actual=exp_kept,
                        message=f"kept_bytes must be 0 for withdrawn_version in {version_name} (got {exp_kept})",
                        code=IntegrityCode.INVALID_KEPT_BYTES,
                    )
                )
        if not version_record.get("completed_at"):
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="incomplete",
                    severity="error",
                    version=version_name,
                    expected="ISO-8601 timestamp",
                    actual=None,
                    message=f"Missing completed_at timestamp for withdrawn version {version_name}",
                    code=IntegrityCode.MISSING_COMPLETED_AT,
                )
            )

    else:
        # Phiên bản chưa kết thúc: thư mục phiên bản KHÔNG được tồn tại trên đĩa.
        if v_exists:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="corrupted",
                    severity="error",
                    file_path=str(version_dir),
                    version=version_name,
                    expected="no directory for non-terminal version",
                    actual="directory exists",
                    message=f"Uncommitted or orphaned source directory {version_name}/ exists while status is '{st}'",
                    code=IntegrityCode.UNEXPECTED_VERSION_DIR,
                )
            )

    return violations
