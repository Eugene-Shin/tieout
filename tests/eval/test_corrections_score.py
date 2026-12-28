import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from eval.corrections.market import size_band
from eval.corrections.score import report, score_pair
from eval.intervals import wilson
from tests.statements_builder import Tagged, build_filing, tagged
from tests.xbrl_builder import CONSOLIDATED, NAMESPACES, FactSpec, RelationSpec, ReportSpec, build
from worker.verifier.finding import Verdict

BEFORE, AFTER = "20250310000001", "20250320000001"
NAMES = ("ifrs-full_Assets", "ifrs-full_CurrentAssets", "ifrs-full_NoncurrentAssets")
CLEAN, PRIOR = (1204, 862, 342), (1101, 791, 310)
CONTEXT = {"period": "2025-12-31", "dimensions": ["ifrs-full_ConsolidatedMember"]}


def _spec(now: tuple[int, ...], prior: tuple[int, ...] = PRIOR) -> ReportSpec:
    return ReportSpec(
        facts=[
            FactSpec(name, str(value * 1_000_000), period=period, member=CONSOLIDATED)
            for values, period in ((now, "2025-12-31"), (prior, "2024-12-31"))
            for name, value in zip(NAMES, values, strict=True)
        ],
        relations=[RelationSpec(NAMES[0], dict.fromkeys(NAMES[1:], "1"))],
    )


def _renamed(spec: ReportSpec) -> ReportSpec:
    def old(name: str) -> str:
        return name.replace("ifrs-full_", "ifrs_")

    return replace(
        spec,
        facts=[replace(fact, concept=old(fact.concept)) for fact in spec.facts],
        relations=[
            replace(r, total=old(r.total), items={old(k): v for k, v in r.items.items()})
            for r in spec.relations
        ],
        namespaces={**NAMESPACES, "ifrs": "http://xbrl.ifrs.org/taxonomy/2018-03-16/ifrs"},
    )


def _raw(folder: Path, before: ReportSpec, after: ReportSpec) -> Path:
    (folder / "xbrl").mkdir()
    build(folder / "xbrl" / f"{BEFORE}_11011.zip", before)
    build(folder / "xbrl" / f"{AFTER}_11011.zip", after)
    return folder


def _change(concept: str = NAMES[2], **other: object) -> dict[str, Any]:
    return {"concept": concept, "pattern": "그 밖의 금액", **CONTEXT, **other}


def _pair(*changes: dict[str, Any], **other: object) -> dict[str, Any]:
    return {
        "corp": "00000001",
        "report": "[기재정정]사업보고서 (2025.12)",
        "before": BEFORE,
        "after": AFTER,
        "kind": "잘못 적은 금액을 고침",
        "pattern": "그 밖의 금액",
        "assets": "120000000000",
        "changes": list(changes),
        **other,
    }


def test_a_finding_that_holds_the_corrected_amount_finds_it(tmp_path: Path) -> None:
    raw = _raw(tmp_path, _spec((1204, 862, 432)), _spec(CLEAN))
    row = score_pair(_pair(_change()), raw)
    assert row["found"] == [Verdict.ERROR]
    assert row["flagged"][Verdict.ERROR] == {"all": 1, "on_target": 1}
    assert row["seconds"] >= 0


@pytest.mark.parametrize(
    "change",
    [
        _change(NAMES[2], period="2024-12-31"),
        _change(NAMES[2], dimensions=["ifrs-full_SeparateMember"]),
        _change("ifrs-full_Equity"),
    ],
)
def test_item_period_and_scope_must_all_match(tmp_path: Path, change: dict[str, Any]) -> None:
    raw = _raw(tmp_path, _spec((1204, 862, 432)), _spec(CLEAN))
    row = score_pair(_pair(change), raw)
    assert row["found"] == [None]
    assert row["flagged"][Verdict.ERROR] == {"all": 1, "on_target": 0}


def test_a_finding_that_remains_after_the_correction_does_not_count(tmp_path: Path) -> None:
    # 회사가 고친 것은 다른 문제이고, 이 합계는 고친 뒤에도 맞지 않는다.
    raw = _raw(tmp_path, _spec((1204, 862, 432)), _spec((1204, 862, 433)))
    row = score_pair(_pair(_change()), raw)
    assert row["found"] == [None]
    assert row["flagged"][Verdict.ERROR] == {"all": 1, "on_target": 0}


def test_old_prefix_is_the_same_item(tmp_path: Path) -> None:
    # 2018 사업연도까지의 공시는 접두어가 ifrs다. 바뀐 금액의 목록에는 ifrs-full로 적혀 있다.
    old = [_renamed(_spec(now)) for now in ((1204, 862, 432), CLEAN)]
    row = score_pair(_pair(_change()), _raw(tmp_path, *old))
    assert row["found"] == [Verdict.ERROR]


def test_a_difference_from_the_printed_statement_finds_it(tmp_path: Path) -> None:
    """합계 규칙으로 드러나지 않는 금액도 본문과 비교해 찾는다."""
    lone = ReportSpec([FactSpec(NAMES[0], "900", "0")], [])
    raw = _raw(tmp_path, lone, ReportSpec([FactSpec(NAMES[0], "1000", "0")], []))
    (raw / "document").mkdir()
    row = Tagged("자산총계", NAMES[0], ("1,000", ""), ("c0",))
    build_filing(raw / "document" / f"{BEFORE}.zip", tagged("BS_C", row))
    result = score_pair(_pair(_change(NAMES[0])), raw)
    assert result["found"] == [Verdict.POSSIBLE]
    assert result["body"]


def test_coverage_is_the_share_of_rules_that_compared_something(tmp_path: Path) -> None:
    row = score_pair(_pair(_change()), _raw(tmp_path, _spec(CLEAN), _spec(CLEAN)))
    # 본문이 없어 합계 규칙만 비교한다.
    assert row["rules_run"] == ["xbrl-calculation-linkbase"]
    assert row["rules"] > 1


def test_an_unreadable_filing_is_kept_as_missed(tmp_path: Path) -> None:
    raw = _raw(tmp_path, _spec(CLEAN), _spec(CLEAN))
    (raw / "xbrl" / f"{BEFORE}_11011.zip").write_bytes(b"")
    row = score_pair(_pair(_change()), raw)
    assert row["problem"]
    assert row["found"] == [None]
    assert "읽지 못한 공시 1건" in report([row])


@pytest.mark.parametrize(
    ("assets", "expected"),
    [
        (None, "알 수 없음"),
        ("99999999999", "1천억 원 미만"),
        ("100000000000", "1천억~5천억 원"),
        ("2000000000000", "2조 원 이상"),
    ],
)
def test_size_band(assets: str | None, expected: str) -> None:
    assert size_band(assets) == expected


def _row(found: list[Verdict | None], **other: object) -> dict[str, Any]:
    flagged = {v: {"all": 0, "on_target": 0} for v in ("오류", "불일치 가능성", "검토 필요")}
    row = {
        "found": found,
        "patterns": ["부호 반대"] * len(found),
        "flagged": flagged,
        "taxonomy": "2024-06-30",
        "note_tagging": "상세",
        "rules": 8,
        "rules_run": ["a"] * 4,
        "seconds": 1.0,
        "problem": "",
        "sums": [],
        "outcome": "찾음" if any(found) else "비교한 규칙이 없음",
    }
    return {**_pair(), "pattern": "부호 반대", **row, **other}


def test_report_separates_kinds_verdicts_and_sizes() -> None:
    text = report(
        [
            _row([Verdict.ERROR, None]),
            _row([Verdict.POSSIBLE], assets="1000"),
            _row([None], kind="회계처리 오류를 고쳐 다시 작성"),
        ]
    )
    clerical, restated = text.split("## 회계처리 오류를 고쳐 다시 작성")
    assert "| 부호 반대 | 2 | 1 (50%, 9~91%) | 2 (100%, 34~100%) | 2 (100%, 34~100%) |" in clerical
    assert "| 1천억 원 미만 | 1 | 0 (0%, 0~79%) | 1 (100%, 21~100%) |" in clerical
    assert "| 부호 반대 | 1 | 0 (0%, 0~79%) |" in restated
    # 금액 단위로는 3개 중 2개.
    assert "| 부호 반대 | 3 | 1 (33%, 6~79%) | 2 (67%, 21~94%) |" in clerical


def test_report_counts_findings_that_hit_the_corrected_amounts() -> None:
    row = _row([Verdict.ERROR])
    row["flagged"]["오류"] = {"all": 4, "on_target": 1}
    assert "| 오류 | 4 | 1 (25%, 5~70%) |" in report([row])


def test_rows_survive_being_saved(tmp_path: Path) -> None:
    raw = _raw(tmp_path, _spec((1204, 862, 432)), _spec(CLEAN))
    row = score_pair(_pair(_change()), raw)
    assert report([json.loads(json.dumps(row, ensure_ascii=False))]) == report([row])


@pytest.mark.parametrize(
    ("before", "after", "change", "expected"),
    [
        ((1204, 862, 432), CLEAN, _change(), "찾음"),
        ((1204, 862, 432), (1204, 862, 433), _change(), "고친 뒤에도 같은 지적이 남음"),
        # 합계와 세부 금액을 함께 잘못 적으면 서로 맞는다.
        ((1294, 862, 432), CLEAN, _change(), "비교했지만 서로 맞음"),
        (CLEAN, CLEAN, _change("ifrs-full_Equity"), "비교한 규칙이 없음"),
    ],
)
def test_why_a_correction_was_missed(
    tmp_path: Path,
    before: tuple[int, ...],
    after: tuple[int, ...],
    change: dict[str, Any],
    expected: str,
) -> None:
    row = score_pair(_pair(change), _raw(tmp_path, _spec(before), _spec(after)))
    assert row["outcome"] == expected
    assert f"| {expected} | 1 (100%, 21~100%) |" in report([row])


@pytest.mark.parametrize(
    ("before", "handled", "choices"),
    [
        ((1204, 862, 432), "하나가 남았지만 합계를 그대로 뒀을 수도 있음", ["자릿수 전치"]),
        # 두 항목이 모두 전기와 같아 어느 쪽이 틀렸는지 코드가 고르지 못한다.
        ((1204, 791, 310), "설명이 여럿이라 모델에 물음", ["전기 수치 복사", "전기 수치 복사"]),
        ((1204, 862, -342), "규칙 엔진이 이유를 적음", []),
        ((1204, 862, 999), "표의 값으로 설명되는 원인이 없음", []),
    ],
)
def test_who_settles_the_cause_of_a_broken_sum(
    tmp_path: Path, before: tuple[int, ...], handled: str, choices: list[str]
) -> None:
    row = score_pair(_pair(_change()), _raw(tmp_path, _spec(before), _spec(CLEAN)))
    (found,) = row["sums"]
    assert (found["handled"], found["choices"]) == (handled, choices)
    assert found["corrected"] == ["그 밖의 금액"]
    assert f"| {handled} | 1 | 1 | 1 |" in report([row])


def test_wilson_interval() -> None:
    low, high = wilson(0, 10)
    assert (round(low, 3), round(high, 3)) == (0.0, 0.278)
    low, high = wilson(50, 100)
    assert (round(low, 3), round(high, 3)) == (0.404, 0.596)


def test_report_adds_the_market_when_given() -> None:
    row = _row([None], report="[기재정정]사업보고서 (2023.12)")
    assert "### 회사 크기별 정정" in report([row], {"2023": {"1천억~5천억 원": 1}})
    assert "### 회사 크기별 정정" not in report([row])
