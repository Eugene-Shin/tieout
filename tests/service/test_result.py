import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from tests.harness.test_explain import text
from tests.harness.test_link import CASH, RECEIVABLE, TRADE, body, picks
from tests.harness.test_note_link import CASH as NOTE_CASH
from tests.harness.test_note_link import GOODS, OTHER, STOCK, files
from tests.harness.test_note_link import picks as note_picks
from tests.harness.test_pipeline import Named, filing
from tests.notes_builder import build_notes, paragraph, statement, table, unit
from tests.statements_builder import Tagged, audited, build_filing, tagged
from tests.xbrl_builder import (
    NAMESPACES,
    ROLE,
    SEPARATE,
    FactSpec,
    NoteTableSpec,
    RelationSpec,
    ReportSpec,
    build,
)
from worker.harness.model import ModelError
from worker.harness.patience import PatientModel
from worker.harness.pipeline import ROOT, verify_filing
from worker.harness.trace import Trace
from worker.parsing.model import Period, Scope, SourceLocation
from worker.parsing.xbrl import load_report
from worker.service.result import _details, clean_label, to_json
from worker.verifier.finding import Evidence, Finding, Verdict
from worker.verifier.reconciliation_table import COMPONENTS_AXIS, NEW_MEMBER, OLD_MEMBER
from worker.verifier.rule import load_rules
from worker.verifier.standard import OPERATING_PROFIT

RULES = load_rules(ROOT)
PPE = "ifrs-full_PropertyPlantAndEquipment"


def export(path: Path, model: Named | None = None, source: Path | None = None) -> dict[str, Any]:
    result = to_json(
        verify_filing(path, source, Trace(), model), RULES, model="시험" if model else None
    )
    decoded: dict[str, Any] = json.loads(json.dumps(result, ensure_ascii=False))
    return decoded


def test_an_issue_carries_the_calculation_and_where_it_was_read(tmp_path: Path) -> None:
    result = export(filing(tmp_path))
    (issue,) = result["issues"]
    assert (issue["verdict"], issue["kind"], issue["account"]) == ("오류", "sum", "자산합계")
    this_year, last_year = issue["periods"]
    assert (this_year["period"], this_year["verdict"]) == ("2025-12-31", "오류")
    assert (this_year["reported"], this_year["difference"]) == ("1204000000", "38000000")
    assert [line["label"] for line in this_year["lines"]][:2] == ["자산합계", "현금"]
    assert all(line["file"] and line["line"] for line in this_year["lines"])
    # 맞은 기간도 함께 보여야 한 해만 틀렸다는 것을 알 수 있다.
    assert (last_year["period"], last_year["verdict"]) == ("2024-12-31", "일치")


def test_what_was_not_asked_stays_unverifiable(tmp_path: Path) -> None:
    source, file = body(tmp_path, [CASH, RECEIVABLE], [CASH, TRADE]), filing(tmp_path)
    questions: list[list[dict[str, str]]] = []
    script = Named(text())
    model = PatientModel(script, script.endpoint, known={}, keep=lambda *_: None, most=1)
    asked = to_json(
        verify_filing(file, source, Trace(), model, prepare=questions.extend), RULES, model="시험"
    )
    plain = to_json(verify_filing(file, source, Trace()), RULES)
    assert (len(questions), len(script.asked)) == (2, 1)
    assert (asked["modelUnasked"], plain["modelUnasked"]) == (1, 0)
    assert asked["counts"] == plain["counts"]
    assert asked["unverifiable"] == plain["unverifiable"]


def test_a_year_not_yet_confirmed_is_told(tmp_path: Path) -> None:
    assert export(filing(tmp_path))["newYear"] is None
    result = export(filing(tmp_path, "2026-01-01~2026-12-31"))
    assert result["newYear"] == 2026
    assert (result["counts"]["issues"], result["counts"]["errors"]) == (1, 0)


def test_only_the_rules_of_the_filings_standard_are_listed(tmp_path: Path) -> None:
    listed = {rule["id"] for rule in export(filing(tmp_path))["rules"]}
    assert "note-amount" in listed
    assert not {rule for rule in listed if rule.endswith("-1118")}


def test_a_reconciliation_is_shown_as_a_sum(tmp_path: Path) -> None:
    rows = [("영업이익", "1,000"), ("처분이익", "(120)"), ("종전 기준 영업이익", "970")]
    source = build_notes(
        tmp_path / "b.zip", paragraph("1. 영업손익"), unit("원"), table([("구분", "당기")], *rows)
    )
    result = export(filing(tmp_path, "2027-01-01~2027-12-31"), None, source)
    (issue,) = [i for i in result["issues"] if i["rule"] == "operating-profit-reconciliation"]
    assert (issue["kind"], issue["verdict"], issue["account"]) == (
        "sum",
        "불일치 가능성",
        "종전 기준 영업이익",
    )
    assert issue["periods"][0]["reported"] == "970"


def test_counts_add_up_to_what_is_listed(tmp_path: Path) -> None:
    result = export(filing(tmp_path))
    counts = result["counts"]
    assert (counts["issues"], counts["errors"]) == (len(result["issues"]), 1)
    assert counts["consistent"] == sum(row["count"] for row in result["consistent"])
    assert counts["unverifiable"] == sum(row["count"] for row in result["unverifiable"])


def test_the_model_answer_is_kept_apart_from_the_verdict(tmp_path: Path) -> None:
    plain = export(filing(tmp_path))
    asked = export(filing(tmp_path), Named(text()))
    assert plain["issues"][0]["explanation"] is None
    assert asked["issues"][0]["explanation"]["label"] == "재고"
    assert asked["model"] == "시험"
    assert asked["issues"][0]["verdict"] == plain["issues"][0]["verdict"]


def test_a_row_linked_by_the_model_replaces_what_could_not_be_verified(tmp_path: Path) -> None:
    source = body(tmp_path, [CASH, RECEIVABLE], [CASH, TRADE])
    file = filing(tmp_path)
    plain, asked = (
        to_json(verify_filing(file, source, Trace(), model), RULES)
        for model in (None, Named(ModelError("x"), picks("C01")))
    )
    assert asked["counts"]["unverifiable"] == plain["counts"]["unverifiable"] - 1
    assert asked["counts"]["consistent"] == plain["counts"]["consistent"] + 1
    assert asked["counts"]["issues"] == plain["counts"]["issues"] + 1
    (linked,) = [issue for issue in asked["issues"] if issue["link"]]
    assert (linked["account"], linked["verdict"]) == (RECEIVABLE[0], "불일치 가능성")
    assert linked["link"] == {"target": TRADE[0], "text": "같은 채권이다."}
    assert [period["verdict"] for period in linked["periods"]] == ["불일치 가능성", "일치"]
    # 지적에 AI가 이었다고 적혀 있어 일치한 목록에는 다시 적지 않는다.
    assert asked["matched"] == []


def test_a_match_made_by_the_model_is_told(tmp_path: Path) -> None:
    concept = "ifrs-full_CurrentTradeReceivables"
    file = build(
        tmp_path / "r.zip",
        ReportSpec([FactSpec(concept, "3000", "0", SEPARATE)], [], labels={concept: RECEIVABLE[0]}),
    )
    row = Tagged(RECEIVABLE[0], concept, RECEIVABLE[1:])
    # 금액이 같은 줄이 둘이라 코드는 고르지 못한다.
    names = (TRADE[0], "이름이 다른 채권")
    audit = audited("재무상태표", *((name, "", *RECEIVABLE[1:]) for name in names))
    source = build_filing(tmp_path / "b.zip", tagged("BS_S", row), separate=[audit])
    plain, asked = (
        to_json(verify_filing(file, source, Trace(), model), RULES)
        for model in (None, Named(picks("C01")))
    )
    assert asked["counts"]["issues"] == plain["counts"]["issues"]
    assert asked["counts"]["consistent"] > plain["counts"]["consistent"]
    assert plain["matched"] == []
    # 짝을 찾지 못했어도 다른 비교에서 읽은 금액과 위치를 적는다.
    (unmatched,) = [
        i for i in plain["details"]["items"] if i["reason"].startswith("감사보고서에서 같은")
    ]
    (amount,) = unmatched["amounts"]
    assert (amount["period"], amount["value"]) == ("2025-12-31", "3000")
    assert amount["file"].endswith(".xbrl")
    (item,) = [i for i in asked["details"]["items"] if "link" in i and i["period"] == "2025-12-31"]
    assert (item["link"], item["verdict"]) == (TRADE[0], "일치")
    (matched,) = asked["matched"]
    assert (matched["account"], matched["target"]) == (RECEIVABLE[0], TRADE[0])
    assert matched["path"] == ["감사보고서", TRADE[0]]
    assert (matched["rule"], matched["scope"]) == ("audited-statement-amount", "별도")
    (shown,) = asked["matrix"]["rows"]
    assert shown["cells"]["audited"] == {
        "verdict": "일치",
        "issue": None,
        "issues": [],
        "linked": True,
        "others": 0,
    }


def test_an_account_linked_to_a_note_is_shown_with_the_name_in_the_note(tmp_path: Path) -> None:
    file, source = files(tmp_path, [NOTE_CASH, STOCK, OTHER], GOODS)
    asked = to_json(verify_filing(file, source, Trace(), Named(note_picks("C02"))), RULES)
    (linked,) = [issue for issue in asked["issues"] if issue["link"]]
    assert (linked["account"], linked["verdict"]) == ("상품", "불일치 가능성")
    assert linked["link"]["target"] == "주석 0 팔 물건 / 당기말"


def test_a_renamed_account_keeps_the_answer_of_the_model(tmp_path: Path) -> None:
    goods = table([("구분", "당기말", "전기말")], ("팔 물건", "3,500,003", "2,000,004"))
    file, source = files(tmp_path, [NOTE_CASH, STOCK, OTHER], goods)
    found = verify_filing(file, source, Trace(), Named(note_picks("C02")))
    names = {(Scope.SEPARATE, "ifrs-full_Item1"): "회사가 적은 이름"}
    result = to_json(replace(found, printed_names=names), RULES)
    (linked,) = [issue for issue in result["issues"] if issue["link"]]
    assert linked["account"] == "회사가 적은 이름"
    # 지적이 된 것은 일치한 목록에 다시 적지 않는다.
    assert result["matched"] == []


def test_a_match_in_a_note_tells_where_it_is_and_how_much(tmp_path: Path) -> None:
    goods = table(
        [("구분", "당 기 말", "전기말")],
        ("팔 물건", "3,000,003", "2,000,004"),
        ("보관료", "11,111", "22,222"),
    )
    notes = paragraph("1. 창고당기말 현재 창고의 내역은 다음과 같습니다.") + goods
    file, source = files(tmp_path, [NOTE_CASH, STOCK, OTHER], notes)
    result = to_json(verify_filing(file, source, Trace(), Named(note_picks("C02"))), RULES)
    (matched,) = result["matched"]
    assert matched["path"] == ["주석 1. 창고", "팔 물건", "당기말"]
    assert matched["periods"] == [
        {"period": f"{year}-12-31", "reported": printed, "computed": noted, "difference": gap}
        for year, printed, noted, gap in (
            (2025, "3000003", "3000003", "0"),
            (2024, "2000004", "2000004", "0"),
        )
    ]


def test_the_sign_printed_in_a_note_is_shown(tmp_path: Path) -> None:
    def verified(name: str, *amounts: str) -> dict[str, Any]:
        (tmp_path / name).mkdir()
        notes = table([("구분", "당기말", "전기말")], ("합계", *amounts))
        tax = ("팔 물건", "-3,000,003", "2,000,004")
        file, source = files(tmp_path / name, [NOTE_CASH, tax, OTHER], notes)
        return to_json(verify_filing(file, source, Trace()), RULES)

    plain = verified("plain", "3,500,003", "2,000,004")
    result = verified("printed", "(3,500,003)", "(2,000,004)")
    # 부호는 판정에 쓰지 않는다.
    assert result["counts"] == plain["counts"]
    (issue,), (same,) = result["issues"], plain["issues"]
    assert [p["verdict"] for p in issue["periods"]] == [p["verdict"] for p in same["periods"]]
    wrong, right = issue["periods"]
    assert (wrong["reported"], wrong["computed"], wrong["difference"]) == (
        "-3000003",
        "-3500003",
        "500000",
    )
    assert wrong["lines"][1]["value"] == "-3500003"
    # 본문은 양수이고 주석은 음수이다. 크기만 비교한다.
    assert (right["reported"], right["computed"], right["difference"]) == (
        "2000004",
        "-2000004",
        "0",
    )


def test_audited_details_are_shown_as_a_sum(tmp_path: Path) -> None:
    printed = [CASH, ("매출채권", "3,000", "2,500")]
    parts = [("국내채권", "1,000", "2,000"), ("해외채권", "2,000", "500")]
    source = body(tmp_path, printed, [CASH, ("매출채권", "", "-"), *parts])
    items = export(filing(tmp_path), source=source)["details"]["items"]
    (item,) = [i for i in items if i["account"] == "매출채권" and i.get("computed") == "3000"]
    assert (item["kind"], item["verdict"]) == ("sum", "일치")
    assert [line["value"] for line in item["lines"]] == ["3000", "1000", "2000"]


def test_note_details_are_shown_as_a_sum_with_the_name_of_their_table(tmp_path: Path) -> None:
    members = {"ifrs-full_PpeMember": ["ifrs-full_LandMember", "ifrs-full_BuildingsMember"]}
    facts = []
    amounts = {"2025-12-31": (900, 300, 650), "2024-12-31": (700, 300, 400)}
    for period, values in amounts.items():
        for value, member in zip(values, ("", "LandMember", "BuildingsMember"), strict=True):
            extra = (
                '<xbrldi:explicitMember dimension="ifrs-full:ClassesAxis">'
                f"ifrs-full:{member}</xbrldi:explicitMember>"
                if member
                else ""
            )
            facts.append(FactSpec(PPE, str(value), "0", SEPARATE, period, extra_dimension=extra))
    role = "http://example.com/role/D210005"
    spec = ReportSpec(
        facts,
        [RelationSpec("ifrs-full_Total", {PPE: "1"}, role)],
        roles={role: "[D210005] 재무상태표 - 별도 | Statement"},
        labels={PPE: "유형자산", "ifrs-full_LandMember": "토지"},
        note_tables=[NoteTableSpec({PPE: []}, {"ifrs-full_ClassesAxis": members})],
    )
    (issue,) = export(build(tmp_path / "r.zip", spec))["issues"]
    assert (issue["rule"], issue["kind"], issue["verdict"]) == (
        "note-amount",
        "sum",
        "불일치 가능성",
    )
    table = "주석 [D822105a] 유형자산의 공시"
    assert [p["noteTable"] for p in issue["periods"]] == [table, table]
    assert [line["value"] for line in issue["periods"][0]["lines"]] == ["900", "300", "650"]


def test_notes_are_compared_under_the_name_the_company_printed(tmp_path: Path) -> None:
    """XBRL 표준 이름은 공시에서 찾을 수 없다. 회사가 재무제표에 적은 이름으로 보인다."""
    deposits, lease, long_lease = "ifrs-full_Deposits", "dart_Lease", "dart_LongLease"
    labels = {deposits: "현금성자산으로 분류되지 않는 단기예금"}
    labels |= {lease: "유동 리스부채", long_lease: "비유동 리스부채"}
    facts = [
        FactSpec(c, v, "0", SEPARATE)
        for c, v in zip(labels, ("900000", "300000", "650000"), strict=True)
    ]
    role = "http://example.com/role/D210005"
    spec = ReportSpec(
        facts,
        [RelationSpec("ifrs-full_Total", dict.fromkeys(labels, "1"), role)],
        roles={role: "[D210005] 재무상태표 - 별도 | Statement"},
        labels=labels,
    )
    source = build_notes(
        tmp_path / "b.zip",
        statement([facts[0]], "단기금융상품 (주4,5)"),
        # 두 계정을 같은 이름으로 적었으면 가릴 수 없어 XBRL의 이름을 쓴다.
        statement(facts[1:], "리스부채"),
        paragraph("1. 금융상품"),
        unit("원"),
        table([("구분", "당기말")], ("단기금융상품", "900,000")),
    )
    result = export(build(tmp_path / "r.zip", spec), source=source)
    items = [i for i in result["details"]["items"] if i["rule"] == "note-amount"]
    assert {i["account"] for i in items} == {"단기금융상품", "유동 리스부채", "비유동 리스부채"}
    (matched,) = [i for i in items if i["verdict"] == "일치"]
    assert matched["lines"][0]["label"] == "단기금융상품"


def test_the_matrix_shows_main_accounts_and_every_account_with_an_issue(tmp_path: Path) -> None:
    other = "entity00000001_Other"
    facts = [
        FactSpec("ifrs-full_Assets", "30000000"),
        FactSpec("ifrs-full_CurrentAssets", "10000000"),
        FactSpec("ifrs-full_NoncurrentAssets", "20000000"),
        FactSpec(other, "15000000"),
        FactSpec("ifrs-full_Assets", "7000000", period="2024-12-31"),
    ]
    relations = [
        RelationSpec(
            "ifrs-full_Assets", {"ifrs-full_CurrentAssets": "1", "ifrs-full_NoncurrentAssets": "1"}
        ),
        RelationSpec(other, {"ifrs-full_CurrentAssets": "1"}),
    ]
    spec = ReportSpec(facts, relations, labels={other: "기타 (주3)"})
    matrix = export(build(tmp_path / "r.zip", spec))["matrix"]
    assert (matrix["scope"], matrix["period"]) == ("연결", "2025-12-31")
    rows = {row["account"]: row for row in matrix["rows"]}
    assert set(rows) == {"자산총계", "기타"}
    assert rows["자산총계"]["amount"] == "30000000"
    assert rows["자산총계"]["cells"]["sum"] == {
        "verdict": "일치",
        "issue": None,
        "issues": [],
        "linked": False,
        "others": 0,
    }
    assert rows["기타"]["cells"]["sum"]["issue"] == 1


def test_the_matrix_shows_both_statements_and_the_year_before(tmp_path: Path) -> None:
    """별도나 전기에만 있는 지적이 대조표에서 빠지지 않는다."""
    assets, current, rest = (
        f"ifrs-full_{name}" for name in ("Assets", "CurrentAssets", "NoncurrentAssets")
    )
    other = "entity00000001_Other"
    facts = [
        *(FactSpec(n, v, "0") for n, v in ((assets, "30"), (current, "10"), (rest, "20"))),
        *(
            FactSpec(n, v, "0", SEPARATE)
            for n, v in ((assets, "900"), (current, "300"), (rest, "500"), (other, "300"))
        ),
        *(
            FactSpec(n, v, "0", period="2024-12-31")
            for n, v in ((assets, "70"), (current, "20"), (rest, "40"))
        ),
    ]
    separate = "http://example.com/role/D210005"
    relations = [
        RelationSpec(assets, {current: "1", rest: "1"}),
        RelationSpec(assets, {current: "1", rest: "1"}, separate),
        RelationSpec(other, {current: "1"}, separate),
    ]
    roles = {
        ROLE: "[D210000] 재무상태표 - 연결 | Statement",
        separate: "[D210005] 재무상태표 - 별도 | Statement",
    }
    result = export(build(tmp_path / "r.zip", ReportSpec(facts, relations, roles=roles)))
    matrix = result["matrix"]
    assert (matrix["scope"], matrix["period"]) == ("연결", "2025-12-31")
    shown = [
        (
            row["scope"],
            row["account"],
            *(
                (side["amount"], side["cells"].get("sum", {}).get("verdict"))
                for side in (row, row["before"])
            ),
        )
        for row in matrix["rows"]
    ]
    assert shown[0] == ("연결", "자산총계", ("30", "일치"), ("70", "오류"))
    assert shown[1][:3] == ("별도", "자산총계", ("900", "불일치 가능성"))
    assert shown[1][3] == (None, None)
    in_cells = {
        number
        for row in matrix["rows"]
        for side in (row, row["before"])
        for cell in side["cells"].values()
        for number in cell["issues"]
    }
    assert in_cells == {issue["id"] for issue in result["issues"]}
    before = result["details"]["cells"][0]["before"]["sum"]
    assert before == {"issues": matrix["rows"][0]["before"]["cells"]["sum"]["issues"], "items": []}


def test_a_filing_in_the_2027_taxonomy_shows_the_new_operating_profit(tmp_path: Path) -> None:
    dart = "http://dart.fss.or.kr/taxonomy/2027-01-31/ifrs/dart"
    ifrs = "https://xbrl.ifrs.org/taxonomy/2025-03-27/ifrs-full"
    year = "2027-01-01~2027-12-31"
    member = '<xbrldi:explicitMember dimension="{}">{}</xbrldi:explicitMember>'
    amounts = {"": "1000", NEW_MEMBER: "1000", "dart_OtherMember": "-120", OLD_MEMBER: "880"}
    facts = [
        FactSpec(
            OPERATING_PROFIT,
            value,
            member=SEPARATE,
            period=year,
            extra_dimension=member.format(
                COMPONENTS_AXIS.replace("_", ":", 1), name.replace("_", ":", 1)
            )
            if name
            else "",
        )
        for name, value in amounts.items()
    ]
    namespaces = {**NAMESPACES, "dart": dart, "ifrs-full": ifrs}
    spec = ReportSpec(facts, [], document_period=year, namespaces=namespaces)
    result = export(build(tmp_path / "r.zip", spec))
    assert result["taxonomy"] == "2027-01-31"
    checked = {row["rule"]: row["count"] for row in result["consistent"]}
    assert checked["operating-profit-reconciliation"] == 1
    assert checked["operating-profit-statement"] == 1
    assert ("영업이익(제1118호)", "1000") in [
        (row["account"], row["amount"]) for row in result["matrix"]["rows"]
    ]


def test_no_matrix_without_any_comparison(tmp_path: Path) -> None:
    assert export(build(tmp_path / "r.zip", ReportSpec([], [])))["matrix"] is None


def test_labels_lose_only_note_numbers_and_units() -> None:
    assert clean_label("매출채권 (주4,5,7) ") == "매출채권"
    assert clean_label("계속영업주당이익(손실) (단위 : 원)") == "계속영업주당이익(손실)"
    assert clean_label("영업이익(손실)") == "영업이익(손실)"


def test_every_comparison_that_is_not_an_issue_is_listed(tmp_path: Path) -> None:
    result = export(filing(tmp_path))
    items = result["details"]["items"]
    assert len(items) == result["counts"]["consistent"] + result["counts"]["unverifiable"]
    assert result["detailsKey"] == result["details"]["key"]
    matched = next(item for item in items if item["verdict"] == "일치")
    assert (matched["reported"], matched["period"]) == (matched["computed"], "2024-12-31")
    assert all(line["file"] and line["line"] for line in matched["lines"])
    # 비어 있는 값은 적지 않는다. 수천 건이라 크기가 크게 준다.
    assert "noteTable" not in matched


def test_a_cell_of_the_matrix_leads_to_everything_compared_there(tmp_path: Path) -> None:
    source = body(tmp_path, [CASH, RECEIVABLE], [CASH, TRADE])
    result = to_json(verify_filing(filing(tmp_path), source, Trace()), RULES)
    details = result["details"]
    rows = result["matrix"]["rows"]
    assert len(rows) == len(details["cells"])
    for row, cells in zip(rows, details["cells"], strict=True):
        assert row["cells"].keys() == cells.keys() - {"before"}
        for column, cell in row["cells"].items():
            verdicts = {details["items"][place]["verdict"] for place in cells[column]["items"]}
            assert cell["issue"] in (cells[column]["issues"] or [None])
            assert cell["issue"] or cell["verdict"] in verdicts


def test_a_cell_counts_the_other_reasons(tmp_path: Path) -> None:
    # 자산은 세 계산식의 합계다. 어긋난 둘은 한 지적으로 모이고, 하나는 세부 항목이 없다.
    assets = "ifrs-full_Assets"
    roles = [f"http://example.com/role/D21000{n}" for n in (0, 1, 2)]
    spec = ReportSpec(
        [
            FactSpec(assets, "1000", "0"),
            FactSpec("entity00000001_A", "700", "0"),
            FactSpec("entity00000001_C", "600", "0"),
        ],
        [
            RelationSpec(assets, {"entity00000001_A": "1"}, roles[0]),
            RelationSpec(assets, {"entity00000001_B": "1"}, roles[1]),
            RelationSpec(assets, {"entity00000001_C": "1"}, roles[2]),
        ],
        roles={role: "[D210000] 재무상태표 - 연결 | Statement" for role in roles},
    )
    result = export(build(tmp_path / "r.zip", spec))
    (row,) = result["matrix"]["rows"]
    assert row["cells"]["sum"]["verdict"] in ("오류", "불일치 가능성")
    assert row["cells"]["sum"]["others"] == 1
    cell = result["details"]["cells"][0]["sum"]
    assert (len(cell["issues"]), len(cell["items"])) == (1, 1)
    assert result["details"]["items"][cell["items"][0]]["missing"] == ["entity00000001_B"]


def test_an_equity_column_is_not_shown_as_the_amount_of_the_account() -> None:
    period = Period(date(2025, 12, 31), date(2025, 1, 1))
    opening = "dart_EquityAtBeginningOfPeriod"
    place = SourceLocation("r.xbrl", 7, "")
    column = Finding(
        rule_id="xbrl-source-amount",
        rule_version=1,
        verdict=Verdict.CONSISTENT,
        statement="XBRL과 자본변동표 - 연결",
        scope=Scope.CONSOLIDATED,
        period=period,
        total_concept=opening,
        total_label="2025.01.01 (기초자본) / 자본금",
        reason="",
        evidence=(Evidence(opening, "기초자본", Decimal(1), Decimal(17), place),),
    )
    absent = replace(
        column,
        rule_id="opening-equity-balance",
        verdict=Verdict.NOT_VERIFIABLE,
        statement="자본변동표 ↔ 전기 재무상태표 - 연결",
        total_label="기초 자본총계",
        evidence=(),
    )
    checks = {rule.id: rule.check for rule in RULES}
    shown, missing = _details([column, absent], checks, {}, {}, [], str)["items"]
    assert "concept" not in shown
    assert missing["concept"] == opening
    assert "amounts" not in missing


def test_every_place_names_the_section_in_the_dart_contents(tmp_path: Path) -> None:
    """DART 화면에는 줄 번호가 없어, 회계사는 목차의 이름으로 찾아간다."""
    file, _ = files(tmp_path, [NOTE_CASH], "")
    context = {fact.context.period: fact.location.context_id for fact in load_report(file).facts}
    row = Tagged(NOTE_CASH[0], "ifrs-full_Item0", NOTE_CASH[1:], [*context.values()])
    source = build_filing(
        tmp_path / "b.zip",
        "<TITLE>4-1. 재무상태표</TITLE>",
        tagged("BS_S", row),
        # 같은 값이 자본변동표에도 실려 있으면 앞의 재무상태표를 가리킨다.
        "<TITLE>4-3. 자본변동표</TITLE>",
        tagged("SCE_S", row),
        '<TITLE ATOC="Y">5. 재무제표 <SPAN>주석</SPAN></TITLE>',
        paragraph("1. 현금"),
        unit(),
        table([("구분", "당기말", "전기말")], NOTE_CASH),
    )
    items = export(file, source=source)["details"]["items"]
    matched = [i for i in items if i["rule"] == "note-amount" and i["verdict"] == "일치"]
    assert len(matched) == 2
    for item in matched:
        statement, note = item["lines"]
        assert (statement["section"], note["section"]) == ("4-1. 재무상태표", "5. 재무제표 주석")
    # 첨부한 감사보고서처럼 절을 모르는 파일에는 적지 않는다.
    assert all(
        "section" not in line
        for i in export(file)["details"]["items"]
        for line in i.get("lines", [])
    )
