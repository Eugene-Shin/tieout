import json
from decimal import Decimal
from pathlib import Path

import pytest

from tests.harness.test_explain import Script
from tests.statements_builder import Tagged, audited, build_filing, tagged
from tests.xbrl_builder import SEPARATE, FactSpec, ReportSpec, build
from worker.harness.coverage import choose, messages
from worker.harness.explain import State
from worker.harness.model import Endpoint, ModelError
from worker.harness.pipeline import verify_filing
from worker.harness.trace import Trace
from worker.parsing.body import Statement
from worker.parsing.model import Scope
from worker.verifier.coverage import CoverageLine, CoverageTable
from worker.verifier.finding import Verdict
from worker.verifier.grouping import Group

ALL = ["A01", "A02", "A03", "A04"]


def answer(printed: list[str], chosen: list[str]) -> str:
    return json.dumps({"printed": printed, "audited": chosen, "explanation": "이름이 맞는다."})


def lines(*rows: tuple[str, int, int]) -> tuple[CoverageLine, ...]:
    return tuple(
        CoverageLine(
            label=label,
            section="유동부채",
            values=(Decimal(current * 10_007), Decimal(prior * 10_007)),
            tolerance=Decimal("0.5"),
        )
        for label, current, prior in rows
    )


def table(*others: tuple[str, int, int]) -> CoverageTable:
    parts = [("기타부채", 11, 22), ("선수금", 23, 31), ("예수금", 37, 13), ("미지급금", 43, 29)]
    return CoverageTable(
        statement=Statement.FINANCIAL_POSITION,
        scope=Scope.SEPARATE,
        printed=lines(("기타부채", 114, 95), ("리스부채", 777, 888)),
        audited=lines(*parts, *others),
        target=0,
    )


def test_the_question_does_not_show_any_amount() -> None:
    text = messages(table())[1]["content"]
    assert "- P01 [유동부채] 기타부채\n- P02" in text
    assert "- A04 [유동부채] 미지급금" in text
    assert "합쳐 5줄 이상 12줄 이하" in text
    assert not any(str(n * 10_007) in text for n in (114, 95, 777, 37, 43))


def test_a_group_whose_sums_match() -> None:
    model = Script(answer(["P01"], ALL))
    group, result = choose(table(), model)
    assert group == Group((0,), (0, 1, 2, 3))
    assert (result.state, result.text) == (State.POSSIBLE, "이름이 맞는다.")
    assert len(model.asked) == 1


@pytest.mark.parametrize(
    ("wrong", "problem"),
    [
        ("합치면 됩니다", "JSON 객체가 아니다"),
        (answer(["P01"], ["A09"]), "없는 줄을 적었다: A09"),
        (answer(["P02"], ALL), "printed에 P01이 없다"),
        (answer(["P01"], []), "audited가 비어 있다"),
        (answer(["P01"], ALL * 4), "줄이 12개를 넘거나"),
        (answer(["P01"], ["A01", "A02"]), "합이 다르거나"),
    ],
)
def test_a_wrong_answer_is_sent_back(wrong: str, problem: str) -> None:
    model = Script(wrong, answer(["P01"], ALL))
    group, result = choose(table(), model)
    assert group is not None
    assert problem in result.attempts[0].problems[0]
    assert problem in model.asked[1][-1]["content"]


def test_answers_that_never_match_leave_nothing() -> None:
    group, result = choose(table(), Script(*[answer(["P01"], ["A01"])] * 2))
    assert group is None
    assert (result.state, len(result.attempts)) == (State.UNCONFIRMED, 2)


def test_the_model_may_find_nothing() -> None:
    model = Script(answer([], []))
    group, result = choose(table(), model)
    assert group is None
    assert result.reason == "모델이 합칠 줄을 찾지 못함"
    assert len(model.asked) == 1


def test_nothing_is_asked_when_the_code_has_tried_every_group() -> None:
    small = table().model_copy(update={"audited": table().audited[:2]})
    model = Script()
    group, result = choose(small, model)
    assert group is None
    assert result.reason == "합칠 수 있는 다른 줄이 없음"
    assert model.asked == []


def test_a_model_without_an_answer() -> None:
    _, result = choose(table(), Script(ModelError("HTTP 500")))
    assert (result.state, result.reason) == (State.FAILED, "HTTP 500")


class Named(Script):
    endpoint = Endpoint(name="시험", url="http://model.test", model="base", max_tokens=1)


def filing(tmp_path: Path) -> tuple[Path, Path]:
    """본문의 기타부채 한 줄을 감사보고서가 네 줄로 나누어 적은 공시."""
    facts = [FactSpec("ifrs-full_Assets", "900000", "0", SEPARATE)]
    parts = [("기타부채", "1,000", "2,000"), ("선수금", "2,000", "3,000")]
    parts += [("예수금", "3,000", "1,500"), ("미지급비용", "4,000", "2,500")]
    body = build_filing(
        tmp_path / "b.zip",
        "<TITLE>재무제표</TITLE>",
        tagged("BS_S", Tagged("기타부채", "dart_Other", ("10,000", "9,000"))),
        separate=[audited("재무상태표", *((name, "", *pair) for name, *pair in parts))],
    )
    return build(tmp_path / "r.zip", ReportSpec(facts, [])), body


def test_a_line_is_asked_once_and_its_verdict_stays(tmp_path: Path) -> None:
    path, body = filing(tmp_path)
    trace = Trace()
    model = Named(answer(["P01"], ALL))
    result = verify_filing(path, body, trace, model)
    assert result.findings == verify_filing(path, body, Trace()).findings
    # 당기와 전기 지적이 따로 있지만 한 번만 묻는다.
    assert len(model.asked) == 1
    assert [f.verdict for f in result.explanations] == [Verdict.REVIEW] * 2
    first, second = result.explanations.values()
    assert first is second
    assert first.coverage is not None
    assert first.coverage.note.startswith("본문의 기타부채 = 감사보고서의 기타부채 + 선수금")
    (asked,) = [s for s in json.loads(trace.dumps())["steps"] if s["name"] == "설명"]
    assert "예수금" in json.dumps(asked, ensure_ascii=False)


def test_a_private_trace_keeps_no_names(tmp_path: Path) -> None:
    trace = Trace(private=True)
    verify_filing(*filing(tmp_path), trace, Named(answer(["P01"], ALL)))
    assert "예수금" not in trace.dumps()


def test_an_unanswered_line_has_no_coverage(tmp_path: Path) -> None:
    result = verify_filing(*filing(tmp_path), Trace(), Named(answer([], [])))
    assert {e.state for e in result.explanations.values()} == {State.UNCONFIRMED}
