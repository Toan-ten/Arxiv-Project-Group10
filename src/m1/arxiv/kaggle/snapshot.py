"""Chuẩn bị snapshot Kaggle và xác minh checksum tệp với tiến độ."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from datetime import datetime, timezone

from src.m1.common import file_sha256 as _file_sha256, log_progress
from src.m1.storage.contract import _atomic_json

SNAPSHOT_DOWNLOAD_TIMEOUT_SECONDS = 3600
SNAPSHOT_PROGRESS_INTERVAL_SECONDS = 30
_VERIFIED_FILE_HASHES = {}


def _file_signature(info) -> tuple[int, int, int, int]:
    """Nhận diện một thể hiện tệp và thế hệ nội dung đang quan sát."""
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def file_sha256(path: str | Path) -> str:
    """Băm tệp bằng helper chung, giữ điểm gọi tương thích."""
    return _file_sha256(path)


def _format_bytes(value: int) -> str:
    """Định dạng số byte cho thông báo tiến độ."""
    amount = float(value)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if amount < 1024.0 or unit == "TiB":
            return f"{amount:.1f} {unit}"
        amount /= 1024.0
    return f"{amount:.1f} TiB"


def _progress_message(label: str, processed: int, total: int | None,
                      started: float) -> str:
    elapsed = max(time.monotonic() - started, 0.001)
    rate = processed / elapsed
    if total and total > 0:
        percent = min(processed / total * 100.0, 100.0)
        eta = max(total - processed, 0) / rate if rate > 0 else 0.0
        return (f"Kaggle: {label}: {_format_bytes(processed)} / {_format_bytes(total)} "
                f"({percent:.1f}%); {_format_bytes(int(rate))}/s; "
                f"ETA ~{eta:.0f}s.")
    return (f"Kaggle: {label}: {_format_bytes(processed)} đã xử lý; "
            f"{_format_bytes(int(rate))}/s; elapsed {elapsed:.0f}s.")


def _directory_file_bytes(root: Path) -> int:
    """Trả về tổng số byte tệp thường hiện có dưới thư mục tải tạm."""
    total = 0
    for target in root.rglob("*"):
        try:
            if target.is_file() and not target.is_symlink():
                total += target.stat().st_size
        except OSError:
            continue
    return total


def _sha256_with_progress(path: str | Path, label: str) -> tuple[str, float]:
    """Tính SHA-256 của tệp và phát log tiến độ định kỳ theo byte mà không nạp cả tệp vào RAM."""
    target = Path(path)
    total = target.stat().st_size
    started = time.monotonic()
    last_report = started
    processed = 0
    digest = hashlib.sha256()
    log_progress(f"Kaggle: {label}: bắt đầu ({_format_bytes(total)}).", flush=True)
    with target.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
            processed += len(block)
            now = time.monotonic()
            if now - last_report >= SNAPSHOT_PROGRESS_INTERVAL_SECONDS:
                log_progress(_progress_message(label, processed, total, started), flush=True)
                last_report = now
    elapsed = time.monotonic() - started
    log_progress(f"Kaggle: {label}: hoàn tất ({_format_bytes(processed)} trong {elapsed:.1f}s).",
          flush=True)
    return digest.hexdigest(), elapsed


def _copy_with_progress(source, destination, total: int, label: str) -> tuple[int, float]:
    """Sao chép luồng theo khối giới hạn và báo cáo tiến độ giải nén."""
    started = time.monotonic()
    last_report = started
    copied = 0
    while True:
        block = source.read(4 * 1024 * 1024)
        if not block:
            break
        destination.write(block)
        copied += len(block)
        now = time.monotonic()
        if now - last_report >= SNAPSHOT_PROGRESS_INTERVAL_SECONDS:
            log_progress(_progress_message(label, copied, total, started), flush=True)
            last_report = now
    elapsed = time.monotonic() - started
    log_progress(f"Kaggle: {label}: hoàn tất ({_format_bytes(copied)} trong {elapsed:.1f}s).",
          flush=True)
    return copied, elapsed


def _verified_file_sha256(path: str | Path, expected: str) -> str:
    """Tái sử dụng mã băm đã xác minh khi device, inode, kích thước và `mtime` không đổi."""
    resolved = Path(path).expanduser().resolve()
    info = resolved.stat()
    signature = _file_signature(info)
    cached = _VERIFIED_FILE_HASHES.get(str(resolved))
    if cached and cached[0] == signature:
        digest = cached[1]
    else:
        if info.st_size >= 64 * 1024 * 1024:
            digest, _ = _sha256_with_progress(resolved, f'xác minh SHA-256 {resolved.name}')
        else:
            digest = file_sha256(resolved)
        if _file_signature(resolved.stat()) != signature:
            raise ValueError(f'Kaggle evidence input changed while hashing: {resolved.name}')
        _VERIFIED_FILE_HASHES[str(resolved)] = (signature, digest)
    if digest != expected:
        raise ValueError(f'Kaggle evidence input checksum mismatch: {resolved.name}')
    return digest


def _remember_verified_file_sha256(
    path: str | Path, digest: str, *, verified_signature: tuple[int, int, int, int] | None = None,
) -> bool:
    """Ghi nhớ mã băm vừa tính cho chính thể hiện tệp này."""
    resolved = Path(path).expanduser().resolve()
    signature = _file_signature(resolved.stat())
    if verified_signature is not None and signature != verified_signature:
        return False
    _VERIFIED_FILE_HASHES[str(resolved)] = (signature, digest)
    return True


def prepare_snapshot(cache_dir: str | Path, *, token: str) -> dict:
    """Tái sử dụng snapshot hợp lệ hoặc tải tệp tạm bằng Kaggle CLI.

    Yêu cầu token ngay cả khi có snapshot cache hợp lệ. Hiển thị trạng thái tải
    mà không in thông tin xác thực; snapshot cũ không bị ghi đè khi tải lỗi.
    """
    import subprocess
    import sys
    import zipfile

    if not isinstance(token, str) or not token.strip():
        raise ValueError("KAGGLE_API_TOKEN là bắt buộc để chuẩn bị snapshot.")
    token = token.strip()
    root = Path(cache_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / 'arxiv-metadata-oai-snapshot.json'
    manifest = root / 'snapshot.manifest.json'
    overall_started = time.monotonic()
    if path.exists() or manifest.exists():
        try:
            saved = json.loads(manifest.read_text(encoding='utf-8'))
            if not path.is_file():
                raise ValueError('snapshot checksum mismatch')
            hash_signature = _file_signature(path.stat())
            actual_sha, checksum_seconds = _sha256_with_progress(
                path, 'xác minh SHA-256 snapshot cache')
            if _file_signature(path.stat()) != hash_signature:
                raise ValueError('snapshot changed while verifying cache')
            if saved['sha256'] != actual_sha:
                raise ValueError('snapshot checksum mismatch')
            _remember_verified_file_sha256(
                path, actual_sha, verified_signature=hash_signature,
            )
            log_progress('Kaggle: snapshot cache hợp lệ; dùng lại bản đã xác minh.', flush=True)
            return dict(status='ready', source='cached', snapshot_path=str(path),
                        snapshot_sha256=saved['sha256'], snapshot_time=saved.get('snapshot_time', 'unknown'),
                        downloaded_at=saved.get('downloaded_at'),
                        provider_updated_at=saved.get('provider_updated_at'),
                        extraction_seconds=0.0, json_validation_seconds=0.0,
                        checksum_seconds=checksum_seconds, publish_seconds=0.0,
                        validation_seconds=time.monotonic()-overall_started,
                        snapshot_prepare_seconds=time.monotonic()-overall_started,
                        download_seconds=0.0)
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            log_progress('Kaggle: snapshot cache không hợp lệ; giữ nguyên tệp và chuyển sang arXiv.', flush=True)
            return dict(status='fallback', reason='invalid_existing_cache', download_seconds=None,
                        validation_seconds=time.monotonic()-overall_started,
                        snapshot_prepare_seconds=time.monotonic()-overall_started)
    try:
        with tempfile.TemporaryDirectory(prefix='.kaggle-', dir=root) as tmp:
            temporary = Path(tmp)
            env = os.environ.copy()
            env['KAGGLE_API_TOKEN'] = token
            download_started = time.monotonic()
            command = [sys.executable, '-c', 'from kaggle.cli import main; main()', 'datasets', 'download',
                       '-d', 'Cornell-University/arxiv', '-f', path.name, '-p', str(temporary)]
            log_progress('Kaggle: bắt đầu tải snapshot arXiv; giới hạn thời gian là 60 phút.', flush=True)
            proc = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
            deadline = download_started + SNAPSHOT_DOWNLOAD_TIMEOUT_SECONDS
            try:
                while True:
                    returncode = proc.poll()
                    if returncode is not None:
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        proc.kill()
                        proc.wait()
                        raise subprocess.TimeoutExpired(command, SNAPSHOT_DOWNLOAD_TIMEOUT_SECONDS)
                    try:
                        proc.wait(timeout=min(SNAPSHOT_PROGRESS_INTERVAL_SECONDS, remaining))
                    except subprocess.TimeoutExpired:
                        downloaded_bytes = _directory_file_bytes(temporary)
                        progress = _progress_message('dung lượng tệp tạm', downloaded_bytes,
                                                     None, download_started)
                        log_progress('Kaggle: vẫn đang tải snapshot; '
                              + progress.removeprefix('Kaggle: '), flush=True)
            except KeyboardInterrupt:
                if proc.poll() is None:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        try:
                            proc.kill()
                        except OSError:
                            pass
                        proc.wait()
                log_progress('Kaggle: đã dừng tiến trình tải; tệp tạm sẽ được dọn.', flush=True)
                raise
            download_seconds = time.monotonic()-download_started
            if proc.returncode:
                log_progress('Kaggle: tải snapshot thất bại; quy trình sẽ dùng arXiv dự phòng.', flush=True)
                return dict(status='fallback', reason='kaggle_download_failed',
                            error_type='KaggleDownloadError', download_seconds=download_seconds,
                            validation_seconds=None,
                            snapshot_prepare_seconds=time.monotonic()-overall_started)
            log_progress('Kaggle: tải xong; đang kiểm tra snapshot và tính SHA-256.', flush=True)
            validation_started = time.monotonic()
            extraction_seconds = 0.0
            json_validation_seconds = 0.0
            checksum_seconds = 0.0
            publish_seconds = 0.0
            raw = temporary / path.name
            archive = temporary / (path.name + '.zip')
            if not raw.is_file() and archive.is_file():
                log_progress(f'Kaggle: snapshot là ZIP; bắt đầu giải nén JSON '
                      f'({_format_bytes(archive.stat().st_size)} nén).', flush=True)
                extraction_started = time.monotonic()
                with zipfile.ZipFile(archive) as zf:
                    members = [m for m in zf.infolist() if m.filename == path.name and not m.is_dir()]
                    if len(members) != 1:
                        raise ValueError('snapshot archive has unexpected members')
                    with zf.open(members[0]) as source, raw.open('xb') as output:
                        _copy_with_progress(source, output, members[0].file_size,
                                            'giải nén snapshot JSON')
                extraction_seconds = time.monotonic() - extraction_started
            if not raw.is_file():
                raise ValueError('snapshot file missing')
            log_progress('Kaggle: kiểm tra bản ghi JSONL đầu tiên.', flush=True)
            json_validation_started = time.monotonic()
            with raw.open('rb') as stream:
                first = json.loads(stream.readline().decode('utf-8'))
                if not isinstance(first, dict) or 'id' not in first:
                    raise ValueError('invalid snapshot')
            json_validation_seconds = time.monotonic() - json_validation_started
            digest, checksum_seconds = _sha256_with_progress(
                raw, 'tính SHA-256 snapshot JSON')
            verified_raw_signature = _file_signature(raw.stat())
            metadata = dict(dataset='Cornell-University/arxiv', snapshot_time='unknown',
                            downloaded_at=datetime.now(timezone.utc).isoformat(),
                            provider_updated_at=None,
                            size_bytes=raw.stat().st_size, sha256=digest)
            # Quy trình yêu cầu một tiến trình ghi cho mỗi bộ nhớ đệm. Cả hai tệp phải
            # chưa tồn tại; nếu tiến trình dừng giữa hai lần thay thế nguyên tử, sẽ phát hiện khi tiếp tục.
            if path.exists() or manifest.exists():
                raise FileExistsError('snapshot cache appeared during download')
            publish_started = time.monotonic()
            os.replace(raw, path)
            _atomic_json(manifest, metadata)
            _remember_verified_file_sha256(
                path, digest, verified_signature=verified_raw_signature,
            )
            publish_seconds = time.monotonic() - publish_started
            validation_seconds = time.monotonic() - validation_started
            snapshot_prepare_seconds = time.monotonic() - overall_started
            log_progress(f'Kaggle: snapshot đã xác minh và lưu vào cache; '
                  f'tổng xử lý sau tải {validation_seconds:.1f}s.', flush=True)
            return dict(status='ready', source='downloaded', snapshot_path=str(path),
                        snapshot_sha256=digest, snapshot_time='unknown',
                        downloaded_at=metadata['downloaded_at'], provider_updated_at=None,
                        download_seconds=download_seconds,
                        extraction_seconds=extraction_seconds,
                        json_validation_seconds=json_validation_seconds,
                        checksum_seconds=checksum_seconds,
                        publish_seconds=publish_seconds,
                        validation_seconds=validation_seconds,
                        snapshot_prepare_seconds=snapshot_prepare_seconds)
    except subprocess.TimeoutExpired:
        log_progress('Kaggle: quá thời hạn tải 60 phút; chuyển sang xác minh trực tiếp bằng arXiv.', flush=True)
        return dict(status='fallback', reason='download_timeout', error_type='TimeoutExpired',
                    download_seconds=(time.monotonic() - download_started
                                      if 'download_started' in locals() else None),
                    validation_seconds=None,
                    snapshot_prepare_seconds=time.monotonic()-overall_started)
    except (OSError, ValueError, UnicodeError, json.JSONDecodeError, zipfile.BadZipFile) as exc:
        log_progress('Kaggle: không tải hoặc xác minh được snapshot; chuyển sang arXiv.', flush=True)
        scope = locals()
        return dict(status='fallback', reason='download_or_validation_failed',
                    error_type=type(exc).__name__,
                    download_seconds=scope.get('download_seconds'),
                    extraction_seconds=scope.get('extraction_seconds'),
                    json_validation_seconds=scope.get('json_validation_seconds'),
                    checksum_seconds=scope.get('checksum_seconds'),
                    publish_seconds=scope.get('publish_seconds'),
                    validation_seconds=(time.monotonic() - scope['validation_started']
                                        if 'validation_started' in scope else None),
                    snapshot_prepare_seconds=time.monotonic()-overall_started)
