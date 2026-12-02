"""Bí danh tương thích của ``src.m1.phases.checkpoint``.

Mã đã chuyển nguyên vẹn sang module mới. Module này thay chính nó trong
``sys.modules`` bằng module mới, nên ``src.m1_phase_modules.checkpoint`` và ``src.m1.phases.checkpoint``
là cùng một đối tượng: import, gọi hàm và ``patch()`` theo tên cũ đều tác động code đang chạy.
"""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("src.m1.phases.checkpoint")
