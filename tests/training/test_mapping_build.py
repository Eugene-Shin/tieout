import json
from pathlib import Path
from random import Random

import pytest

from tests.notes_builder import paragraph, table, unit
from tests.statements_builder import Tagged, audited, build_filing, tagged
from training.datasets.mapping import OverlapError, find_pairs, main
from training.datasets.note_mapping import (
    NoteCase,
    NoteFiling,
    Rates,
    is_match,
    is_none,
    load_cases,
)
from training.mapping import Kind, closest, load_mapping
from worker.parsing.statements import load_statements

# 이름, 감사보고서의 이름, 당기, 전기
ROWS = (
    ("유동자산", "Ⅰ. 유동자산", "9,000,000", "8,000,000"),
    ("현금및현금성자산", "현금및현금성자산", "1,000,001", "1,100,002"),
    ("유동재고자산", "재고자산", "2,000,003", "2,200,004"),
    ("단기금융상품", "금융기관예치금", "3,000,005", "3,300,006"),
    ("기타채권", "미수금및미수수익", "1,500,007", "1,600,008"),
    ("선급비용", "선급제비용", "1,400,009", "1,700,010"),
    ("유동파생상품자산", "파생상품", "110,011", "120,012"),
    ("당기법인세자산", "선급법인세", "130,013", "140,014"),
)


def filing(path: Path, *notes: str, rows: tuple[tuple[str, str, str, str], ...] = ROWS) -> Path:
    printed = [Tagged(name, "", (now, prior)) for name, _, now, prior in rows]
    others = [(name, "", now, prior) for _, name, now, prior in rows]
    return build_filing(
        path,
        tagged("BS_S", *printed),
        "<TITLE>5. 재무제표 주석</TITLE>",
        *notes,
        "<TITLE>6. 배당에 관한 사항</TITLE>",
        separate=[audited("재무상태표", *others)],
    )


def names(path: Path) -> dict[str, str]:
    return {p.item.name: p.names[1] for p in find_pairs(path)}


def test_rows_with_the_same_two_amounts_and_other_names_are_pairs(tmp_path: Path) -> None:
    found = names(filing(tmp_path / "a.zip"))
    # 이름이 같은 줄은 코드가 이으므로 문제가 아니다.
    assert set(found) == {row[0] for row in ROWS[2:]}
    assert found["유동재고자산"] == "재고자산"


def test_a_row_the_code_pairs_by_name_is_not_a_candidate(tmp_path: Path) -> None:
    pair = find_pairs(filing(tmp_path / "a.zip"))[0]
    offered = [place.name for place in pair.question(with_match=True).candidates]
    assert offered == [row[1] for row in ROWS[2:]]


def test_a_removed_match_leaves_no_trace(tmp_path: Path) -> None:
    pair = find_pairs(filing(tmp_path / "a.zip"))[0]
    text = pair.question(with_match=False).model_dump_json()
    assert pair.names == ("유동재고자산", "재고자산")
    # 바로 위 줄에도 남지 않아야 한다.
    assert '"재고자산"' not in text
    assert '"재고자산"' in pair.question(with_match=True).model_dump_json()


@pytest.mark.parametrize(
    "changed",
    [
        # 금액이 같은 줄이 둘이면 어느 쪽인지 알 수 없다.
        ("상품", "저장품", "2,000,003", "2,200,004"),
        # 이름이 서로 바뀌어 적힌 줄이다. 재고자산이라는 이름의 줄이 본문에 따로 있다.
        ("재고자산", "상품", "777,777", "888,888"),
    ],
)
def test_an_uncertain_pair_is_not_used(tmp_path: Path, changed: tuple[str, str, str, str]) -> None:
    path = filing(tmp_path / "a.zip", rows=(*ROWS, changed))
    assert "유동재고자산" not in names(path)


def test_a_note_mark_does_not_make_another_name(tmp_path: Path) -> None:
    rows = (*ROWS, ("영업권", "영업권 &lt;주석 27&gt;", "555,555", "444,444"))
    assert "영업권" not in names(filing(tmp_path / "a.zip", rows=rows))


def test_an_empty_prior_amount_is_not_enough(tmp_path: Path) -> None:
    rows = (*ROWS, ("미수수익", "받을이자", "555,555", "-"))
    assert "미수수익" not in names(filing(tmp_path / "a.zip", rows=rows))


NOTE = (
    paragraph("9. 재고자산"),
    paragraph("당기말과 전기말 현재 재고자산의 내역은 다음과 같습니다."),
    unit(),
    table(
        [("구분", "당기말", "전기말")],
        ("제품", "1,500,000", "1,900,000"),
        ("원재료", "500,003", "300,004"),
        ("합 계", "2,000,003", "2,200,004"),
    ),
)


def cases(path: Path, corp: str = "1") -> NoteFiling:
    return load_cases(corp, path.stem, path, load_statements(path))


def matched(filings: list[NoteFiling]) -> list[NoteCase]:
    rates = Rates(filings)
    return [case for case in filings[0].cases if is_match(case, rates)]


def note(*rows: tuple[str, str, str], about: str = "팔 물건") -> str:
    return (
        paragraph(f"9. {about}")
        + paragraph(f"당기말과 전기말 현재 {about}의 내역은 다음과 같습니다.")
        + unit()
        + table([("구분", "당기말", "전기말")], *rows)
    )


GOODS = ("팔 물건", "2,000,003", "2,200,004")
OTHER = ("견본", "70,007", "80,008")


def test_a_note_total_is_paired_with_the_statement_row(tmp_path: Path) -> None:
    total = note(("제품", "1,500,000", "1,900,000"), ("합 계", *GOODS[1:]))
    (case,) = matched([cases(filing(tmp_path / "a.zip", total))])
    question = case.question
    assert (question.item.name, question.item.above) == ("합 계", "제품")
    assert "팔 물건의 내역" in question.context
    assert case.match is not None
    assert question.candidates[case.match].name == "유동재고자산"
    # 재무제표의 어느 항목이든 될 수 있어 이름이 같은 줄도 후보에 둔다.
    assert "현금및현금성자산" in [place.name for place in question.candidates]


def test_an_item_the_rule_links_by_name_is_not_a_problem(tmp_path: Path) -> None:
    assert cases(filing(tmp_path / "a.zip", *NOTE)).cases == ()


def test_a_note_that_does_not_say_current_or_noncurrent_is_not_used(tmp_path: Path) -> None:
    rows = (*ROWS, ("비유동재고자산", "장기재고", "666,666", "333,333"))
    path = filing(tmp_path / "a.zip", note(("합 계", *GOODS[1:])), rows=rows)
    assert matched([cases(path)]) == []


def test_an_unlike_name_needs_other_companies(tmp_path: Path) -> None:
    path = filing(tmp_path / "a.zip", note(GOODS, OTHER))
    assert matched([cases(path)]) == []
    assert len(matched([cases(path, corp) for corp in "123"])) == 1
    # 다른 회사에서는 금액이 다르면 같은 항목으로 보지 않는다.
    others = filing(tmp_path / "b.zip", note(("팔 물건", "1,234,567", "1,345,678"), OTHER))
    assert matched([cases(path), *(cases(others, corp) for corp in "23")]) == []


def test_one_equal_period_under_an_unlike_name_has_no_match(tmp_path: Path) -> None:
    filings = [cases(filing(tmp_path / "a.zip", note(("한빛상사", "2,000,003", "2,100,004"))))]
    (case,) = filings[0].cases
    assert case.match is None
    assert is_none(case, Rates(filings))
    # 이름이 비슷한 줄이 있으면 담은 범위만 다른 같은 항목일 수 있어 쓰지 않는다.
    near = [cases(filing(tmp_path / "b.zip", note(("재고자산 등", "2,000,003", "2,100,004"))))]
    assert not any(is_none(case, Rates(near)) for case in near[0].cases)


def test_an_amount_that_is_zero_in_one_year_is_compared(tmp_path: Path) -> None:
    rows = (*ROWS, ("기타자산", "그 밖의 자산", "-", "777,007"))
    table = note(("보관 물건", "-", "777,007"), OTHER)
    filings = [cases(filing(tmp_path / "a.zip", table, rows=rows))]
    (case,) = filings[0].cases
    assert case.match is not None
    assert case.question.candidates[case.match].name == "기타자산"
    assert not is_none(case, Rates(filings))


def test_a_zero_against_an_amount_is_another_item(tmp_path: Path) -> None:
    (case,) = cases(filing(tmp_path / "a.zip", note(("한빛상사", "-", "2,200,004"), OTHER))).cases
    assert case.match is None


def test_a_note_total_may_differ_by_the_rounding_of_its_rows(tmp_path: Path) -> None:
    rows = [("가", "500,001", "500,001"), ("나", "500,001", "500,001"), ("다", "999,999", "-")]
    # 줄이 네 개라 2.5까지 어긋날 수 있다.
    (case,) = cases(
        filing(tmp_path / "a.zip", note(*rows, ("합 계", "2,000,003", "2,200,002")))
    ).cases
    assert case.match is not None
    # 세부 줄은 더한 값이 아니라 표시 단위 하나까지만 본다.
    (case,) = cases(
        filing(tmp_path / "b.zip", note(*rows, ("한빛상사", "2,000,003", "2,200,002")))
    ).cases
    assert case.match is None


def test_the_only_row_with_an_amount_is_the_whole(tmp_path: Path) -> None:
    empty = ("견본", "-", "-")
    (case,) = matched([cases(filing(tmp_path / "a.zip", note(("한빛상사", *GOODS[1:]), empty)))])
    assert case.match is not None
    assert case.question.candidates[case.match].name == "유동재고자산"
    total = note(("한빛상사", *GOODS[1:]), empty, ("합 계", *GOODS[1:]))
    assert len(matched([cases(filing(tmp_path / "b.zip", total))])) == 2
    assert matched([cases(filing(tmp_path / "c.zip", note(("한빛상사", *GOODS[1:]), OTHER)))]) == []


def test_a_loss_is_not_the_liability_it_left(tmp_path: Path) -> None:
    rows = (*ROWS, ("유동파생상품부채", "파생상품", "-", "777,007"))
    table = note(("파생상품평가손실", "-", "777,007"), OTHER)
    path = filing(tmp_path / "a.zip", table, rows=rows)
    filings = [cases(path, corp) for corp in "123"]
    (case,) = filings[0].cases
    assert case.match is not None
    assert not is_match(case, Rates(filings))
    assert not is_none(case, Rates(filings))


def test_a_removed_note_match_leaves_no_trace(tmp_path: Path) -> None:
    (case,) = matched([cases(filing(tmp_path / "a.zip", note(("합 계", *GOODS[1:]))))])
    left = case.without_match()
    assert len(left.candidates) == len(case.question.candidates) - 1
    assert "유동재고자산" not in left.model_dump_json()


def corpus(folder: Path) -> list[str]:
    raw = folder / "document"
    raw.mkdir()
    lists = {"train": ["1", "2", "3"], "eval": ["4", "5"]}
    for name, corps in lists.items():
        for corp in corps:
            filing(raw / f"r{corp}.zip", note(("합 계", *GOODS[1:])))
        rows = [{"corp": corp, "rcept": f"r{corp}"} for corp in corps]
        (folder / f"{name}.json").write_text(json.dumps(rows), encoding="utf-8")
    counts = ["--train-count", "8", "2", "--eval-count", "4", "0"]
    files = ["--train", str(folder / "train.json"), "--eval", str(folder / "eval.json")]
    return [*files, "--raw", str(raw), "--out", str(folder / "out"), *counts]


def test_companies_and_kinds_are_split(tmp_path: Path) -> None:
    assert main(corpus(tmp_path)) == 0
    train = load_mapping(tmp_path / "out" / "train.jsonl")
    evaluation = load_mapping(tmp_path / "out" / "eval.jsonl")
    assert {p.corp_code for p in train} == {"1", "2", "3"}
    assert {p.corp_code for p in evaluation} == {"4", "5"}
    assert {p.kind for p in train} == {Kind.AUDITED, Kind.NOTE}
    service = load_mapping(tmp_path / "out" / "eval-note-service.jsonl")
    assert {p.corp_code for p in service} == {"4", "5"}
    assert {p.kind for p in service} == {Kind.NOTE}
    assert len({p.id for p in (*train, *evaluation)}) == len(train) + len(evaluation)


def test_the_code_leaves_few_candidates(tmp_path: Path) -> None:
    pair = find_pairs(filing(tmp_path / "a.zip"))[0]
    rng = Random(0)  # noqa: S311
    alone = pair.narrowed(0, rng)
    assert [c.name for c in alone.question(with_match=True).candidates] == ["재고자산"]
    # 짝을 빼면 다른 줄 하나만 남는다. 바로 위 줄은 그 표에 실제로 있는 줄이다.
    (other,) = pair.narrowed(1, rng).question(with_match=False).candidates
    assert other.name in {row[1] for row in ROWS[3:]}


def test_rows_the_code_could_not_link_come_first(tmp_path: Path) -> None:
    """서비스에서 후보가 되는 줄이다."""
    path = tmp_path / "a.zip"
    others = [(name, "", now, prior) for _, name, now, prior in ROWS]
    printed = [Tagged(name, "", (now, prior)) for name, _, now, prior in ROWS]
    left = ("보증금", "", "777,777", "666,666")
    build_filing(path, tagged("BS_S", *printed), separate=[audited("재무상태표", *others, left)])
    pair = find_pairs(path)[0]
    assert [pair.labels[i] for i in pair.left] == ["보증금"]
    found = [pair.narrowed(1, Random(seed)) for seed in range(20)]  # noqa: S311
    chosen = [p.question(with_match=False).candidates[0].name for p in found]
    assert chosen.count("보증금") > len(chosen) / 2


def test_the_same_question_from_another_year_is_used_once(tmp_path: Path) -> None:
    arguments = corpus(tmp_path)
    assert main(arguments) == 0
    before = load_mapping(tmp_path / "out" / "train.jsonl")
    filing(tmp_path / "document" / "old1.zip", *NOTE)
    rows = json.loads((tmp_path / "train.json").read_text(encoding="utf-8"))
    rows.append({"corp": "1", "rcept": "old1"})
    (tmp_path / "train.json").write_text(json.dumps(rows), encoding="utf-8")
    assert main(arguments) == 0
    assert len(load_mapping(tmp_path / "out" / "train.jsonl")) == len(before)


def test_easy_problems_do_not_fill_the_set(tmp_path: Path) -> None:
    assert main(corpus(tmp_path)) == 0
    train = [p for p in load_mapping(tmp_path / "out" / "train.jsonl") if p.match]
    train = [p for p in train if p.kind is Kind.AUDITED]
    easy = sum(closest(p.question) == p.match for p in train)
    assert 0 < easy < len(train) / 2


def test_a_company_in_both_lists_is_an_error(tmp_path: Path) -> None:
    arguments = corpus(tmp_path)
    (tmp_path / "eval.json").write_text('[{"corp": "1", "rcept": "r1"}]', encoding="utf-8")
    with pytest.raises(OverlapError):
        main(arguments)


def test_the_closest_name_is_the_code_only_answer(tmp_path: Path) -> None:
    pairs = {p.names[0]: p for p in find_pairs(filing(tmp_path / "a.zip"))}
    assert closest(pairs["유동재고자산"].question(with_match=True)) == "C01"
