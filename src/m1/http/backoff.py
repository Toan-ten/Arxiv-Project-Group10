"""Tính lịch backoff với vị trí cap và jitter theo cấu hình dịch vụ."""

from collections.abc import Callable


def backoff_delay(
    attempt: int,
    *,
    base: float,
    cap: float,
    growth: float,
    uniform: Callable[[float, float], float],
    exponent_cap: int | None = None,
    cap_after_jitter: bool = False,
    jitter_bounds: tuple[float, float] = (0.0, 1.0),
) -> float:
    """Gọi uniform đúng một lần, sau phép lũy thừa như lịch gốc."""
    exponent = attempt - 1
    if exponent_cap is not None:
        exponent = min(exponent, exponent_cap)
    delay = base * growth ** exponent
    if cap_after_jitter:
        return min(delay + uniform(*jitter_bounds), cap)
    return min(delay, cap) + uniform(*jitter_bounds)
