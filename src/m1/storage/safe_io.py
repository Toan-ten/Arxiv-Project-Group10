"""Đọc và băm tệp corpus an toàn: không theo symlink, chặn hardlink/tệp đặc biệt, SHA-256 qua descriptor."""

from __future__ import annotations

import errno
import hashlib
import os
import re
import stat
from pathlib import Path
from typing import Optional, Tuple


SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def _inspect_path(path: Path) -> Tuple[bool, bool, bool]:
    """Inspect path existence and type, strictly distinguishing FileNotFoundError from access/IO errors.

    Returns:
        (is_symlink, is_dir, is_file)

    Raises:
        FileNotFoundError: If the path does not exist.
        PermissionError: If access is denied by filesystem permissions.
        OSError: If a low-level filesystem or I/O error occurs.
        RuntimeError: If path resolution or recursion fails.
    """
    st = os.lstat(path)
    is_link = stat.S_ISLNK(st.st_mode)
    is_d = stat.S_ISDIR(st.st_mode)
    is_f = stat.S_ISREG(st.st_mode)
    return is_link, is_d, is_f


def _read_bytes_safely(path: Path) -> bytes:
    """Read file content via descriptor with O_NOFOLLOW and validate it is a regular unlinked file.

    Raises:
        FileNotFoundError: If the file does not exist.
        PermissionError: If access is denied.
        OSError: If an I/O error occurs or the file is a symlink/non-regular file.
    """
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC

    fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError(f"{path} is not a regular unlinked file (mode={oct(info.st_mode)}, nlink={info.st_nlink})")
        with open(fd, "rb", closefd=False) as f:
            return f.read()
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _open_and_hash_source_file(
    fpath: Path,
) -> Tuple[Optional[str], Optional[os.stat_result], Optional[str]]:
    """Open a source file safely with O_NOFOLLOW, validate descriptor with fstat, and hash directly.

    Closes the symlink TOCTOU replacement window (R9) by ensuring the file object
    is validated and hashed from the single opened descriptor, without reopening the path.

    Returns:
        (sha256_hex, fstat_result, error_message)
    """
    flags = os.O_RDONLY
    has_nofollow = hasattr(os, "O_NOFOLLOW")
    if has_nofollow:
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC

    try:
        fd = os.open(fpath, flags)
    except OSError as exc:
        if exc.errno in (getattr(errno, "ELOOP", 40), getattr(errno, "EMLINK", 31)) or os.path.islink(fpath):
            return None, None, f"Source file is a symbolic link: {exc}"
        return None, None, f"Cannot open file with O_NOFOLLOW: {exc}"

    try:
        fstat_res = os.fstat(fd)
        if stat.S_ISLNK(fstat_res.st_mode):
            return None, None, "File descriptor points to a symbolic link"
        if not stat.S_ISREG(fstat_res.st_mode):
            return None, None, "File descriptor is not a regular file"
        if fstat_res.st_nlink != 1:
            return None, None, f"Source file has multiple hard links ({fstat_res.st_nlink})"

        # Kiểm tra dự phòng cho nền tảng không có O_NOFOLLOW.
        if not has_nofollow:
            try:
                lstat_res = os.lstat(fpath)
                if stat.S_ISLNK(lstat_res.st_mode) or fstat_res.st_ino != lstat_res.st_ino or fstat_res.st_dev != lstat_res.st_dev:
                    return None, None, "File replaced with symlink or different inode (fallback check)"
            except OSError as exc:
                return None, None, f"Fallback lstat check failed: {exc}"

        digest = hashlib.sha256()
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            digest.update(chunk)
        return digest.hexdigest(), fstat_res, None
    except OSError as exc:
        return None, None, f"I/O error reading descriptor: {exc}"
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _compute_sha256(path: Path) -> str:
    """Descriptor-based fallback for computing SHA-256."""
    sha, _, err = _open_and_hash_source_file(path)
    if err or sha is None:
        raise OSError(err or "Failed to compute sha256 via descriptor")
    return sha
