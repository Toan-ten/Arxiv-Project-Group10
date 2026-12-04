"""Dựng và dùng lại chỉ mục ứng viên, venue từ snapshot Kaggle đã xác minh."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import time
from datetime import datetime, timezone
from typing import Iterable

from src.m1.common import log_progress
from src.m1.arxiv.dates import _calendar_day_utc
from src.m1.arxiv.kaggle.snapshot import (
    SNAPSHOT_PROGRESS_INTERVAL_SECONDS,
    _file_signature,
    _progress_message,
    _sha256_with_progress,
    _verified_file_sha256,
    file_sha256,
)
from src.m1.storage.contract import _atomic_json

VENUE_INDEX_SCHEMA_VERSION = 1


def build_candidate_index(snapshot: str | Path, pairs: Iterable[tuple[str, str]],
                          output: str | Path, *, expected_sha256: str | None = None) -> dict:
    """Quét một snapshot tìm đúng các ID được giao và ghi chỉ mục ứng viên nguyên tử.

    Bản ghi trùng hoặc sai định dạng không bao giờ được chấp nhận làm ứng viên.
    Quá trình quét bị ngắt không để lại chỉ mục hoàn tất và không đụng tệp corpus hiện có.
    """
    snapshot, output = Path(snapshot), Path(output)
    selected = list(pairs)
    ids = [a for _, a in selected]
    if len(set(ids)) != len(ids):
        raise ValueError('duplicate target ID')
    snapshot_manifest_path = snapshot.with_name('snapshot.manifest.json')
    try:
        snapshot_manifest = json.loads(snapshot_manifest_path.read_text(encoding='utf-8'))
        if not isinstance(snapshot_manifest, dict):
            raise ValueError('snapshot manifest is not an object')
        manifest_sha256 = snapshot_manifest.get('sha256')
        if not isinstance(manifest_sha256, str) or re.fullmatch(r'[0-9a-f]{64}', manifest_sha256) is None:
            raise ValueError('snapshot manifest checksum is invalid')
    except FileNotFoundError:
        snapshot_manifest = {}
        manifest_sha256 = None
    if expected_sha256 is not None and re.fullmatch(r'[0-9a-f]{64}', expected_sha256) is None:
        raise ValueError('expected snapshot checksum is invalid')
    if expected_sha256 and manifest_sha256 and expected_sha256 != manifest_sha256:
        raise ValueError('snapshot manifest checksum mismatch')
    trusted_sha256 = expected_sha256 or manifest_sha256
    compressed = snapshot.suffix == '.gz'
    checksum_seconds = None
    if compressed:
        # Duyệt gzip trả về từng dòng đã giải nén; vì vậy hãy băm dữ liệu nén
        # trước và sau khi quét để tiếp tục phát hiện tệp bị thay đổi.
        checksum, checksum_seconds = _sha256_with_progress(
            snapshot, 'xác minh SHA-256 snapshot trước khi quét index')
        if trusted_sha256 and checksum != trusted_sha256:
            raise ValueError('snapshot checksum mismatch')
        trusted_sha256 = checksum
        snapshot_signature = snapshot.stat()
        scan_digest = None
    else:
        snapshot_signature = snapshot.stat()
        scan_digest = hashlib.sha256()
        checksum = None
    target = set(ids)
    candidates, invalid, duplicate, seen = {}, set(), set(), set()
    errors = 0
    started = time.monotonic()
    last_report = started
    scanned_bytes = 0
    scanned_lines = 0
    snapshot_size = snapshot_signature.st_size if not compressed else None
    log_progress(f"Kaggle: bắt đầu quét snapshot để dựng index ({len(ids):,} ID mục tiêu).",
          flush=True)
    opener = gzip.open if compressed else open
    with opener(snapshot, 'rb') as stream:
        opened_signature = os.fstat(stream.fileno())
        if not compressed and (
                opened_signature.st_dev != snapshot_signature.st_dev
                or opened_signature.st_ino != snapshot_signature.st_ino):
            raise ValueError('snapshot changed before scanning')
        for raw in stream:
            if scan_digest is not None:
                scan_digest.update(raw)
            scanned_bytes += len(raw)
            scanned_lines += 1
            now = time.monotonic()
            if now - last_report >= SNAPSHOT_PROGRESS_INTERVAL_SECONDS:
                log_progress(_progress_message('quét snapshot để dựng index', scanned_bytes,
                                        snapshot_size, started)
                      + f" Dòng: {scanned_lines:,}; ID khớp: {len(candidates):,}/{len(ids):,}.",
                      flush=True)
                last_report = now
            try:
                record = json.loads(raw.decode('utf-8'))
                if not isinstance(record, dict):
                    raise ValueError('record is not an object')
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                errors += 1
                continue
            aid = record.get('id')
            if not isinstance(aid, str) or aid not in target:
                continue
            if aid in seen:
                duplicate.add(aid)
                candidates.pop(aid, None)
                continue
            seen.add(aid)
            versions = record.get('versions')
            if not isinstance(versions, list) or not versions or not all(isinstance(v, dict) for v in versions):
                invalid.add(aid)
                continue
            names = [v.get('version') for v in versions]
            dates = [_calendar_day_utc(v.get('created')) for v in versions]
            if (names != [f'v{i}' for i in range(1, len(versions) + 1)]
                    or not all(dates) or dates != sorted(dates)):
                invalid.add(aid)
                continue
            parsed = record.get('authors_parsed')
            authors = None
            if isinstance(parsed, list) and parsed and all(isinstance(x, list) and len(x) >= 2 and all(isinstance(y, str) for y in x) for x in parsed):
                authors = [' '.join(part.strip() for part in [x[1], x[0], *x[2:]] if part.strip()) for x in parsed]
            candidates[aid] = dict(version_ids=[aid + name for name in names], dates=dates,
                                   authors=authors, authors_raw=record.get('authors'),
                                   title=record.get('title'), withdrawal_hint=record.get('comments'))
    scan_seconds = time.monotonic() - started
    log_progress(f"Kaggle: quét snapshot hoàn tất ({scanned_lines:,} dòng; "
          f"{len(candidates):,}/{len(ids):,} ID khớp trong {scan_seconds:.1f}s).",
          flush=True)
    final_signature = snapshot.stat()
    if (final_signature.st_dev, final_signature.st_ino, final_signature.st_size,
            final_signature.st_mtime_ns) != (
            snapshot_signature.st_dev, snapshot_signature.st_ino,
            snapshot_signature.st_size, snapshot_signature.st_mtime_ns):
        raise ValueError('snapshot changed while scanning')
    if scan_digest is not None:
        checksum = scan_digest.hexdigest()
        if trusted_sha256 and checksum != trusted_sha256:
            raise ValueError('snapshot changed or checksum mismatched while scanning')
    else:
        final_checksum, final_checksum_seconds = _sha256_with_progress(
            snapshot, 'xác minh SHA-256 snapshot sau khi quét index')
        checksum_seconds += final_checksum_seconds
        if final_checksum != checksum:
            raise ValueError('snapshot changed while scanning')
    downloaded_at = snapshot_manifest.get('downloaded_at')
    provider_updated_at = snapshot_manifest.get('provider_updated_at')
    result = dict(schema_version=2, status='complete', snapshot_sha256=checksum,
                  snapshot_size_bytes=snapshot.stat().st_size, snapshot_time='unknown',
                  downloaded_at=downloaded_at, provider_updated_at=provider_updated_at,
                  comparison_precision='calendar_day_utc',
                  dataset='Cornell-University/arxiv', created_at=datetime.now(timezone.utc).isoformat(),
                  targets=sorted(ids), candidates=candidates,
                  diagnostics=dict(invalid_ids=sorted(invalid), duplicate_ids=sorted(duplicate),
                                   missing_ids=sorted(target-seen), malformed_lines=errors),
                  checksum_seconds=checksum_seconds, checksum_in_scan=scan_digest is not None,
                  scan_seconds=scan_seconds,
                  scanned_lines=scanned_lines)
    _atomic_json(output, result)
    return result


def reuse_or_build_index(snapshot: str | Path, pairs: Iterable[tuple[str, str]],
                         cache_dir: str | Path, expected_sha256: str) -> dict:
    """Chỉ tái sử dụng chỉ mục hoàn tất khi khớp chính xác snapshot và tập ID mục tiêu."""
    if not isinstance(expected_sha256, str) or re.fullmatch(r'[0-9a-f]{64}', expected_sha256) is None:
        raise ValueError('expected snapshot checksum is invalid')
    selected = list(pairs)
    ids = sorted(a for _, a in selected)
    if len(ids) != len(set(ids)):
        raise ValueError('duplicate target ID')
    precheck_started = time.monotonic()
    _verified_file_sha256(snapshot, expected_sha256)
    precheck_seconds = time.monotonic() - precheck_started
    # Gắn phiên bản hợp đồng parser vào khóa bộ nhớ đệm. Phiên bản 2 chỉ nhận
    # ngày ISO và phân loại nhầm mọi bản ghi Kaggle thực tế có ngày RFC
    # là không hợp lệ; giữ nguyên các chỉ mục đó nhưng không dùng lại.
    key = hashlib.sha256(json.dumps([3, expected_sha256, ids], separators=(',', ':')).encode()).hexdigest()
    root = Path(cache_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / f'candidates_{key}.json'
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if (data['schema_version'] == 2 and data['status'] == 'complete'
                    and data['snapshot_sha256'] == expected_sha256 and data['targets'] == ids
                    and isinstance(data['candidates'], dict) and isinstance(data['diagnostics'], dict)):
                return dict(index_path=str(path), reused=True, index=data,
                            snapshot_precheck_seconds=precheck_seconds,
                            index_checksum_seconds=None, index_scan_seconds=None,
                            checksum_in_scan=data.get('checksum_in_scan', False),
                            index_scanned_lines=None,
                            snapshot_size_bytes=data.get('snapshot_size_bytes'),
                            candidate_count=len(data.get('candidates', {})))
        except (OSError, ValueError, KeyError, TypeError):
            pass
        # Giữ bộ nhớ đệm hỏng làm bằng chứng và từ chối ghi đè.
        raise ValueError('candidate index invalid')
    data = build_candidate_index(snapshot, selected, path, expected_sha256=expected_sha256)
    if data['snapshot_sha256'] != expected_sha256:
        raise ValueError('snapshot changed while scanning')
    return dict(index_path=str(path), reused=False, index=data,
                snapshot_precheck_seconds=precheck_seconds,
                index_checksum_seconds=data.get('checksum_seconds'),
                index_scan_seconds=data.get('scan_seconds'),
                checksum_in_scan=data.get('checksum_in_scan', False),
                index_scanned_lines=data.get('scanned_lines'),
                snapshot_size_bytes=data.get('snapshot_size_bytes'),
                candidate_count=len(data.get('candidates', {})))


def build_venue_index(snapshot: str | Path, arxiv_ids: Iterable[str], output: str | Path,
                      *, expected_sha256: str) -> dict:
    """Đọc ``journal-ref`` của các ID được giao từ snapshot Kaggle đã xác minh.

    Chỉ mục venue tách khỏi chỉ mục ứng viên để không đổi file/sha mà checkpoint
    pha arXiv đã ghim. Bản ghi trùng hoặc hỏng không được nhận; ID vắng là
    ``missing`` chứ không phải "không có venue".
    """
    snapshot, output = Path(snapshot), Path(output)
    ids = sorted(set(arxiv_ids))
    target = set(ids)
    _verified_file_sha256(snapshot, expected_sha256)
    before = _file_signature(snapshot.stat())
    values, seen, duplicate, malformed = {}, set(), set(), 0
    opener = gzip.open if snapshot.suffix == '.gz' else open
    with opener(snapshot, 'rb') as stream:
        for raw in stream:
            if b'"id"' not in raw:
                continue
            try:
                record = json.loads(raw.decode('utf-8'))
            except (UnicodeDecodeError, json.JSONDecodeError):
                malformed += 1
                continue
            aid = record.get('id') if isinstance(record, dict) else None
            if not isinstance(aid, str) or aid not in target:
                continue
            if aid in seen:
                duplicate.add(aid)
                values.pop(aid, None)
                continue
            seen.add(aid)
            journal_ref = record.get('journal-ref')
            values[aid] = journal_ref if isinstance(journal_ref, str) and journal_ref.strip() else None
    if _file_signature(snapshot.stat()) != before:
        raise ValueError('snapshot changed while building venue index')
    result = dict(schema_version=VENUE_INDEX_SCHEMA_VERSION, status='complete',
                  snapshot_sha256=expected_sha256, dataset='Cornell-University/arxiv',
                  field='journal-ref', created_at=datetime.now(timezone.utc).isoformat(),
                  targets=ids, journal_refs=values,
                  diagnostics=dict(missing_ids=sorted(target - seen), duplicate_ids=sorted(duplicate),
                                   malformed_lines=malformed))
    output.parent.mkdir(parents=True, exist_ok=True)
    _atomic_json(output, result)
    return result


def reuse_or_build_venue_index(snapshot: str | Path, arxiv_ids: Iterable[str],
                               cache_dir: str | Path, expected_sha256: str) -> dict:
    """Dùng lại chỉ mục venue chỉ khi đúng snapshot và đúng tập ID."""
    if not isinstance(expected_sha256, str) or re.fullmatch(r'[0-9a-f]{64}', expected_sha256) is None:
        raise ValueError('expected snapshot checksum is invalid')
    ids = sorted(set(arxiv_ids))
    key = hashlib.sha256(json.dumps(['venue', VENUE_INDEX_SCHEMA_VERSION, expected_sha256, ids],
                                    separators=(',', ':')).encode()).hexdigest()
    path = Path(cache_dir) / f'venues_{key}.json'
    if path.exists():
        data = json.loads(path.read_text(encoding='utf-8'))
        if (data.get('schema_version') != VENUE_INDEX_SCHEMA_VERSION or data.get('status') != 'complete'
                or data.get('snapshot_sha256') != expected_sha256 or data.get('targets') != ids
                or not isinstance(data.get('journal_refs'), dict)):
            raise ValueError('venue index invalid')
        return dict(index_path=str(path), reused=True, index=data, index_sha256=file_sha256(path))
    data = build_venue_index(snapshot, ids, path, expected_sha256=expected_sha256)
    return dict(index_path=str(path), reused=False, index=data, index_sha256=file_sha256(path))
