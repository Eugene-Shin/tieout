import json
from collections import Counter
from pathlib import Path

import pytest

from tests.xbrl_builder import CONSOLIDATED, SEPARATE, FactSpec, RelationSpec, ReportSpec, build
from training.datasets.build import ERRORS, TooFewCompaniesError, clean_tables, main
from training.datasets.difficulty import keep_learnable
from training.problem import Cause, load_problems
from worker.parsing.xbrl import load_report

NAMES = ("Assets", "Cash", "Inventory", "Land")
NOW, PRIOR, OTHER = (1204, 862, 415, 73), (1101, 791, 377, 67), (903, 640, 318, 55)


def spec(now: tuple[int, ...] = NOW, decimals: str = "-6") -> ReportSpec:
    def facts(values: tuple[int, ...], period: str, member: str = CONSOLIDATED) -> list[FactSpec]:
        return [
            FactSpec(
                f"ifrs-full_{n}",
                str(v * 1_000_000),
                period=period,
                member=member,
                decimals=decimals,
            )
            for n, v in zip(NAMES, values, strict=True)
        ]

    weights = {"ifrs-full_Cash": "1", "ifrs-full_Inventory": "1", "ifrs-full_Land": "-1"}
    return ReportSpec(
        facts=[
            *facts(now, "2025-12-31"),
            *facts(PRIOR, "2024-12-31"),
            *facts(OTHER, "2025-12-31", SEPARATE),
        ],
        relations=[RelationSpec("ifrs-full_Assets", weights)],
        labels={f"ifrs-full_{n}": n for n in NAMES},
    )


def test_a_table_holds_the_latest_period_with_its_comparisons(tmp_path: Path) -> None:
    report = load_report(build(tmp_path / "a.zip", spec()))
    (table,) = clean_tables(report, "00000001", "1")
    assert [int(line.shown) // 1_000_000 for line in table.lines] == list(NOW)
    assert [int(line.prior or 0) // 1_000_000 for line in table.lines] == list(PRIOR)
    assert [int(line.other_scope or 0) // 1_000_000 for line in table.lines] == list(OTHER)
    assert table.end.isoformat() == "2025-12-31"
    assert table.cause is Cause.NONE


def test_a_report_with_any_mismatch_is_not_used(tmp_path: Path) -> None:
    report = load_report(build(tmp_path / "a.zip", spec((1204, 862, 425, 73))))
    assert clean_tables(report, "00000001", "1") == ()


def corpus(folder: Path, count: int, decimals: str = "-6") -> list[str]:
    raw = folder / "xbrl"
    raw.mkdir()
    corps = [f"{number:08d}" for number in range(count)]
    for corp in corps:
        build(raw / f"r{corp}_11011.zip", spec(decimals=decimals))
    sample = [{"corp": corp, "rcept": f"r{corp}"} for corp in corps]
    (folder / "sample.json").write_text(json.dumps(sample), encoding="utf-8")
    return ["--sample", str(folder / "sample.json"), "--raw", str(raw), "--out", str(folder)]


def test_companies_are_split_and_excluded(tmp_path: Path) -> None:
    arguments = corpus(tmp_path, 7)
    held_out = tmp_path / "held-out.json"
    held_out.write_text(json.dumps([{"corp": "00000003"}]), encoding="utf-8")
    counts = ["--train-companies", "4", "--eval-companies", "2", "--exclude", str(held_out)]
    assert main([*arguments, *counts]) == 0
    train = {p.corp_code for p in load_problems(tmp_path / "train.jsonl")}
    evaluation = {p.corp_code for p in load_problems(tmp_path / "eval.jsonl")}
    assert (len(train), len(evaluation)) == (4, 2)
    assert not train & evaluation
    assert "00000003" not in train | evaluation
    companies = json.loads((tmp_path / "companies.json").read_text(encoding="utf-8"))
    assert {row["corp"] for row in companies["train"]} == train


def test_too_few_companies_is_an_error(tmp_path: Path) -> None:
    arguments = corpus(tmp_path, 2)
    with pytest.raises(TooFewCompaniesError):
        main([*arguments, "--train-companies", "4", "--eval-companies", "2"])


def test_only_problems_with_mixed_results_are_kept(tmp_path: Path) -> None:
    arguments = corpus(tmp_path, 3)
    main([*arguments, "--train-companies", "2", "--eval-companies", "1"])
    first, second, third, *_ = load_problems(tmp_path / "train.jsonl")
    rollouts = [
        *({"id": first.id, "solved": True} for _ in range(8)),
        *({"id": second.id, "solved": n < 3} for n in range(8)),
        *({"id": third.id, "solved": False} for _ in range(8)),
    ]
    assert keep_learnable([first, second, third], rollouts) == [second]


def test_a_problem_without_eight_rollouts_is_an_error(tmp_path: Path) -> None:
    arguments = corpus(tmp_path, 3)
    main([*arguments, "--train-companies", "2", "--eval-companies", "1"])
    problem = load_problems(tmp_path / "train.jsonl")[0]
    with pytest.raises(ValueError, match="8"):
        keep_learnable([problem], [{"id": problem.id, "solved": True}])


def test_training_follows_the_shares_while_evaluation_stays_even(tmp_path: Path) -> None:
    arguments = corpus(tmp_path, 9)
    shares = tmp_path / "shares.json"
    shares.write_text(json.dumps({"단위 착오": 3, "전기 수치 복사": 1}), encoding="utf-8")
    counts = ["--train-companies", "0", "--eval-companies", "1", "--at-least", "2"]
    recipe = ["--normals", "1", "--errors", str(len(ERRORS)), "--shares", str(shares)]
    assert main([*arguments, *counts, *recipe]) == 0
    train = Counter(p.cause for p in load_problems(tmp_path / "train.jsonl"))
    evaluation = Counter(p.cause for p in load_problems(tmp_path / "eval.jsonl"))
    assert train == {Cause.NONE: 8, Cause.UNIT: 60, Cause.PRIOR: 20}
    assert evaluation == dict.fromkeys((Cause.NONE, *ERRORS), 1)


def test_two_errors_are_built_from_their_share(tmp_path: Path) -> None:
    # 오류 둘은 원·천 원 단위 표에서만 만든다.
    arguments = corpus(tmp_path, 9, decimals="-3")
    shares = tmp_path / "shares.json"
    shares.write_text(json.dumps({"오류 둘": 1}), encoding="utf-8")
    counts = ["--train-companies", "0", "--eval-companies", "1", "--at-least", "1"]
    recipe = ["--normals", "0", "--errors", "4", "--shares", str(shares)]
    assert main([*arguments, *counts, *recipe]) == 0
    train = load_problems(tmp_path / "train.jsonl")
    assert train
    assert all(p.second is not None and p.rows for p in train)


def test_a_company_with_too_few_problems_is_dropped(tmp_path: Path) -> None:
    arguments = corpus(tmp_path, 3)
    counts = ["--train-companies", "1", "--eval-companies", "1", "--normals", "2"]
    with pytest.raises(TooFewCompaniesError):  # 표가 하나뿐이라 정상 문제도 하나만 나온다.
        main([*arguments, *counts])


def test_earlier_years_of_training_companies_are_added(tmp_path: Path) -> None:
    arguments = corpus(tmp_path, 4)
    raw = tmp_path / "xbrl"
    corps = [f"{number:08d}" for number in range(4)]
    for corp in corps:
        build(raw / f"e{corp}_11011.zip", spec())
    earlier = [{"corp": corp, "rcept": f"e{corp}", "year": 2025} for corp in corps]
    (tmp_path / "earlier.json").write_text(json.dumps(earlier), encoding="utf-8")
    counts = ["--train-companies", "2", "--eval-companies", "2"]
    assert main([*arguments, *counts, "--earlier", str(tmp_path / "earlier.json")]) == 0
    train = load_problems(tmp_path / "train.jsonl")
    evaluation = load_problems(tmp_path / "eval.jsonl")
    # 평가 회사의 다른 해는 쓰지 않는다. 학습 회사는 해마다 문제를 더 만든다.
    assert {p.rcept_no for p in evaluation} == {f"r{p.corp_code}" for p in evaluation}
    assert Counter(p.rcept_no[0] for p in train) == {"r": 8, "e": 8}
    assert len({p.id for p in train}) == len(train)
    assert not {p.corp_code for p in train} & {p.corp_code for p in evaluation}
    companies = json.loads((tmp_path / "companies.json").read_text(encoding="utf-8"))
    assert {row["rcept"][0] for row in companies["train"]} == {"r", "e"}
