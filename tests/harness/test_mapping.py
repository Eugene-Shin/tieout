import json

import pytest

from worker.harness.mapping import Place, Question, messages, parse, places
from worker.parsing.model import Scope


def question(**changes: object) -> Question:
    candidates = places(["투자활동으로 인한 현금흐름", "1. 토지의 취득", "2. 기계|장치의 취득"])
    base = Question(
        scope=Scope.SEPARATE,
        source="보고서 본문의 현금흐름표",
        target="감사보고서의 현금흐름표",
        item=Place(name="유형자산의 취득", section="투자", above="투자활동현금흐름"),
        candidates=candidates,
    )
    return base.model_copy(update=changes)


def test_a_place_knows_its_section_and_the_row_above() -> None:
    first, second, _ = question().candidates
    assert (first.section, first.above) == ("투자", "")
    assert (second.name, second.section, second.above) == (
        "1. 토지의 취득",
        "투자",
        "투자활동으로 인한 현금흐름",
    )


def test_the_question_numbers_the_candidates() -> None:
    system, user = messages(question())
    assert system["role"] == "system"
    text = user["content"]
    assert "별도" in text
    assert "- 이름: 유형자산의 취득" in text
    assert "| C02 | 투자 | 투자활동으로 인한 현금흐름 | 1. 토지의 취득 |" in text
    # 이름에 든 세로줄이 표의 칸을 나누지 않는다.
    assert "2. 기계/장치의 취득 |" in text
    assert "설명" not in text.split("후보")[0]


def test_a_note_question_shows_what_the_table_is_about() -> None:
    text = messages(question(context="재고자산의 내역은 다음과 같습니다."))[1]["content"]
    assert "- 표의 설명: 재고자산의 내역은 다음과 같습니다." in text


@pytest.mark.parametrize(("given", "match"), [("C02", "C02"), (None, None)])
def test_an_answer_is_a_candidate_or_none(given: str | None, match: str | None) -> None:
    content = json.dumps({"match": given, "explanation": "이름이 같은 뜻이다."})
    for text in (content, f"```json\n{content}\n```"):
        answer = parse(question(), text)
        assert answer is not None
        assert answer.match == match


@pytest.mark.parametrize(
    "content",
    [
        '{"match": "C04"}',
        '{"match": 2}',
        '{"explanation": "없음"}',
        '답은 {"match": "C02"}',
        '["C02"]',
        "",
    ],
)
def test_other_answers_are_rejected(content: str) -> None:
    assert parse(question(), content) is None
