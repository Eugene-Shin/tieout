import json
import re
from pathlib import Path
from typing import Any

import pytest

from tests.harness.test_explain import (
    CASH,
    RIGHT,
    STOCK,
    TOTAL,
    WEIGHTS,
    Script,
    text,
)
from tests.xbrl_builder import FactSpec, RelationSpec, ReportSpec, build, load_case, write_zip
from worker.harness.explain import State
from worker.harness.model import Endpoint
from worker.harness.pipeline import verify_filing
from worker.harness.trace import Trace
from worker.verifier.finding import Hold, Verdict

ENDPOINT = Endpoint(name="시험", url="http://model.test", model="base", max_tokens=1)


class Named(Script):
    endpoint = ENDPOINT


class External(Script):
    endpoint = ENDPOINT.model_copy(update={"external": True})


def filing(tmp_path: Path, document_period: str = "2025-01-01~2025-12-31") -> Path:
    """재고에 전기 값을 적은 공시."""
    years = {"2024-12-31": (1101, 791, 377, 67), "2025-12-31": (1204, 862, 377, 73)}
    facts = [
        FactSpec(concept, f"{value}000000", period=period)
        for period, values in years.items()
        for concept, value in zip((TOTAL, *WEIGHTS), values, strict=True)
    ]
    labels = {TOTAL: "자산합계", CASH: "현금", STOCK: "재고"}
    relations = [RelationSpec(TOTAL, WEIGHTS)]
    spec = ReportSpec(facts, relations, labels=labels, document_period=document_period)
    return build(tmp_path / "비공개회사.zip", spec)


def recorded(trace: Trace) -> str:
    """기록에 남은 글. 돌릴 때마다 바뀌어 우연히 겹칠 수 있는 번호와 시각, 걸린 시간은 뺀다."""
    return re.sub(r'"(id|started_at|seconds)": [^,\n]+', "", trace.dumps())


def steps(trace: Trace, name: str) -> list[dict[str, Any]]:
    return [step for step in json.loads(trace.dumps())["steps"] if step["name"] == name]


def test_errors_of_a_new_fiscal_year_are_held(tmp_path: Path) -> None:
    path = filing(tmp_path, "2026-01-01~2026-12-31")
    found = verify_filing(path, None, Trace()).findings
    assert Verdict.ERROR not in {finding.verdict for finding in found}
    assert [f.verdict for f in found if f.hold is Hold.NEW_YEAR] == [Verdict.POSSIBLE]


def test_a_filing_is_checked_by_the_rules_of_its_own_standard(tmp_path: Path) -> None:
    def used(document_period: str) -> set[str]:
        model = Named(text())
        found = verify_filing(filing(tmp_path, document_period), None, Trace(), model).findings
        return {finding.rule_id for finding in found}

    old, new = used("2026-01-01~2026-12-31"), used("2027-01-01~2027-12-31")
    assert "note-amount" in old
    assert "note-amount-1118" in new
    assert not {rule for rule in old if rule.endswith("-1118")}
    reconciled = {
        "operating-profit-reconciliation",
        "operating-profit-statement",
        "line-item-reconciliation",
    }
    assert (reconciled & old, reconciled & new) == (set(), reconciled)
    assert not new & {"note-amount", "equity-component-balance", "statement-scope"}
    # 기준서와 관계없는 규칙은 그대로 쓴다.
    assert {"closing-cash-balance", "statement-unit", "xbrl-calculation-linkbase"} <= old & new


def test_the_explanation_is_attached_without_changing_the_verdict(tmp_path: Path) -> None:
    path = filing(tmp_path)
    plain = verify_filing(path, None, Trace())
    asked = verify_filing(path, None, Trace(), Named(text()))
    assert plain.findings == asked.findings
    assert plain.explanations == {}
    ((finding, explanation),) = asked.explanations.items()
    assert finding.verdict is Verdict.ERROR
    assert (explanation.state, explanation.label) == (State.POSSIBLE, "재고")


def test_a_failed_explanation_leaves_the_error_in_place(tmp_path: Path) -> None:
    result = verify_filing(filing(tmp_path), None, Trace(), Named(*[text(row="R02")] * 3))
    ((finding, explanation),) = result.explanations.items()
    assert explanation.state is State.UNCONFIRMED
    assert finding.verdict is Verdict.ERROR
    assert finding in result.findings


def test_the_trace_records_every_step(tmp_path: Path) -> None:
    trace = Trace()
    result = verify_filing(filing(tmp_path), None, trace, Named(text(row="R02"), text()))
    (read,) = steps(trace, "조회")
    assert read["facts"]["body"] == "없음"
    assert read["content"]["file"] == "비공개회사.zip"
    assert len(read["content"]["sha256"]) == 64

    rules = steps(trace, "검증")
    (calculation,) = [s for s in rules if s["facts"]["rule"] == "xbrl-calculation-linkbase"]
    assert calculation["facts"]["version"] == 4
    assert calculation["facts"]["verdicts"] == {"일치": 1, "오류": 1}
    assert calculation["content"]["findings"][1]["recalculation"]["difference"] == "38000000"
    recorded = sum(len(step["content"]["findings"]) for step in rules)
    assert recorded == len(result.findings)

    (explained,) = steps(trace, "설명")
    assert explained["facts"]["model"] == "시험"
    assert explained["facts"]["state"] == "가능한 원인"
    assert [a["model"] for a in explained["facts"]["attempts"]] == ["base-v1", "base-v1"]
    assert [a["problems"] for a in explained["facts"]["attempts"]] == [1, 0]
    first, second = explained["content"]["attempts"]
    assert first["asked"][0]["role"] == "system"
    assert json.loads(second["answer"]) == RIGHT
    assert explained["content"]["total"] == "자산합계"


def test_a_private_trace_keeps_nothing_from_the_file(tmp_path: Path) -> None:
    """제출 전 파일의 내용은 기록에 남기지 않는다. 무엇을 했는지만 남긴다."""
    trace = Trace(private=True)
    result = verify_filing(filing(tmp_path), None, trace, Named(text(row="R02"), text()))
    assert result.explanations
    written = recorded(trace)
    for secret in ("비공개회사", "자산합계", "재고", "ifrs", "1204", "377", "1,1", "R0", "2025-12"):
        assert secret not in written
    assert "00000001" not in written
    (explained,) = steps(trace, "설명")
    assert explained["facts"]["state"] == "가능한 원인"
    assert steps(trace, "검증")


def test_a_private_filing_is_not_sent_to_an_outside_model(tmp_path: Path) -> None:
    model = External()
    result = verify_filing(filing(tmp_path), None, Trace(private=True), model)
    ((_, explanation),) = result.explanations.items()
    assert explanation.state is State.FAILED
    assert "외부 모델" in explanation.reason
    assert model.asked == []


def test_an_unreadable_body_is_recorded(tmp_path: Path) -> None:
    trace = Trace()
    body = write_zip(tmp_path / "b.zip", {"readme.txt": ""})
    result = verify_filing(filing(tmp_path), body, trace)
    assert result.body_problem
    (read,) = steps(trace, "조회")
    assert read["facts"]["body"] == "읽지 못함"
    assert read["content"]["body_problem"] == result.body_problem


def test_the_trace_is_saved_under_its_id(tmp_path: Path) -> None:
    trace = Trace()
    spec, _ = load_case("tests/fixtures/calculation/valid.json")
    verify_filing(build(tmp_path / "r.zip", spec), None, trace)
    path = trace.save(tmp_path / "traces")
    assert path.name == f"{trace.id}.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["id"] == trace.id
    assert saved["private"] is False
    assert Trace().id != trace.id


@pytest.mark.parametrize("private", [True, False])
def test_content_is_dropped_as_soon_as_it_is_added(private: bool) -> None:
    trace = Trace(private=private)
    trace.add("조회", {"body": "없음"}, {"file": "이름"})
    (step,) = steps(trace, "조회")
    assert ("content" in step) is not private
