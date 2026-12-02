"""Đối chiếu lịch sử Kaggle với bài đã được arXiv xác nhận trước khi ghi metadata."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from src.m1.arxiv.dates import _calendar_day_utc
from src.m1.arxiv.kaggle.dates import _parse_iso_date


def apply_verified_history(store, mssv: str, arxiv_id: str, candidate: dict,
                           provenance: dict) -> bool:
    """Apply candidate dates only to a freshly arXiv-confirmed, matching paper.

    The caller must supply freshly validated arXiv discovery; this function
    checks existing metadata for consistency before changing anything.
    """
    from src.m1.arxiv import history as arxiv_history
    if provenance.get('provenance_policy') != 'm1-kaggle-reconcile-v2':
        return False
    meta = store.read_metadata(mssv, arxiv_id)
    existing_history = meta['provenance'].get('version_history')
    if meta.get('status') == 'complete' and not (
        isinstance(existing_history, dict)
        and existing_history.get('provider') == 'kaggle_snapshot'
    ):
        return False
    if existing_history and existing_history.get('provider') != 'kaggle_snapshot':
        return False
    versions = meta.get('versions') or []
    ids = [v.get('versioned_id') for v in versions]
    dates = candidate.get('dates') or []
    if ids != candidate.get('version_ids') or len(ids) < 2 or len(dates) != len(ids):
        return False
    if (provenance.get('status') != 'complete'
            or not isinstance(provenance.get('snapshot_sha256'), str)
            or re.fullmatch(r'[0-9a-f]{64}', provenance['snapshot_sha256']) is None
            or provenance.get('dataset') != 'Cornell-University/arxiv'
            or provenance.get('comparison_precision') != 'calendar_day_utc'
            or not isinstance(provenance.get('index_sha256'), str)
            or re.fullmatch(r'[0-9a-f]{64}', provenance['index_sha256']) is None):
        return False
    if not all(_parse_iso_date(d) == d for d in dates) or dates != sorted(dates):
        return False
    discovery = (meta['provenance'].get('arxiv') or {}).get('snapshot') or {}
    if (discovery.get('status') != 'found' or discovery.get('http_status') != 200
            or discovery.get('version_status') != 'resolved'
            or discovery.get('version_ids') != ids
            or _calendar_day_utc(discovery.get('updated')) != dates[-1]
            or _parse_iso_date(meta.get('submission_date')) != dates[0]):
        return False
    if any(v.get('date') and _calendar_day_utc(v['date']) != dates[i] for i, v in enumerate(versions)):
        return False
    # TODO: version_history chỉ lấy từ Atom — chờ quyết định.
    # Giữ cách ghi v1 nhất quán với arXiv; chỉ dùng ngày ứng viên
    # cho các lần sửa đổi. Bằng chứng từ nhà cung cấp vẫn tách biệt với arXiv.
    complete_metadata = meta.get('status') == 'complete'
    for i, item in enumerate(versions):
        existing_date = item.get('date')
        if complete_metadata and existing_date and _calendar_day_utc(existing_date) != dates[i]:
            return False
        item['date'] = (existing_date if complete_metadata and existing_date else
                        meta['submission_date'] if i == 0 else dates[i])
        item['date_status'] = 'verified'
    if not complete_metadata:
        meta['revised_dates'] = dates[1:]
    history_dates = (meta['revised_dates'] if complete_metadata
                     and meta['revised_dates'] is not None else dates[1:])
    meta['provenance']['version_history'] = dict(
        provider='kaggle_snapshot', query_identifier=arxiv_id,
        retrieved_at=datetime.now(timezone.utc).isoformat(), snapshot=history_dates,
        snapshot_sha256=provenance['snapshot_sha256'], dataset=provenance['dataset'],
        snapshot_time=provenance.get('snapshot_time', 'unknown'),
        source_record=candidate,
        downloaded_at=provenance.get('downloaded_at'),
        provider_updated_at=provenance.get('provider_updated_at'),
        index_sha256=provenance['index_sha256'],
        comparison_precision='calendar_day_utc',
        provenance_policy='m1-kaggle-reconcile-v2')
    if not complete_metadata:
        meta['missing_fields'] = [f for f in meta['missing_fields'] if f != 'version_history']
    store.save_metadata(mssv, arxiv_id, meta)
    return arxiv_history._cached(store.read_metadata(mssv, arxiv_id))
