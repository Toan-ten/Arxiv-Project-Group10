"""Đồng hồ cố định dùng chung cho fixture golden M1."""
from __future__ import annotations

from datetime import datetime

EPOCH = 1794432000


class FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(EPOCH, tz=tz)
