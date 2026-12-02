"""Bí danh tương thích của ``src.m1.runtime.measured_run``.

Mã đã chuyển nguyên vẹn sang module mới. Module này thay chính nó trong
``sys.modules`` bằng module mới, nên ``src.benchmark_runner`` và
``src.m1.runtime.measured_run`` là cùng một đối tượng: import, gọi hàm và
``patch("src.benchmark_runner.X")`` đều tác động đúng code đang chạy.
"""
import importlib
import sys

sys.modules[__name__] = importlib.import_module("src.m1.runtime.measured_run")
