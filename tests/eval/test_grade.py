import json
from pathlib import Path

import pytest

from eval.base_model.grade import difference_interval, grade, main, question_scores
from eval.base_model.questions import (
    Answer,
    Cause,
    CauseAnswer,
    Kind,
    Question,
    RowsAnswer,
    VerdictAnswer,
    load_questions,
)


def question(kind: Kind, *accept: Answer) -> Question:
    return Question(
        id="Q",
        kind=kind,
        company="가상",
        prompt="",
        row_ids=("R01", "R02", "R03"),
        accept=accept,
        source={},
    )


ROWS = question(Kind.MAPPING, RowsAnswer(rows=("R01", "R02")), RowsAnswer(rows=("R03",)))
CAUSE = question(Kind.CAUSE, CauseAnswer(cause=Cause.UNIT, row="R02"))
CLEAN = question(Kind.CAUSE, CauseAnswer(cause=Cause.NONE, row=None))
VERDICT = question(Kind.VERDICT, VerdictAnswer(verdict="일치"))


@pytest.mark.parametrize(
    ("content", "correct"),
    [
        ('{"rows": ["R02", "R01"]}', True),
        ('{"rows": ["R03"]}', True),
        ('```json\n{"rows": ["R03"]}\n```', True),
        ('{"rows": ["R01"]}', False),
        ('{"rows": ["R01", "R02", "R02"]}', False),
        ('{"rows": []}', False),
    ],
)
def test_rows(content: str, correct: bool) -> None:
    result = grade(ROWS, content)
    assert result.well_formed
    assert result.correct is correct


@pytest.mark.parametrize(
    "content",
    [
        "",
        "R03",
        '정답: {"rows": ["R03"]}',
        '{"rows": "R03"}',
        '["R03"]',
        "null",
        '{"answer": ["R03"]}',
    ],
)
def test_malformed(content: str) -> None:
    assert not grade(ROWS, content).well_formed


def test_invented_row() -> None:
    assert grade(ROWS, '{"rows": ["R09"]}').invented_row


def test_cause_needs_both_parts() -> None:
    right = grade(CAUSE, '{"cause": "단위 착오", "row": "R02", "explanation": "천 배 차이"}')
    assert right.correct
    half = grade(CAUSE, '{"cause": "단위 착오", "row": "R01"}')
    assert (half.correct, half.cause_correct, half.row_correct) == (False, True, False)
    assert not grade(CAUSE, '{"cause": "모름", "row": "R02"}').well_formed


def test_false_alarm() -> None:
    assert grade(CLEAN, '{"cause": "부호 오류", "row": "R01"}').false_alarm
    assert not grade(CLEAN, '{"cause": "오류 없음", "row": null}').false_alarm
    assert grade(VERDICT, '{"verdict": "오류"}').false_alarm
    assert not grade(VERDICT, '{"verdict": "검증 불가"}').false_alarm
    assert not grade(VERDICT, '{"verdict": "정상"}').well_formed


def test_repeats_are_averaged_per_question() -> None:
    rows = [{"id": "Q", "content": c} for c in ('{"rows": ["R03"]}', '{"rows": []}')]
    assert question_scores({"Q": ROWS}, rows) == {"Q": 0.5}


def test_difference_interval() -> None:
    same = {str(n): 1.0 for n in range(50)}
    assert difference_interval(same, same) == (0, 0, 0)
    gap, low, high = difference_interval(same, same | {str(n): 0.0 for n in range(10)})
    assert gap == pytest.approx(0.2)
    assert 0 < low < gap < high
    with pytest.raises(ValueError, match="문항이 다르다"):
        difference_interval(same, {"0": 1.0})


def _save(path: Path, *, perfect: bool) -> None:
    lines = []
    for q in load_questions():
        answer = q.accept[0].model_dump(mode="json", exclude={"kind"}) if perfect else {}
        lines.append(json.dumps({"id": q.id, "repeat": 1, "content": json.dumps(answer)}))
    path.write_text("\n".join(lines), encoding="utf-8")


def test_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _save(tmp_path / "a.jsonl", perfect=True)
    _save(tmp_path / "b.jsonl", perfect=False)
    assert main([str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "| 전체 정답률 | 100.0% | 0.0% |" in output
    assert "정답률 차이(a - b): +100.0%" in output


def test_report_refuses_partial_results(tmp_path: Path) -> None:
    _save(tmp_path / "a.jsonl", perfect=True)
    lines = (tmp_path / "a.jsonl").read_text(encoding="utf-8").splitlines()
    (tmp_path / "a.jsonl").write_text("\n".join(lines[:-1]), encoding="utf-8")
    assert main([str(tmp_path)]) == 2
