#!/usr/bin/env python3
"""Kiểm toàn vẹn ngoại tuyến các tệp BBL artifact đã tải từ Hugging Face.

Công cụ chỉ đọc. Đối chiếu thư mục đã tải (``--root``) với ``MANIFEST.json``
(``--manifest``) cho các tệp dưới ``m1/members/<MSSV>/archives/bbl_artifacts/``:

1. Mọi tệp trong ``MANIFEST.json`` đều có mặt dưới ``--root`` (báo tệp thiếu)
   và không có tệp lạ nằm ngoài ``MANIFEST.json`` (báo tệp thừa).
2. Kích thước (``bytes``) và ``sha256`` của từng tệp khớp ``MANIFEST.json``.
3. Tệp sidecar ``.tar.gz.sha256`` đúng định dạng và khớp ``sha256`` cùng tên
   tệp ``.tar.gz`` tương ứng.
4. Tệp ``cohort_NNNN_bbl_artifacts.manifest.json`` đọc được dạng JSON hợp lệ,
   khớp ``cohort_number``, ``archive_filename``, ``archive_sha256`` và cấu trúc
   trường ``files`` / ``file_count``.

Mã thoát 0 chỉ khi mọi kiểm tra đều đạt.

Ví dụ::

    python scripts/verify_m1_bbl_download.py \\
        --root m1data --manifest m1data/MANIFEST.json
    python scripts/verify_m1_bbl_download.py \\
        --root m1data --manifest m1data/MANIFEST.json --member 24120260
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import tarfile
from pathlib import Path, PurePosixPath
from typing import Any

_BBL_PATH_RE = re.compile(
    r"\Am1/members/([^/]+)/archives/bbl_artifacts/(.+)\Z"
)
_COHORT_TAR_RE = re.compile(r"\Acohort_(\d{4})_bbl_artifacts\.tar\.gz\Z")
_SHA256_HEX_RE = re.compile(r"\A[0-9a-f]{64}\Z")
_SIDECAR_RE = re.compile(r"\A([0-9a-fA-F]{64})\s+(.+)\Z")


def _compute_sha256(path: Path) -> str:
    """Tính SHA-256 dạng hex chữ thường cho tệp cục bộ."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _parse_manifest_bbl_entries(
    manifest_path: Path,
    members: set[str] | None,
) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Đọc MANIFEST.json và trích danh sách tệp bbl_artifacts cần kiểm."""
    problems: list[str] = []
    if manifest_path.is_symlink() or not manifest_path.is_file():
        return {}, [f"Không đọc được MANIFEST.json: {manifest_path}"]
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return {}, [f"MANIFEST.json không hợp lệ ({type(exc).__name__}: {exc})"]
    if not isinstance(payload, dict) or not isinstance(payload.get("files"), list):
        return {}, ["MANIFEST.json thiếu danh sách 'files' hợp lệ"]

    expected: dict[str, dict[str, Any]] = {}
    for entry in payload["files"]:
        if not isinstance(entry, dict):
            continue
        rel_path = entry.get("path")
        if not isinstance(rel_path, str):
            continue
        match = _BBL_PATH_RE.fullmatch(rel_path)
        if match is None:
            continue
        mssv = match.group(1)
        if members is not None and mssv not in members:
            continue
        byte_size = entry.get("bytes")
        sha256 = entry.get("sha256")
        if type(byte_size) is not int or byte_size < 0:
            problems.append(f"MANIFEST thiếu hoặc sai 'bytes' cho {rel_path}")
            continue
        if not isinstance(sha256, str) or not _SHA256_HEX_RE.fullmatch(sha256.lower()):
            problems.append(f"MANIFEST thiếu hoặc sai 'sha256' cho {rel_path}")
            continue
        if rel_path in expected:
            problems.append(f"MANIFEST lặp đường dẫn {rel_path}")
            continue
        expected[rel_path] = {
            "mssv": mssv,
            "filename": match.group(2),
            "bytes": byte_size,
            "sha256": sha256.lower(),
        }
    return expected, problems


def _scan_actual_bbl_files(
    root: Path,
    members: set[str] | None,
) -> tuple[set[str], list[str]]:
    """Quét các tệp hiện có dưới m1/members/*/archives/bbl_artifacts/."""
    actual: set[str] = set()
    problems: list[str] = []
    members_dir = root / "m1" / "members"
    if not members_dir.exists():
        return actual, problems
    if members_dir.is_symlink() or not members_dir.is_dir():
        problems.append(f"Đường dẫn không hợp lệ: {members_dir}")
        return actual, problems

    for member_dir in sorted(members_dir.iterdir()):
        mssv = member_dir.name
        if members is not None and mssv not in members:
            continue
        if member_dir.is_symlink() or not member_dir.is_dir():
            continue
        bbl_dir = member_dir / "archives" / "bbl_artifacts"
        if not bbl_dir.exists() and not bbl_dir.is_symlink():
            continue
        if bbl_dir.is_symlink() or not bbl_dir.is_dir():
            problems.append(f"Thư mục bbl_artifacts không hợp lệ: {bbl_dir}")
            continue
        for item in sorted(bbl_dir.rglob("*")):
            rel = item.relative_to(root).as_posix()
            if item.is_symlink():
                problems.append(f"Không chấp nhận symlink trong bbl_artifacts: {rel}")
                continue
            if item.is_file():
                actual.add(rel)
    return actual, problems


def _verify_sidecar(
    tar_rel: str,
    tar_path: Path,
    tar_sha256: str,
    root: Path,
) -> list[str]:
    """Kiểm sidecar .tar.gz.sha256 khớp SHA-256 và tên tệp .tar.gz."""
    problems: list[str] = []
    sidecar_path = tar_path.with_name(tar_path.name + ".sha256")
    sidecar_rel = tar_rel + ".sha256"
    if sidecar_path.is_symlink() or not sidecar_path.is_file():
        problems.append(f"Thiếu sidecar SHA-256: {sidecar_rel}")
        return problems
    try:
        content = sidecar_path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError) as exc:
        problems.append(f"Không đọc được sidecar {sidecar_rel}: {exc}")
        return problems
    match = _SIDECAR_RE.fullmatch(content)
    if match is None:
        problems.append(f"Sidecar sai định dạng: {sidecar_rel}")
        return problems
    digest, target_name = match.group(1).lower(), match.group(2).strip()
    if digest != tar_sha256:
        problems.append(
            f"Sidecar lệch SHA-256 cho {tar_rel}: sidecar={digest}, thực tế={tar_sha256}"
        )
    if target_name != tar_path.name:
        problems.append(
            f"Sidecar lệch tên tệp cho {tar_rel}: sidecar={target_name!r}, thực tế={tar_path.name!r}"
        )
    _ = root
    return problems


def _verify_cohort_manifest(
    tar_rel: str,
    tar_path: Path,
    tar_sha256: str,
    cohort_number: int,
) -> list[str]:
    """Kiểm cohort_NNNN_bbl_artifacts.manifest.json đọc được và khớp tar."""
    problems: list[str] = []
    manifest_name = tar_path.name.replace(".tar.gz", ".manifest.json")
    manifest_path = tar_path.with_name(manifest_name)
    manifest_rel = tar_rel.replace(".tar.gz", ".manifest.json")
    if manifest_path.is_symlink() or not manifest_path.is_file():
        problems.append(f"Thiếu manifest cohort: {manifest_rel}")
        return problems
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        problems.append(f"Manifest cohort không đọc được {manifest_rel}: {exc}")
        return problems
    if not isinstance(payload, dict):
        problems.append(f"Manifest cohort không phải đối tượng JSON: {manifest_rel}")
        return problems
    if payload.get("cohort_number") != cohort_number:
        problems.append(
            f"Manifest cohort lệch cohort_number trong {manifest_rel}: "
            f"{payload.get('cohort_number')!r} != {cohort_number}"
        )
    if payload.get("archive_filename") != tar_path.name:
        problems.append(
            f"Manifest cohort lệch archive_filename trong {manifest_rel}: "
            f"{payload.get('archive_filename')!r} != {tar_path.name!r}"
        )
    if payload.get("archive_sha256") != tar_sha256:
        problems.append(
            f"Manifest cohort lệch archive_sha256 trong {manifest_rel}: "
            f"{payload.get('archive_sha256')!r} != {tar_sha256!r}"
        )
    files_map = payload.get("files")
    file_count = payload.get("file_count")
    if not isinstance(files_map, dict) or type(file_count) is not int or file_count != len(files_map):
        problems.append(f"Manifest cohort sai cấu trúc files/file_count trong {manifest_rel}")
        return problems
    for member_rel, member_sha in files_map.items():
        if not isinstance(member_rel, str):
            problems.append(f"Manifest cohort có đường dẫn không hợp lệ trong {manifest_rel}")
            break
        posix = PurePosixPath(member_rel)
        if posix.is_absolute() or "\\" in member_rel or any(p in {"", ".", ".."} for p in posix.parts):
            problems.append(f"Manifest cohort có đường dẫn không an toàn {member_rel!r} trong {manifest_rel}")
            break
        if not isinstance(member_sha, str) or not _SHA256_HEX_RE.fullmatch(member_sha.lower()):
            problems.append(f"Manifest cohort có sha256 không hợp lệ cho {member_rel!r} trong {manifest_rel}")
            break
    try:
        with tarfile.open(tar_path, "r:gz") as archive:
            members = archive.getmembers()
        if any(not member.isfile() for member in members):
            problems.append(f"Archive tar chứa phần tử không phải tệp thường: {tar_rel}")
        elif {member.name for member in members} != set(files_map):
            problems.append(f"Danh sách tệp trong tar không khớp manifest cohort: {tar_rel}")
    except (OSError, tarfile.TarError, EOFError) as exc:
        problems.append(f"Không đọc được archive tar {tar_rel}: {exc}")
    return problems


def verify_m1_bbl_download(
    root: Path,
    manifest_path: Path,
    *,
    members: list[str] | None = None,
) -> dict[str, Any]:
    """Kiểm toàn vẹn các tệp BBL artifact dưới ``root`` đối chiếu ``MANIFEST.json``."""
    root = Path(root).expanduser().resolve()
    manifest_path = Path(manifest_path).expanduser().resolve()
    member_filter = set(members) if members else None

    problems: list[str] = []
    if not root.is_dir():
        problems.append(f"Thư mục gốc không tồn tại: {root}")
        return {
            "status": "FAIL",
            "root": str(root),
            "manifest": str(manifest_path),
            "members": sorted(member_filter) if member_filter else [],
            "expected_files": 0,
            "verified_files": 0,
            "verified_cohorts": 0,
            "missing_files": [],
            "extra_files": [],
            "problems": problems,
        }

    expected, manifest_problems = _parse_manifest_bbl_entries(manifest_path, member_filter)
    problems.extend(manifest_problems)
    if not expected and not manifest_problems:
        problems.append("Không tìm thấy tệp bbl_artifacts nào trong MANIFEST.json cho phạm vi đã chọn")

    actual, scan_problems = _scan_actual_bbl_files(root, member_filter)
    problems.extend(scan_problems)

    missing_files = sorted(set(expected) - actual)
    extra_files = sorted(actual - set(expected))
    for rel in missing_files:
        problems.append(f"Thiếu tệp theo MANIFEST: {rel}")
    for rel in extra_files:
        problems.append(f"Thừa tệp không có trong MANIFEST: {rel}")

    verified_files = 0
    actual_hashes: dict[str, str] = {}
    for rel in sorted(expected):
        if rel not in actual:
            continue
        file_path = root / rel
        entry = expected[rel]
        try:
            actual_bytes = file_path.stat().st_size
            actual_sha = _compute_sha256(file_path)
        except OSError as exc:
            problems.append(f"Không đọc được tệp {rel}: {exc}")
            continue
        actual_hashes[rel] = actual_sha
        file_ok = True
        if actual_bytes != entry["bytes"]:
            problems.append(
                f"Lệch kích thước {rel}: thực tế={actual_bytes}, MANIFEST={entry['bytes']}"
            )
            file_ok = False
        if actual_sha != entry["sha256"]:
            problems.append(
                f"Lệch SHA-256 {rel}: thực tế={actual_sha}, MANIFEST={entry['sha256']}"
            )
            file_ok = False
        if file_ok:
            verified_files += 1

    verified_cohorts = 0
    for rel in sorted(expected):
        if rel not in actual_hashes:
            continue
        filename = expected[rel]["filename"]
        tar_match = _COHORT_TAR_RE.fullmatch(filename)
        if tar_match is None:
            continue
        cohort_number = int(tar_match.group(1))
        tar_path = root / rel
        tar_sha = actual_hashes[rel]
        cohort_problems = _verify_sidecar(rel, tar_path, tar_sha, root)
        cohort_problems.extend(_verify_cohort_manifest(rel, tar_path, tar_sha, cohort_number))
        problems.extend(cohort_problems)
        if not cohort_problems:
            verified_cohorts += 1

    detected_members = sorted(
        {info["mssv"] for info in expected.values()}
        | {
            m.group(1)
            for rel in actual
            if (m := _BBL_PATH_RE.fullmatch(rel)) is not None
        }
    )
    return {
        "status": "PASS" if not problems else "FAIL",
        "root": str(root),
        "manifest": str(manifest_path),
        "members": detected_members,
        "expected_files": len(expected),
        "verified_files": verified_files,
        "verified_cohorts": verified_cohorts,
        "missing_files": missing_files,
        "extra_files": extra_files,
        "problems": problems,
    }


def main(argv: list[str] | None = None) -> int:
    """Điểm vào CLI kiểm toàn vẹn tải về BBL artifact M1."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root",
        type=Path,
        required=True,
        help="Thư mục gốc đã tải từ Hugging Face (chứa m1/members/...).",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        required=True,
        help="Đường dẫn tới tệp MANIFEST.json của bản dựng Hugging Face.",
    )
    parser.add_argument(
        "--member",
        action="append",
        dest="members",
        metavar="MSSV",
        help="Chỉ kiểm các MSSV được chỉ định (có thể lặp lại); bỏ trống để kiểm toàn bộ.",
    )
    args = parser.parse_args(argv)
    report = verify_m1_bbl_download(args.root, args.manifest, members=args.members)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
