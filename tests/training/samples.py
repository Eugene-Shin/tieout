"""합성 숫자로 만든 학습 문제. 실제 공시가 아니다."""

from datetime import date
from decimal import Decimal

from training.problem import Cause, Line, Problem
from worker.parsing.model import Scope

MILLION = 1_000_000


def line(
    name: str, shown: int, prior: int | None = None, other: int | None = None, weight: int = 1
) -> Line:
    def won(value: int | None) -> Decimal | None:
        return None if value is None else Decimal(value * MILLION)

    return Line(
        concept=f"test_{name}",
        label=name,
        weight=Decimal(weight),
        shown=Decimal(shown * MILLION),
        decimals=-6,
        prior=won(prior),
        other_scope=won(other),
    )


def clean() -> Problem:
    """862 + 415 - 73 = 1204"""
    return Problem(
        id="P1",
        corp_code="00000001",
        rcept_no="20260101000001",
        scope=Scope.CONSOLIDATED,
        start=None,
        end=date(2025, 12, 31),
        lines=(
            line("합계", 1204, 1101, 903),
            line("현금", 862, 791, 640),
            line("재고", 415, 377, 318),
            line("충당금", 73, 67, 55, weight=-1),
        ),
    )


def broken() -> Problem:
    """재고(R03)에 전기 값을 적은 문제."""
    problem = clean()
    lines = list(problem.lines)
    lines[2] = line("재고", 377, 377, 318)
    return problem.model_copy(
        update={
            "id": "P2",
            "lines": tuple(lines),
            "cause": Cause.PRIOR,
            "row": "R03",
            "original": Decimal(415 * MILLION),
        }
    )
