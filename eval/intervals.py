"""비율의 95% 구간. 표본이 작은 유형이 많아 비율만 적으면 차이를 잘못 읽기 쉽다."""

from math import sqrt

_Z = 1.96


def wilson(hits: int, count: int) -> tuple[float, float]:
    """윌슨 구간. 0%나 100%에 가까운 비율과 작은 표본에서도 0~1을 벗어나지 않는다."""
    share, spread = hits / count, _Z**2 / count
    center = (share + spread / 2) / (1 + spread)
    half = _Z * sqrt(share * (1 - share) / count + spread / (4 * count)) / (1 + spread)
    return max(0.0, center - half), min(1.0, center + half)


def rate(hits: int, count: int) -> str:
    """맞은 수 (비율, 95% 구간)"""
    if not count:
        return "-"
    # 표본이 크면 1%가 안 되는 비율도 가려 적는다.
    digits = 1 if count >= 1_000 else 0
    low, high = (100 * edge for edge in wilson(hits, count))
    return f"{hits:,} ({hits / count:.{digits}%}, {low:.{digits}f}~{high:.{digits}f}%)"
