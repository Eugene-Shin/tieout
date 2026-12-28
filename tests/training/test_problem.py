from pathlib import Path

from tests.training.samples import MILLION, broken, clean
from training.problem import load_problems, save_problems
from worker.verifier.finding import Verdict


def test_the_rule_engine_judges_the_shown_values() -> None:
    assert clean().finding().verdict is Verdict.CONSISTENT
    assert broken().finding().verdict is not Verdict.CONSISTENT


def test_the_prompt_shows_the_table_and_the_engine_numbers() -> None:
    system, user = broken().messages()
    assert system["role"] == "system"
    text = user["content"]
    assert "| R03 | 더하는 항목 | 재고 | 377,000,000 | 377,000,000 | 318,000,000 |" in text
    assert "| R04 | 빼는 항목 | 충당금 |" in text
    assert "다시 계산한 합계: 1,166,000,000" in text
    assert "차이(보고 - 재계산): 38,000,000" in text


def test_the_prompt_does_not_reveal_the_answer_or_the_company() -> None:
    problem = broken()
    text = "".join(message["content"] for message in problem.messages())
    assert problem.corp_code not in text
    assert problem.rcept_no not in text
    assert f"{415 * MILLION:,}" not in text


def test_problems_survive_a_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "problems" / "train.jsonl"
    save_problems(path, [clean(), broken()])
    assert load_problems(path) == (clean(), broken())


def test_the_prompt_shows_whether_the_prior_year_adds_up() -> None:
    assert (
        "전기 합계도 같은 방식으로 다시 계산하면 1,101,000,000" in clean().messages()[1]["content"]
    )
    lines = tuple(item.model_copy(update={"prior": None}) for item in clean().lines)
    hidden = clean().model_copy(update={"lines": lines})
    assert hidden.previous() is None
    assert "전기 값이 빠진 행이 있어" in hidden.messages()[1]["content"]
