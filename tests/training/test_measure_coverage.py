from pathlib import Path

import pytest

from tests.harness.test_coverage import ALL, answer, filing, table
from tests.harness.test_explain import Script
from training.measure_coverage import Question, main, measure, summary
from worker.harness.model import ModelError, Reply


def _priced(content: str, cost: float) -> Reply:
    return Reply(content, True, "base", {"completion_tokens": 5, "cost": cost}, 0.1)


def _questions(count: int) -> list[Question]:
    return [Question(id=str(number), table=table()) for number in range(count)]


def test_questions_are_built_from_the_filings(tmp_path: Path) -> None:
    _, body = filing(tmp_path)
    folder, out = tmp_path / "documents", tmp_path / "q" / "coverage.jsonl"
    folder.mkdir()
    body.rename(folder / "20260318000001.zip")
    assert main(["build", str(folder), str(out)]) == 0
    # 당기와 전기 지적은 같은 줄이라 질문 하나다.
    (line,) = out.read_text(encoding="utf-8").splitlines()
    question = Question.model_validate_json(line)
    assert question.id.startswith("20260318000001-별도-")
    assert question.table.printed[question.table.target].label == "기타부채"


def test_the_summary_counts_answers_and_chance(tmp_path: Path) -> None:
    questions, out = _questions(3), tmp_path / "r.jsonl"
    answers = [answer(["P01"], ALL), answer(["P01"], ["A01"]), answer(["P01"], ALL), answer([], [])]
    measure(questions, out, Script(*answers))
    text = summary(questions, out)
    assert "답함 3/3, 묶음을 찾음 2 (첫 답 1)" in text
    assert "금액을 무작위로 바꿔도 맞은 것 0/2000" in text


def test_only_failed_questions_are_asked_again(tmp_path: Path) -> None:
    questions, out = _questions(2), tmp_path / "r.jsonl"
    measure(questions, out, Script(ModelError("HTTP 500"), answer([], [])))
    model = Script(answer(["P01"], ALL))
    measure(questions, out, model)
    assert len(model.asked) == 1
    assert "답함 2/2, 묶음을 찾음 1" in summary(questions, out)


@pytest.mark.parametrize(("budget", "asked"), [(0.25, 3), (None, 4)])
def test_asking_stops_at_the_budget(tmp_path: Path, budget: float | None, asked: int) -> None:
    model = Script(*[_priced(answer([], []), 0.1)] * 4)
    out = tmp_path / "r.jsonl"
    measure(_questions(4), out, model, budget=budget)
    assert len(model.asked) == asked
    assert f"비용 {asked / 10:.4f}달러" in summary(_questions(4), out)
