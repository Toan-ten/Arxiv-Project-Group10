"""Kiểm thử ngoại tuyến cho scripts/verify_m1_bbl_download.py."""
from __future__ import annotations

import hashlib
import io
import json
import tarfile
from pathlib import Path

from scripts.verify_m1_bbl_download import main, verify_m1_bbl_download


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_manifest(root: Path, bbl_files: list[Path]) -> Path:
    entries = [
        {
            "path": "README.md",
            "bytes": 10,
            "sha256": "0" * 64,
        }
    ]
    for path in sorted(bbl_files):
        raw = path.read_bytes()
        entries.append(
            {
                "path": path.relative_to(root).as_posix(),
                "bytes": len(raw),
                "sha256": _sha256_bytes(raw),
            }
        )
    manifest_path = root / "MANIFEST.json"
    manifest_path.write_text(
        json.dumps({"files": entries}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest_path


def _build_bbl_fixture(
    root: Path,
    *,
    mssv: str = "24120260",
    cohort_number: int = 151,
) -> tuple[Path, dict[str, Path]]:
    bbl_dir = root / "m1" / "members" / mssv / "archives" / "bbl_artifacts"
    bbl_dir.mkdir(parents=True, exist_ok=True)

    stem = f"cohort_{cohort_number:04d}_bbl_artifacts"
    tar_path = bbl_dir / f"{stem}.tar.gz"
    sha_path = bbl_dir / f"{stem}.tar.gz.sha256"
    cohort_manifest_path = bbl_dir / f"{stem}.manifest.json"

    inner_files = {
        "2501-02643/v1/index.json": (
            json.dumps(
                {
                    "schema_version": 1,
                    "policy_version": "bbl-exception-v1",
                    "mssv": mssv,
                    "arxiv_id": "2501.02643",
                    "version": "v1",
                    "items": [],
                },
                indent=2,
            )
            + "\n"
        ).encode("utf-8"),
        "2501-02643/v1/source_bbl/main.bbl": b"\\begin{thebibliography}{1}\n\\end{thebibliography}\n",
        "2501-02643/v1/derived_bib/main.bbl.bib": b"@article{k1,\n  title = {Sample}\n}\n",
    }

    with tarfile.open(tar_path, "w:gz") as tar:
        for rel_name, payload in sorted(inner_files.items()):
            info = tarfile.TarInfo(name=rel_name)
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))

    tar_sha = _sha256_bytes(tar_path.read_bytes())
    sha_path.write_text(f"{tar_sha}  {tar_path.name}\n", encoding="utf-8")

    cohort_manifest = {
        "cohort_number": cohort_number,
        "archive_filename": tar_path.name,
        "archive_sha256": tar_sha,
        "files": {name: _sha256_bytes(data) for name, data in sorted(inner_files.items())},
        "file_count": len(inner_files),
    }
    cohort_manifest_path.write_text(
        json.dumps(cohort_manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    manifest_path = _write_manifest(root, [tar_path, sha_path, cohort_manifest_path])
    return manifest_path, {
        "tar": tar_path,
        "sha": sha_path,
        "cohort_manifest": cohort_manifest_path,
    }


def test_verify_m1_bbl_download_pass_and_cli(tmp_path: Path, capsys) -> None:
    manifest_path, _ = _build_bbl_fixture(tmp_path, mssv="24120260", cohort_number=151)

    report = verify_m1_bbl_download(tmp_path, manifest_path)
    assert report["status"] == "PASS"
    assert report["expected_files"] == 3
    assert report["verified_files"] == 3
    assert report["verified_cohorts"] == 1
    assert report["missing_files"] == []
    assert report["extra_files"] == []
    assert report["problems"] == []

    exit_code = main([
        "--root",
        str(tmp_path),
        "--manifest",
        str(manifest_path),
        "--member",
        "24120260",
    ])
    assert exit_code == 0
    cli_payload = json.loads(capsys.readouterr().out)
    assert cli_payload["status"] == "PASS"
    assert cli_payload["members"] == ["24120260"]


def test_verify_m1_bbl_download_sha_mismatch(tmp_path: Path) -> None:
    manifest_path, paths = _build_bbl_fixture(tmp_path)

    # Sửa byte trong archive sau khi đã ghi MANIFEST.json.
    original = paths["tar"].read_bytes()
    tampered = original[:-1] + bytes([original[-1] ^ 0xFF])
    paths["tar"].write_bytes(tampered)

    report = verify_m1_bbl_download(tmp_path, manifest_path)
    assert report["status"] == "FAIL"
    assert any("Lệch SHA-256" in problem for problem in report["problems"])
    assert main(["--root", str(tmp_path), "--manifest", str(manifest_path)]) == 1


def test_verify_m1_bbl_download_sidecar_mismatch(tmp_path: Path) -> None:
    _, paths = _build_bbl_fixture(tmp_path)

    # Ghi sai digest trong sidecar nhưng cập nhật MANIFEST.json để cô lập kiểm tra sidecar.
    paths["sha"].write_text(f"{'a' * 64}  {paths['tar'].name}\n", encoding="utf-8")
    manifest_path = _write_manifest(
        tmp_path,
        [paths["tar"], paths["sha"], paths["cohort_manifest"]],
    )

    report = verify_m1_bbl_download(tmp_path, manifest_path)
    assert report["status"] == "FAIL"
    assert any("Sidecar lệch SHA-256" in problem for problem in report["problems"])
    assert main(["--root", str(tmp_path), "--manifest", str(manifest_path)]) == 1


def test_verify_m1_bbl_download_missing_file(tmp_path: Path) -> None:
    manifest_path, paths = _build_bbl_fixture(tmp_path)
    missing_rel = paths["cohort_manifest"].relative_to(tmp_path).as_posix()
    paths["cohort_manifest"].unlink()

    report = verify_m1_bbl_download(tmp_path, manifest_path)
    assert report["status"] == "FAIL"
    assert report["missing_files"] == [missing_rel]
    assert any("Thiếu tệp theo MANIFEST" in problem for problem in report["problems"])
    assert main(["--root", str(tmp_path), "--manifest", str(manifest_path)]) == 1


def test_verify_m1_bbl_download_extra_file(tmp_path: Path) -> None:
    manifest_path, paths = _build_bbl_fixture(tmp_path)
    extra = paths["tar"].parent / "cohort_0151_bbl_artifacts.bak_extra.tar.gz"
    extra.write_bytes(b"unexpected")
    extra_rel = extra.relative_to(tmp_path).as_posix()

    report = verify_m1_bbl_download(tmp_path, manifest_path)
    assert report["status"] == "FAIL"
    assert report["extra_files"] == [extra_rel]
    assert any("Thừa tệp không có trong MANIFEST" in problem for problem in report["problems"])
    assert main(["--root", str(tmp_path), "--manifest", str(manifest_path)]) == 1


def test_verify_m1_bbl_download_unreadable_cohort_manifest(tmp_path: Path) -> None:
    _, paths = _build_bbl_fixture(tmp_path)
    paths["cohort_manifest"].write_text("{invalid json", encoding="utf-8")
    manifest_path = _write_manifest(
        tmp_path,
        [paths["tar"], paths["sha"], paths["cohort_manifest"]],
    )

    report = verify_m1_bbl_download(tmp_path, manifest_path)
    assert report["status"] == "FAIL"
    assert any("Manifest cohort không đọc được" in problem for problem in report["problems"])
    assert main(["--root", str(tmp_path), "--manifest", str(manifest_path)]) == 1
