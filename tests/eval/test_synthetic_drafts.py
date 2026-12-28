import random
from collections import Counter
from pathlib import Path

from eval.synthetic.drafts import Situation, describe, main, make, situation_of
from eval.synthetic.grade import table
from tests.eval.test_synthetic_grade import _answer
from tests.eval.test_synthetic_tables import _corpus
from tests.training.samples import clean, line
from training.problem import Cause, Problem, load_problems


def _wide() -> Problem:
    lines = [line("합계", 2100, 1810)]
    names = ("매출채권", "재고", "현금", "비품", "선급금", "기타")
    now, prior = (100, 200, 300, 400, 500, 600), (110, 190, 310, 370, 480, 350)
    lines += [line(n, a, b) for n, a, b in zip(names, now, prior, strict=True)]
    return clean().model_copy(update={"lines": tuple(lines)})


def _make(situation: Situation) -> tuple[Problem, ...]:
    made = make(_wide(), situation, Cause.UNIT, random.Random(1))  # noqa: S311
    assert made
    assert made[0].has_error()
    return made


def test_one_error_is_kept_whether_or_not_code_can_settle_it() -> None:
    (problem,) = _make(Situation.ONE)
    assert problem.cause is Cause.UNIT


def test_two_errors_share_one_table_and_sit_in_different_rows() -> None:
    first, second = _make(Situation.TWO)
    assert first.lines == second.lines
    assert first.id == second.id
    assert first.cause is not second.cause
    assert not {*first.rows} & {*second.rows}


def test_a_stale_total_matches_no_listed_cause() -> None:
    (problem,) = _make(Situation.STALE)
    assert problem.lines[0].shown == _wide().lines[0].shown
    changed = [
        i for i, (a, b) in enumerate(zip(problem.lines, _wide().lines, strict=True)) if a != b
    ]
    assert len(changed) == 1
    # 틀린 것은 새로 고친 항목이 아니라 그대로 둔 합계다.
    assert (problem.cause, problem.row, problem.changed) == (Cause.UNLISTED, None, "R01")


def test_either_of_two_errors_is_a_right_answer() -> None:
    pair = [p.model_copy(update={"id": "eval-1-d2"}) for p in _make(Situation.TWO)]
    computed = int(pair[0].recalculation().computed)
    rows = [{"id": pair[0].id, "content": _answer(p.row, str(p.cause), computed)} for p in pair]
    assert "| 한 표에 오류 둘 | 1 | " in table(pair, {"모델": rows})
    assert "| 1 (100%, 21~100%) |" in table(pair, {"모델": rows})


def test_every_situation_is_filled_and_described(tmp_path: Path) -> None:
    out = tmp_path / "out"
    assert main([*_corpus(tmp_path), "--out", str(out), "--each", "3"]) == 0
    problems = load_problems(out / "draft.jsonl")
    ids = {p.id: situation_of(p) for p in problems}
    assert Counter(ids.values()) == dict.fromkeys(Situation, 3)
    text = describe(problems)
    assert "| 한 표에 오류 둘 | 3 |" in text
    assert "실제 초안이 아니라" in (out / "draft.md").read_text(encoding="utf-8")
