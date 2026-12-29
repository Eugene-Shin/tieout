import json
from collections.abc import Sequence
from pathlib import Path

from tests.harness.test_explain import Script
from tests.harness.test_pipeline import Named, steps
from tests.notes_builder import paragraph, table, unit
from tests.statements_builder import Tagged, build_filing, tagged
from tests.xbrl_builder import ROOT, SEPARATE, FactSpec, RelationSpec, ReportSpec, build
from worker.harness.link import Link, LinkState
from worker.harness.model import ModelError
from worker.harness.note_link import link_notes
from worker.harness.pipeline import verify_filing
from worker.harness.trace import Trace
from worker.parsing.notes import load_notes
from worker.parsing.statements import load_statements
from worker.parsing.xbrl import load_report
from worker.verifier.finding import Verdict
from worker.verifier.rule import load_rules

type Row = tuple[str, str, str]
(RULE,) = [r for r in load_rules(ROOT) if r.id == "note-amount"]
ROLE = "http://example.com/role/D210005"
CASH: Row = ("현금및현금성자산", "5,000,001", "4,000,002")
STOCK: Row = ("상품", "3,000,003", "2,000,004")
OTHER: Row = ("기타자산", "700,005", "600,006")
HEADER = [("구분", "당기말", "전기말")]


def files(tmp_path: Path, printed: Sequence[Row], notes: str) -> tuple[Path, Path]:
    names = {f"ifrs-full_Item{i}": row for i, row in enumerate(printed)}
    facts = [
        FactSpec(name, amount.replace(",", ""), "0", SEPARATE, f"{year}-12-31")
        for name, (_, *amounts) in names.items()
        for year, amount in zip((2025, 2024), amounts, strict=True)
    ]
    spec = ReportSpec(
        facts,
        [RelationSpec("ifrs-full_Total", dict.fromkeys(names, "1"), ROLE)],
        roles={ROLE: "[D210005] 재무상태표 - 별도 | Statement"},
        labels={name: row[0] for name, row in names.items()},
    )
    body = build_filing(
        tmp_path / "body.zip",
        tagged("BS_S", *(Tagged(row[0], name, row[1:]) for name, row in names.items())),
        "<TITLE>5. 재무제표 주석</TITLE>",
        paragraph("9. 팔 물건"),
        paragraph("당기말과 전기말 현재 팔 물건의 내역은 다음과 같습니다."),
        unit(),
        notes,
        "<TITLE>6. 배당에 관한 사항</TITLE>",
    )
    return build(tmp_path / "r.zip", spec), body


def link(tmp_path: Path, printed: Sequence[Row], notes: str, model: Script) -> list[Link]:
    file, body = files(tmp_path, printed, notes)
    report = load_report(file)
    return list(link_notes(RULE, report, load_statements(body), load_notes(body), model))


def picks(match: str | None) -> str:
    return json.dumps({"match": match, "explanation": "팔 물건은 상품이다."}, ensure_ascii=False)


GOODS = table(HEADER, ("팔 물건", "3,000,003", "2,500,004"), ("보관료", "11,111", "22,222"))


def test_a_blind_choice_that_fits_one_period_is_compared(tmp_path: Path) -> None:
    model = Script(picks("C02"))
    (found,) = link(tmp_path, [CASH, STOCK, OTHER], GOODS, model)
    assert (found.state, found.target, found.candidates) == (LinkState.LINKED, "상품", 3)
    assert [f.verdict for f in found.findings] == [Verdict.CONSISTENT, Verdict.POSSIBLE]
    assert all(f.reason.startswith("모델이 이은 항목") for f in found.findings)
    asked = model.asked[0][1]["content"]
    assert "- 이름: 팔 물건" in asked
    # 금액이 맞는 줄이 있다는 것은 알려 주지 않는다.
    assert "3,000,003" not in asked


def test_a_choice_without_the_amount_is_not_linked(tmp_path: Path) -> None:
    (found,) = link(tmp_path, [CASH, STOCK, OTHER], GOODS, Script(picks("C03")))
    assert (found.state, found.findings) == (LinkState.UNCONFIRMED, ())
    assert "맞지 않아" in found.reason


def test_no_match_is_kept(tmp_path: Path) -> None:
    (found,) = link(tmp_path, [CASH, STOCK, OTHER], GOODS, Script(picks(None)))
    assert (found.state, found.findings) == (LinkState.NONE, ())


def test_places_without_an_equal_amount_are_not_asked(tmp_path: Path) -> None:
    model = Script()
    other = table(HEADER, ("팔 물건", "3,100,003", "2,500,004"))
    assert link(tmp_path, [CASH, STOCK], other, model) == []
    assert model.asked == []


def test_an_item_linked_by_code_is_not_asked(tmp_path: Path) -> None:
    named = table(HEADER, ("상품", "3,000,003", "2,000,004"), ("팔 물건", "3,000,003", "2,500,004"))
    assert link(tmp_path, [CASH, STOCK], named, Script()) == []


def test_both_periods_come_before_one(tmp_path: Path) -> None:
    rows = (("팔 물건", "3,000,003", "2,500,004"), ("남은 물건", "3,000,003", "2,000,004"))
    model = Script(picks("C02"))
    (found,) = link(tmp_path, [CASH, STOCK], table(HEADER, *rows), model)
    assert "- 이름: 남은 물건" in model.asked[0][1]["content"]
    assert [f.verdict for f in found.findings] == [Verdict.CONSISTENT] * 2


def test_a_place_that_may_reveal_a_difference_is_asked_first(tmp_path: Path) -> None:
    rows = (("돈", "5,000,001", "4,000,002"), ("팔 물건", "3,000,003", "2,500,004"))
    model = Script(ModelError("HTTP 500"))
    found = link(tmp_path, [CASH, STOCK], table(HEADER, *rows), model)
    assert "- 이름: 팔 물건" in model.asked[0][1]["content"]
    assert len(found) == 2


def test_a_silent_server_is_asked_once(tmp_path: Path) -> None:
    rows = (("팔 물건", "3,000,003", "2,500,004"), ("돈", "5,000,001", "4,100,002"))
    model = Script(ModelError("HTTP 500"))
    found = link(tmp_path, [CASH, STOCK], table(HEADER, *rows), model)
    assert [one.state for one in found] == [LinkState.FAILED] * 2
    assert len(model.asked) == 1


def test_items_in_columns_are_named_by_the_column(tmp_path: Path) -> None:
    model = Script(picks("C02"))
    columns = table([("구분", "팔 물건", "보관료")], ("당기말", "3,000,003", "11,111"),
                    ("전기말", "2,500,004", "22,222"))  # fmt: skip
    (found,) = link(tmp_path, [CASH, STOCK], columns, model)
    assert found.state is LinkState.LINKED
    assert "- 이름: 팔 물건" in model.asked[0][1]["content"]


def test_a_missing_document_has_nothing_to_ask(tmp_path: Path) -> None:
    spec = ReportSpec([FactSpec("ifrs-full_Assets", "1")], [])
    report = load_report(build(tmp_path / "r.zip", spec))
    assert list(link_notes(RULE, report, None, None, Script())) == []


def test_a_row_in_a_note_about_something_else_needs_a_review(tmp_path: Path) -> None:
    rows = table(HEADER, ("진열된 물건", "3,000,003", "2,500,004"), ("보관료", "11,111", "22,222"))
    (found,) = link(tmp_path, [CASH, STOCK], rows, Script(picks("C02")))
    assert [f.verdict for f in found.findings] == [Verdict.CONSISTENT, Verdict.REVIEW]


def test_a_difference_shown_in_the_same_table_needs_a_review(tmp_path: Path) -> None:
    rows = table(HEADER, ("팔 물건", "3,000,003", "2,500,004"), ("맡긴 물건", "-", "500,000"))
    (found,) = link(tmp_path, [CASH, STOCK], rows, Script(picks("C02")))
    assert [f.verdict for f in found.findings] == [Verdict.CONSISTENT, Verdict.REVIEW]


def test_the_findings_stay_the_same_with_a_model(tmp_path: Path) -> None:
    file, body = files(tmp_path, [CASH, STOCK, OTHER], GOODS)
    trace = Trace()
    plain = verify_filing(file, body, Trace())
    asked = verify_filing(file, body, trace, Named(picks("C02")))
    assert plain.findings == asked.findings
    (found,) = asked.links
    assert found.state is LinkState.LINKED
    (recorded,) = steps(trace, "매핑")
    assert recorded["facts"]["rule"] == "note-amount"
    assert recorded["facts"]["verdicts"] == {"일치": 1, "불일치 가능성": 1}


def test_notes_are_not_asked_when_turned_off(tmp_path: Path) -> None:
    file, body = files(tmp_path, [CASH, STOCK, OTHER], GOODS)
    model = Named(picks("C02"))
    asked = verify_filing(file, body, Trace(), model, ask_notes=False)
    assert (model.asked, asked.links) == ([], ())
    assert asked.findings == verify_filing(file, body, Trace()).findings
