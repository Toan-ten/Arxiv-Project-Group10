"""Bí danh tương thích của ``src.m1.s2.integration``.

Mã đã chuyển nguyên vẹn sang module mới. Module này thay chính nó trong
``sys.modules`` bằng module mới, nên ``src.s2_integration`` và ``src.m1.s2.integration``
là cùng một đối tượng: import, gọi hàm và ``patch()`` theo tên cũ đều tác động code đang chạy.
"""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("src.m1.s2.integration")
