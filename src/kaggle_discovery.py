"""Bí danh tương thích của ``src.m1.arxiv.kaggle_discovery``.

Mã đã chuyển nguyên vẹn sang module mới. Module này thay chính nó trong
``sys.modules`` bằng module mới, nên ``src.kaggle_discovery`` và ``src.m1.arxiv.kaggle_discovery``
là cùng một đối tượng: import, gọi hàm và ``patch()`` theo tên cũ đều tác động code đang chạy.
"""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("src.m1.arxiv.kaggle_discovery")
