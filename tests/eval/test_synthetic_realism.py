import random
from pathlib import Path
from typing import Any

import pytest

from eval.synthetic.realism import Sample, auc, joint_auc, real_samples, report, synthetic_sample
from tests.eval.test_corrections_score import CLEAN, _change, _pair, _raw, _spec
from tests.training.samples import broken
from training.problem import Cause


def test_auc_measures_how_well_one_feature_separates() -> None:
    assert auc([1, 2, 3], [4, 5, 6]) == 1.0
    # 어느 쪽이 큰지는 상관없다.
    assert auc([4, 5, 6], [1, 2, 3]) == 1.0
    assert auc([1, 1], [1, 1]) == 0.5
    assert auc([1, 3], [2, 2]) == 0.5


def test_a_synthetic_error_becomes_a_sample() -> None:
    sample = synthetic_sample(broken())
    assert sample is not None
    assert (sample.cause, sample.breaks_sum) == (Cause.PRIOR, True)
    assert sample.features["표의 행 수"] == 4
    assert sample.features["틀린 행 수"] == 1
    assert sample.features["틀린 행이 합계임"] == 0


@pytest.mark.parametrize(
    ("before", "breaks"), [((1204, 862, 791), True), ((1653, 862, 791), False)]
)
def test_a_real_error_is_read_from_the_sum_it_belongs_to(
    tmp_path: Path, before: tuple[int, ...], breaks: bool
) -> None:
    pattern: dict[str, Any] = {"pattern": "다른 기간의 금액을 적음", "after": "342000000"}
    raw = _raw(tmp_path, _spec(before), _spec(CLEAN))
    (sample,) = real_samples(_pair(_change(before="791000000", **pattern)), raw)
    assert (sample.cause, sample.breaks_sum) == (Cause.PRIOR, breaks)
    assert sample.features["표의 행 수"] == 3


def test_an_amount_outside_every_sum_is_counted_but_has_no_features(tmp_path: Path) -> None:
    change = _change("ifrs-full_Equity", pattern="부호 반대", before="-1", after="1")
    (sample,) = real_samples(_pair(change), _raw(tmp_path, _spec(CLEAN), _spec(CLEAN)))
    assert sample.breaks_sum is None
    assert sample.features == {}


def _samples(shift: float, count: int = 40) -> list[Sample]:
    rng = random.Random(shift)  # noqa: S311
    return [
        Sample(
            f"{shift}-{n}", Cause.SIGN, True, {"크기": rng.gauss(shift, 1), "다른": rng.random()}
        )
        for n in range(count)
    ]


def test_joint_auc_uses_companies_it_has_not_seen() -> None:
    assert joint_auc(_samples(0), _samples(6)) > 0.95
    assert joint_auc(_samples(0), _samples(0.001)) < 0.7


def test_report_marks_types_that_are_easy_to_tell_apart() -> None:
    text = report(_samples(0), _samples(6))
    assert "| 부호 오류 | 40 | 100% | 40 |" in text
    assert "쉽게 구별됨" in text
    assert "| 크기 |" in text
    few = report(_samples(0, 3), _samples(6))
    assert "표본이 모자람" in few
