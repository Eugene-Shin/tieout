from dataclasses import replace
from pathlib import Path

import pytest

from tests.body_builder import balance_sheet, build_body, equity_statement
from tests.harness.test_coverage import ALL
from tests.harness.test_coverage import answer as chosen
from tests.harness.test_coverage import filing as coverage_filing
from tests.harness.test_explain import text as answer
from tests.harness.test_pipeline import Named, filing
from tests.notes_builder import build_notes, paragraph, statement, table, unit
from tests.statements_builder import Tagged, audited, build_filing, tagged
from tests.xbrl_builder import (
    NAMESPACES,
    SEPARATE,
    FactSpec,
    RelationSpec,
    ReportSpec,
    build,
    load_case,
    write_zip,
)
from worker.cli import main

CASES = "tests/fixtures/calculation"
ASSETS = "ifrs-full_Assets"


@pytest.mark.parametrize(("case", "code"), [("valid", 0), ("violation", 1)])
def test_verify_exit_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], case: str, code: int
) -> None:
    path = build(tmp_path / "r.zip", load_case(f"{CASES}/{case}.json")[0])
    assert main(["verify", str(path)]) == code
    assert ("[오류]" in capsys.readouterr().out) is bool(code)


def test_relations(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = build(tmp_path / "r.zip", load_case(f"{CASES}/valid.json")[0])
    assert main(["relations", str(path)]) == 0
    assert "계산 관계 3개" in capsys.readouterr().out


def test_fetch_needs_a_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("OPENDART_API_KEY", raising=False)
    assert main(["fetch", "20260310002820"]) == 2
    assert "OPENDART_API_KEY" in capsys.readouterr().err


def test_not_a_zip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "r.zip"
    path.write_text("아님")
    assert main(["verify", str(path)]) == 2
    assert "압축" in capsys.readouterr().err


def test_verify_compares_with_the_body(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    facts = [
        FactSpec(
            "ifrs-full_Equity", "17", "0", SEPARATE, "2024-12-31", "ifrs-full_IssuedCapitalMember"
        ),
        FactSpec("ifrs-full_IssuedCapital", "170", "0", SEPARATE, "2024-12-31"),
    ]
    # "오류"를 낼 수 있는 사업연도의 공시.
    spec = ReportSpec(facts, [], document_period="2024-01-01~2024-12-31")
    path = build(tmp_path / "r.zip", spec)
    body = build_body(
        tmp_path / "b.zip",
        equity_statement(("자본금",), ("2024.12.31 (기말자본)", "17")),
        balance_sheet(("자본금", "170", "170")),
    )
    assert main(["verify", str(path)]) == 0
    assert "공시 본문과 대조하지 않음" in capsys.readouterr().out
    assert main(["verify", str(path), "--body", str(body)]) == 1
    out = capsys.readouterr().out
    assert "공시 본문에서도 두 금액이 다름" in out
    assert "본문: 20260318000001.xml" in out


def test_verify_compares_with_the_notes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    item, role = "ifrs-full_Inventories", "http://example.com/role/D210005"
    facts = [
        FactSpec(item, "900000", "0", SEPARATE),
        FactSpec(item, "700000", "0", SEPARATE, "2024-12-31"),
    ]
    spec = ReportSpec(
        facts,
        [RelationSpec("ifrs-full_Assets", {item: "1"}, role)],
        roles={role: "[D210005] 재무상태표 - 별도"},
        labels={item: "재고자산"},
    )
    path = build(tmp_path / "r.zip", spec)
    grid = table([("구분", "당기말", "전기말")], ("합계", "990,000", "700,000"))
    blocks = (statement(facts), paragraph("1. 재고자산"), unit(), grid)
    body = build_notes(tmp_path / "b.zip", *blocks)
    main(["verify", str(path)])
    assert "공시 본문이 없어 주석을 읽지 않음" in capsys.readouterr().out
    main(["verify", str(path), "--body", str(body)])
    out = capsys.readouterr().out
    assert "[불일치 가능성] 재고자산" in out
    assert "주석 1 합계 / 당기말 = 990,000" in out


def test_verify_compares_the_statements_and_the_audit_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = build(tmp_path / "r.zip", ReportSpec([FactSpec(ASSETS, "900000", "0", SEPARATE)], []))
    printed = tagged("BS_S", Tagged("자산총계", ASSETS, ("990,000", "700,000")))
    audit = audited("재무상태표", ("자산총계", "", "990,000", "770,000"))
    body = build_filing(tmp_path / "b.zip", "<TITLE>재무제표</TITLE>", printed, separate=[audit])
    assert main(["verify", str(path), "--body", str(body)]) == 0
    out = capsys.readouterr().out
    assert "[불일치 가능성] 자산총계" in out
    assert "감사보고서의 금액은 보고서 본문과 같아 XBRL 값이 잘못된 것일 수 있음" in out
    assert "감사보고서 자산총계 = 770,000" in out


def test_verify_shows_the_lines_that_explain_a_different_coverage(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = build(tmp_path / "r.zip", ReportSpec([FactSpec(ASSETS, "900000", "0", SEPARATE)], []))
    rows = [
        Tagged("사채", "ifrs-full_BondsIssued", ("40,000", "30,000")),
        Tagged("사채할인발행차금", "dart_Discount", ("-1,000", "-900")),
    ]
    audit = audited("재무상태표", ("사채", "", "39,000", "29,100"))
    body = build_filing(
        tmp_path / "b.zip", "<TITLE>재무제표</TITLE>", tagged("BS_S", *rows), separate=[audit]
    )
    main(["verify", str(path), "--body", str(body)])
    out = capsys.readouterr().out
    note = "담은 범위: 본문의 사채 + 사채할인발행차금 = 감사보고서의 사채. 두 기간 모두 맞음"
    # 당기와 전기가 한 건으로 묶이므로 한 번만 적는다.
    assert out.count(note) == 1
    assert "행 사채할인발행차금\n" in out


def test_info_shows_metadata_and_unmapped_items(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = ReportSpec(
        facts=[FactSpec("ifrs-full_Assets", "3000000"), FactSpec("entity00000001_A", "1")],
        relations=[],
        labels={"entity00000001_A": "자체 항목"},
        document={
            "DocumentTitle": [("ko", "사업보고서")],
            "DomesticExchange": [("ko", "코스닥시장상장법인")],
        },
    )
    assert main(["info", str(build(tmp_path / "r.zip", spec))]) == 0
    out = capsys.readouterr().out
    for text in ("사업보고서", "코스닥시장상장법인", "2024-06-30", "3,000,000", "XBRL에 없음"):
        assert text in out
    assert "entity00000001_A  자체 항목 (회사가 만든 항목)" in out


@pytest.mark.parametrize("command", ["verify", "info"])
def test_warns_about_an_unregistered_taxonomy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    dart = "http://dart.fss.or.kr/taxonomy/2027-03-31/ifrs/dart"
    spec = ReportSpec(
        facts=[FactSpec("ifrs-full_Assets", "1")],
        relations=[],
        namespaces={**NAMESPACES, "dart": dart},
    )
    assert main([command, str(build(tmp_path / "r.zip", spec))]) == 0
    assert "등록되지 않은 택사노미" in capsys.readouterr().out


def test_ratio_rules_are_not_run_on_xbrl(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """정보보호 비율 규칙은 KISA 공시에만 쓴다. 섞이면 "검증 불가"가 규칙 수만큼 부풀려진다."""
    spec = ReportSpec(
        facts=[FactSpec("ifrs-full_Assets", "1")],
        relations=[RelationSpec("ifrs-full_Assets", {"ifrs-full_Cash": "1"}, "http://x.test/r")],
        roles={"http://x.test/r": "범위를 알 수 없는 표"},
    )
    main(["verify", str(build(tmp_path / "r.zip", spec))])
    assert capsys.readouterr().out.count("연결·별도 구분을 알 수 없음") == 1


def test_verify_runs_rules_only_on_their_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = load_case(f"{CASES}/violation.json")[0]
    half = replace(spec, document={"DocumentTitle": [("ko", "반기보고서")]})
    assert main(["verify", str(build(tmp_path / "h.zip", half))]) == 0
    out = capsys.readouterr().out
    # 합계 규칙은 반기보고서에도 쓰지만 오탐 검사 전이라 "오류"로 확정하지 않는다.
    # 나머지 일곱은 사업보고서에만 쓴다.
    assert "[불일치 가능성]" in out
    assert "오탐 검사를 아직 하지 않은 보고서 종류" in out
    assert out.count("반기보고서에는 적용하지 않는 규칙 1건") == 7
    unknown = replace(spec, document={})
    assert main(["verify", str(build(tmp_path / "u.zip", unknown))]) == 0
    out = capsys.readouterr().out
    assert "[오류]" not in out
    assert out.count("보고서 종류를 알 수 없음: 표시 없음 1건") == 12


def test_verify_groups_periods_and_counts_what_was_not_checked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    total, part = "ifrs-full_Assets", "ifrs-full_CurrentAssets"
    facts = [
        FactSpec(concept, value, "0", period=f"{year}-12-31")
        for year in (2024, 2025)
        for concept, value in ((total, "100"), (part, "-100"))
    ]
    relations = [
        RelationSpec(total, {part: "1"}),
        RelationSpec("ifrs-full_Liabilities", {"ifrs-full_CurrentLiabilities": "1"}),
    ]
    path = str(build(tmp_path / "r.zip", ReportSpec(facts, relations, labels={total: "자산총계"})))
    main(["verify", path])
    out = capsys.readouterr().out
    assert out.count("[불일치 가능성] 자산총계") == 1
    assert "## XBRL 입력 문제 1건" in out
    assert "원인: 부호" in out
    assert "2024-12-31" in out
    assert "2025-12-31" in out
    assert "[검증 불가]" not in out
    assert "합계와 세부 항목이 모두 없음 1건" in out
    main(["verify", path, "--all"])
    assert "[검증 불가] ifrs-full_Liabilities" in capsys.readouterr().out


@pytest.mark.parametrize("broken", ["zip", "member"])
def test_an_unreadable_body_does_not_stop_the_other_checks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], broken: str
) -> None:
    spec, _ = load_case(f"{CASES}/violation.json")
    path = str(build(tmp_path / "r.zip", spec))
    body = tmp_path / "b.zip"
    if broken == "zip":
        body.write_text("아님")
    else:
        write_zip(body, {"readme.txt": ""})
    without = main(["verify", path])
    expected = capsys.readouterr().out
    assert main(["verify", path, "--body", str(body)]) == without
    out = capsys.readouterr().out
    assert "공시 본문을 읽지 못함" in out
    assert out.endswith(expected)


def test_a_missing_body_file_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec, _ = load_case(f"{CASES}/valid.json")
    path = str(build(tmp_path / "r.zip", spec))
    assert main(["verify", path, "--body", str(tmp_path / "none.zip")]) == 2
    assert "none.zip" in capsys.readouterr().err


def test_verify_notes_the_consulting_firm_namespace(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec = load_case(f"{CASES}/valid.json")[0]
    main(["verify", str(build(tmp_path / "plain.zip", spec))])
    plain = capsys.readouterr().out
    named = replace(spec, namespaces={**spec.namespaces, "XBRLConsultingFirm": "자체작성"})

    assert main(["verify", str(build(tmp_path / "r.zip", named))]) == 0
    note, _, rest = capsys.readouterr().out.partition("\n\n")
    assert note.startswith("참고(파일 형식): ")
    assert "자체작성" in note
    # 안내일 뿐이라 지적과 판정 건수는 그대로다.
    assert rest == plain
    assert "참고(파일 형식)" not in plain


def test_verify_writes_a_trace(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = str(build(tmp_path / "r.zip", load_case(f"{CASES}/violation.json")[0]))
    folder = tmp_path / "traces"
    assert main(["verify", path, "--trace", str(folder)]) == 1
    (saved,) = folder.iterdir()
    assert saved.stem in capsys.readouterr().out
    assert "r.zip" in saved.read_text(encoding="utf-8")
    assert main(["verify", path, "--trace", str(folder), "--private"]) == 1
    (private,) = [p for p in folder.iterdir() if p != saved]
    assert "r.zip" not in private.read_text(encoding="utf-8")


def test_verify_shows_the_cause_the_model_gave(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    model = Named(answer(), *[answer(row="R02")] * 3)
    monkeypatch.setattr("worker.cli.ChatModel", lambda _: model)
    path = str(filing(tmp_path))
    assert main(["verify", path, "--model", "local"]) == 1
    out = capsys.readouterr().out
    assert "원인 추정(시험): 전기 수치 복사, 재고" in out
    assert "당기 값이 전기 값과 같다." in out
    assert main(["verify", path, "--model", "local"]) == 1
    out = capsys.readouterr().out
    assert "[오류] 자산합계" in out
    assert "원인 확인 못 함" in out


def test_verify_shows_the_group_the_model_chose(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path, body = coverage_filing(tmp_path)
    monkeypatch.setattr("worker.cli.ChatModel", lambda _: Named(chosen(["P01"], ALL)))
    assert main(["verify", str(path), "--body", str(body), "--model", "local"]) == 0
    out = capsys.readouterr().out
    # 당기와 전기 지적에 한 번만 적는다.
    assert out.count("모델이 고른 묶음(시험, 합은 코드로 확인): 본문의 기타부채 = ") == 1
    assert "행 예수금\n" in out


def test_an_unknown_model_is_refused(tmp_path: Path) -> None:
    path = str(filing(tmp_path))
    with pytest.raises(SystemExit):
        main(["verify", path, "--model", "없는-모델"])


def test_a_model_without_its_key_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert main(["verify", str(filing(tmp_path)), "--model", "gemma-4-26b-a4b"]) == 2
    assert "OPENROUTER_API_KEY" in capsys.readouterr().err
