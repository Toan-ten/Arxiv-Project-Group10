"""So sánh ứng viên Kaggle với discovery arXiv và lưu, kiểm tra bằng chứng chênh lệch."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
from datetime import datetime, timezone

from src.m1.arxiv.dates import _calendar_day_utc
from src.m1.arxiv.kaggle.snapshot import _verified_file_sha256, file_sha256

_VERIFIED_INDEXES = {}


def compare_candidate_to_discovery(candidate: dict | None, discovery: dict) -> dict:
    """So sánh độ phủ đúng từng phiên bản và hai mốc ngày đầu/cuối ở mức ngày lịch UTC."""
    if (not isinstance(discovery, dict) or discovery.get('status') != 'found'
            or discovery.get('http_status') != 200
            or discovery.get('version_status') != 'resolved'):
        return dict(status='unusable', mismatches=['arxiv_discovery_unverified'])
    if not isinstance(candidate, dict):
        return dict(status='unusable', mismatches=['kaggle_record_missing_or_invalid'])
    version_ids, dates = candidate.get('version_ids'), candidate.get('dates')
    if (not isinstance(version_ids, list) or not version_ids
            or not isinstance(dates, list) or len(dates) != len(version_ids)
            or any(not isinstance(value, str) or _calendar_day_utc(value) != value for value in dates)
            or version_ids != [discovery['arxiv_id'] + f'v{n}' for n in range(1, len(version_ids) + 1)]):
        return dict(status='unusable', mismatches=['kaggle_record_invalid'])
    mismatches = []
    if discovery.get('version_ids') != version_ids:
        mismatches.append('version_ids')
    date_checks = []
    for label, arxiv_value, kaggle_value in (
        ('v1', discovery.get('published'), dates[0]),
        ('latest', discovery.get('updated'), dates[-1]),
    ):
        arxiv_day = _calendar_day_utc(arxiv_value)
        date_checks.append(dict(version=label, arxiv_day_utc=arxiv_day, kaggle_day_utc=kaggle_value))
        if arxiv_day is None:
            mismatches.append(f'{label}_arxiv_date_unavailable')
        elif arxiv_day != kaggle_value:
            mismatches.append(f'{label}_date')
    return dict(status='match' if not mismatches else 'discrepancy',
                mismatches=mismatches, date_checks=date_checks,
                comparison_precision='calendar_day_utc')


def persist_discrepancy_evidence(evidence: dict, *, evidence_root: str | Path,
                                 checkpoint_root: str | Path, session_id: str) -> dict:
    """Ghi bằng chứng JSON bất biến theo phiên và con trỏ mới nhất theo ID một cách nguyên tử."""
    from src.m1.storage.corpus import _atomic_json

    identifier = evidence.get('arxiv_id')
    if not isinstance(identifier, str) or not identifier or not re.fullmatch(r'[A-Za-z0-9./-]+', identifier):
        raise ValueError('invalid arXiv ID for discrepancy evidence')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', session_id):
        raise ValueError('invalid session ID for discrepancy evidence')
    root = Path(evidence_root).expanduser().resolve()
    checkpoints = Path(checkpoint_root).expanduser().resolve()
    key = hashlib.sha256(identifier.encode('utf-8')).hexdigest()
    directory = root / key
    directory.mkdir(parents=True, exist_ok=True)
    checkpoints.mkdir(parents=True, exist_ok=True)
    artifact = directory / f'{session_id}.json'
    sidecar = artifact.with_suffix('.json.sha256')
    payload = (json.dumps(evidence, ensure_ascii=False, sort_keys=True,
                          separators=(',', ':')) + '\n').encode('utf-8')
    digest = hashlib.sha256(payload).hexdigest()
    if artifact.exists() or sidecar.exists():
        if not artifact.is_file() or not sidecar.is_file() or artifact.read_bytes() != payload:
            raise FileExistsError('discrepancy artifact path already contains different or incomplete evidence')
        if sidecar.read_text(encoding='ascii').strip() != digest:
            raise ValueError('existing discrepancy checksum mismatch')
    else:
        _write_exclusive(artifact, payload)
        _write_exclusive(sidecar, (digest + '\n').encode('ascii'))
    pointer = dict(schema_version=1, arxiv_id=identifier, session_id=session_id,
                   artifact_path=str(artifact), sha256=digest,
                   updated_at=datetime.now(timezone.utc).isoformat())
    pointer_path = checkpoints / f'{key}.json'
    _atomic_json(pointer_path, pointer)
    return dict(**pointer, checkpoint_path=str(pointer_path))


def _write_exclusive(path: Path, payload: bytes) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, 'O_NOFOLLOW'):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        raise


def validate_discrepancy_checkpoint(pointer_path: str | Path) -> dict:
    """Kiểm chứng con trỏ, JSON bất biến và sidecar checksum trước khi resume."""
    pointer_path = Path(pointer_path)
    value = json.loads(pointer_path.read_text(encoding='utf-8'))
    artifact = Path(value['artifact_path'])
    sidecar = artifact.with_suffix('.json.sha256')
    digest = file_sha256(artifact)
    if (value.get('schema_version') != 1 or digest != value.get('sha256')
            or sidecar.read_text(encoding='ascii').strip() != digest):
        raise ValueError(f'discrepancy evidence checksum mismatch: {pointer_path}')
    evidence = json.loads(artifact.read_text(encoding='utf-8'))
    if evidence.get('arxiv_id') != value.get('arxiv_id') or evidence.get('session_id') != value.get('session_id'):
        raise ValueError(f'discrepancy evidence identity mismatch: {pointer_path}')
    key = hashlib.sha256(str(evidence['arxiv_id']).encode('utf-8')).hexdigest()
    if pointer_path.stem != key or artifact.parent.name != key:
        raise ValueError(f'discrepancy evidence path mismatch: {pointer_path}')
    kaggle = evidence.get('kaggle')
    if isinstance(kaggle, dict):
        snapshot_path, index_path = kaggle.get('snapshot_path'), kaggle.get('index_path')
        snapshot_sha, index_sha = kaggle.get('snapshot_sha256'), kaggle.get('index_sha256')
        if (not isinstance(snapshot_path, str) or not isinstance(index_path, str)
                or not isinstance(snapshot_sha, str) or not isinstance(index_sha, str)):
            raise ValueError(f'discrepancy Kaggle provenance incomplete: {pointer_path}')
        _verified_file_sha256(snapshot_path, snapshot_sha)
        _verified_file_sha256(index_path, index_sha)
        index_resolved = str(Path(index_path).expanduser().resolve())
        cached_index = _VERIFIED_INDEXES.get(index_resolved)
        if cached_index is None:
            index = json.loads(Path(index_path).read_text(encoding='utf-8'))
            candidate = index.get('candidates', {}).get(evidence['arxiv_id'])
            diagnostic = kaggle.get('diagnostic')
            diagnostic_field = {"duplicate": "duplicate_ids", "invalid": "invalid_ids",
                                "missing": "missing_ids"}.get(diagnostic)
            record_matches = (
                isinstance(candidate, dict)
                and candidate.get('version_ids') == kaggle.get('version_ids')
                and candidate.get('dates') == kaggle.get('dates')
            ) or (
                candidate is None and diagnostic_field is not None
                and evidence['arxiv_id'] in index.get('diagnostics', {}).get(diagnostic_field, [])
                and kaggle.get('version_ids') is None and kaggle.get('dates') is None
            )
            if (index.get('schema_version') != 2 or index.get('status') != 'complete'
                    or index.get('snapshot_sha256') != snapshot_sha
                    or index.get('comparison_precision') != 'calendar_day_utc'
                    or not record_matches):
                raise ValueError(f'discrepancy index record mismatch: {pointer_path}')
            _VERIFIED_INDEXES[index_resolved] = index
        else:
            candidate = cached_index.get('candidates', {}).get(evidence['arxiv_id'])
            diagnostic_field = {"duplicate": "duplicate_ids", "invalid": "invalid_ids",
                                "missing": "missing_ids"}.get(kaggle.get('diagnostic'))
            record_matches = (
                isinstance(candidate, dict)
                and candidate.get('version_ids') == kaggle.get('version_ids')
                and candidate.get('dates') == kaggle.get('dates')
            ) or (
                candidate is None and diagnostic_field is not None
                and evidence['arxiv_id'] in cached_index.get('diagnostics', {}).get(diagnostic_field, [])
                and kaggle.get('version_ids') is None and kaggle.get('dates') is None
            )
            if cached_index.get('snapshot_sha256') != snapshot_sha or not record_matches:
                raise ValueError(f'discrepancy index record mismatch: {pointer_path}')
    return value


def validate_discrepancy_checkpoints(checkpoint_root: str | Path,
                                    evidence_root: str | Path | None = None) -> list[dict]:
    """Kiểm chứng các con trỏ và khôi phục con trỏ thiếu từ bằng chứng bền vững mồ côi."""
    root = Path(checkpoint_root)
    root.mkdir(parents=True, exist_ok=True)
    if evidence_root is not None:
        evidence_base = Path(evidence_root)
        from src.m1.storage.corpus import _atomic_json
        for directory in sorted(evidence_base.iterdir()) if evidence_base.exists() else []:
            if not directory.is_dir():
                continue
            candidates = []
            for artifact in directory.glob('*.json'):
                sidecar = artifact.with_suffix('.json.sha256')
                if not sidecar.is_file():
                    continue
                digest = file_sha256(artifact)
                if sidecar.read_text(encoding='ascii').strip() != digest:
                    raise ValueError(f'discrepancy evidence checksum mismatch: {artifact}')
                evidence = json.loads(artifact.read_text(encoding='utf-8'))
                if hashlib.sha256(str(evidence.get('arxiv_id', '')).encode('utf-8')).hexdigest() != directory.name:
                    raise ValueError(f'discrepancy evidence ID/path mismatch: {artifact}')
                candidates.append((evidence.get('observed_at', ''), artifact, evidence, digest))
            if not candidates:
                continue
            _observed, artifact, evidence, digest = max(candidates, key=lambda item: item[0])
            pointer_path = root / f'{directory.name}.json'
            if not pointer_path.exists():
                _atomic_json(pointer_path, dict(
                    schema_version=1, arxiv_id=evidence['arxiv_id'],
                    session_id=evidence['session_id'], artifact_path=str(artifact),
                    sha256=digest,
                    updated_at=datetime.now(timezone.utc).isoformat(),
                    recovered_from_orphan=True,
                ))
    results = []
    for path in sorted(root.glob('*.json')):
        results.append(validate_discrepancy_checkpoint(path))
    return results
