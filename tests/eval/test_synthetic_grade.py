import json
from pathlib import Path
from typing import Any

from eval.synthetic.grade import main, table
from tests.eval.test_synthetic_tables import _ambiguous, _unlisted
from tests.training.samples import broken, clean
from training.problem import save_problems


def _answer(row: str | None, cause: str, computed: int = 1204_000_000) -> str:
    body: dict[str, object] = {
        "has_error": row is not None,
        "row": row,
        "cause": cause,
        "recalculated": str(computed),
        "evidence": [],
    }
    return json.dumps(body, ensure_ascii=False)


RIGHT = _answer("R03", "전기 수치 복사", 1166_000_000)
WRONG_CAUSE = _answer("R03", "단위 착오", 1166_000_000)


def _row(problem_id: str, content: str, **other: Any) -> dict[str, Any]:  # noqa: ANN401
    return {"id": problem_id, "content": content, **other}


def test_a_wrong_cause_is_not_a_right_answer() -> None:
    rows = [_row("P1", _answer(None, "오류 없음")), _row("P2", WRONG_CAUSE)]
    text = table([clean(), broken()], {"모델": rows})
    assert "| 오류 없음 | 1 | 100% | 1 (100%, 21~100%) |" in text
    assert "| 전기 수치 복사 | 1 | 100% | 0 (0%, 0~79%) |" in text
    assert "| 모두 | 2 | 100% | 1 (50%, 9~91%) |" in text
    # 행은 맞고 원인만 틀렸다.
    assert "| 행만 맞음 | 100% |" in text
    assert "| 원인만 맞음 | 0% |" in text


def test_repeated_answers_are_averaged_per_problem() -> None:
    rows = [_row("P2", RIGHT), _row("P2", WRONG_CAUSE), _row("P2", "형식 아님")]
    text = table([broken()], {"모델": rows})
    assert "| 전기 수치 복사 | 1 | 100% | 33% |" in text
    assert "| 형식 틀림 | 33% |" in text


def test_gap_to_the_code_baseline_is_paired() -> None:
    text = table([_ambiguous()], {"모델": [_row("P2", RIGHT)]})
    assert "| 전기 수치 복사 | 1 | 50% | 1 (100%, 21~100%) |" in text
    assert "모델 - 코드만: +50%p" in text


def test_an_unlisted_cause_has_no_row_to_find() -> None:
    body = json.loads(_answer(None, "목록에 없음", 1166_000_000)) | {"has_error": True}
    text = table([_unlisted()], {"모델": [_row("P2", json.dumps(body, ensure_ascii=False))]})
    assert "| 목록에 없음 | 1 | 0% | 1 (100%, 21~100%) |" in text


def test_time_tokens_and_cost_are_shown_when_recorded() -> None:
    usage = {"completion_tokens": 900, "cost": 0.002}
    rows = [_row("P1", _answer(None, "오류 없음"), seconds=3.5, usage=usage)]
    text = table([clean()], {"모델": rows})
    assert "| 답 토큰 중앙값 | 900 |" in text
    assert "| 답 시간 중앙값(초) | 3.5 |" in text
    assert "| 답 1개 비용(달러) | 0.0020 |" in text


def test_only_problems_every_model_answered_are_compared() -> None:
    text = table([clean(), broken()], {"모델": [_row("P1", _answer(None, "오류 없음"))]})
    assert "| 모두 | 1 |" in text
    assert "2개 중 1개" in text


def test_command_reads_answers_and_works_without_models(tmp_path: Path) -> None:
    save_problems(tmp_path / "p.jsonl", [clean(), broken()])
    out = tmp_path / "report.md"
    assert main([str(tmp_path / "p.jsonl"), "--out", str(out)]) == 0
    assert "| 모두 | 2 | 100% |" in out.read_text(encoding="utf-8")
    answers = tmp_path / "a.jsonl"
    answers.write_text(json.dumps(_row("P2", RIGHT), ensure_ascii=False) + "\n", encoding="utf-8")
    main([str(tmp_path / "p.jsonl"), "--answers", f"학습 전={answers}", "--out", str(out)])
    assert "학습 전" in out.read_text(encoding="utf-8")
