import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from eval.synthetic.tables import Settled, code_answer, main, needs_judgement, settled
from tests.training.samples import MILLION, broken, clean, line
from tests.training.test_build import spec
from tests.xbrl_builder import build
from training.inject.calculation import is_decidable
from training.problem import Cause, Problem, load_problems
from worker.verifier.error_cause import UNPLACED

COUNT = 12


def _corpus(folder: Path) -> list[str]:
    raw = folder / "xbrl"
    raw.mkdir()
    corps = [f"{number:08d}" for number in range(COUNT)]
    for corp in corps:
        build(raw / f"r{corp}_11011.zip", spec())
    rows = [{"corp": corp, "rcept": f"r{corp}"} for corp in corps]
    (folder / "sample.json").write_text(json.dumps(rows), encoding="utf-8")
    (folder / "train.json").write_text(json.dumps({"train": rows[:2]}), encoding="utf-8")
    exclude = ["--exclude", str(folder / "train.json")]
    return ["--sample", str(folder / "sample.json"), "--raw", str(raw), *exclude]


def test_every_type_gets_the_same_number(tmp_path: Path) -> None:
    out = tmp_path / "out"
    assert main([*_corpus(tmp_path), "--out", str(out), "--each", "3"]) == 0
    clear = load_problems(out / "clear.jsonl")
    listed = [cause for cause in Cause if cause not in UNPLACED]
    assert Counter(p.cause for p in clear) == dict.fromkeys(listed, 3)
    assert all(is_decidable(p) for p in clear if p.cause is not Cause.NONE)
    unclear = load_problems(out / "unclear.jsonl")
    assert unclear
    assert all(needs_judgement(p) for p in unclear)
    ids = [p.id for p in (*clear, *unclear)]
    assert len(set(ids)) == len(ids)


def test_excluded_companies_are_not_used(tmp_path: Path) -> None:
    out = tmp_path / "out"
    main([*_corpus(tmp_path), "--out", str(out), "--each", "3"])
    corps = {p.corp_code for p in load_problems(out / "clear.jsonl")}
    assert not corps & {"00000000", "00000001"}
    listed = json.loads((out / "companies.json").read_text(encoding="utf-8"))
    assert corps <= {row["corp"] for row in listed}


def test_a_company_gives_only_a_few_problems(tmp_path: Path) -> None:
    out = tmp_path / "out"
    main([*_corpus(tmp_path), "--out", str(out), "--each", "3"])
    counts = Counter(p.corp_code for p in load_problems(out / "clear.jsonl"))
    assert max(counts.values()) <= 5


def test_too_few_companies_is_reported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([*_corpus(tmp_path), "--out", str(tmp_path / "out"), "--each", "50"]) == 1
    assert "모자람" in capsys.readouterr().out


def _ambiguous() -> Problem:
    """재고와 비품이 모두 전기와 같아 어느 쪽이 전기 값을 옮긴 것인지 코드가 고르지 못한다."""
    lines = (*broken().lines, line("비품", 5, 5, 4), line("미지급", 5, 6, 4, weight=-1))
    return broken().model_copy(update={"lines": lines})


def test_code_narrows_to_the_best_supported_explanations() -> None:
    assert code_answer(broken()) == 1.0
    assert code_answer(clean()) == 1.0
    assert code_answer(_ambiguous()) == 0.5
    wrong = _ambiguous().model_copy(update={"row": "R01"})
    assert code_answer(wrong) == 0.0


def _unlisted() -> Problem:
    """바꾼 행은 매출채권이지만 표는 다른 설명과 우연히 맞는다."""
    update = {"cause": Cause.UNLISTED, "row": None, "partner": None}
    return broken().model_copy(update={**update, "changed": "R01"})


def test_code_misses_a_cause_that_is_not_listed_when_another_fits_by_chance() -> None:
    assert code_answer(_unlisted()) == 0.0
    assert needs_judgement(_unlisted())
    # 맞는 설명이 하나도 없으면 코드도 목록에 없다고 답할 수 있다.
    lines = (line("합계", 9999, 1101), *clean().lines[1:])
    unexplained = _unlisted().model_copy(update={"lines": lines})
    assert code_answer(unexplained) == 1.0
    assert not needs_judgement(unexplained)


def test_judgement_is_needed_only_when_the_truth_is_one_of_several() -> None:
    assert needs_judgement(_ambiguous())
    assert not needs_judgement(broken())
    # 정답이 표의 값과 모순되면 누구도 맞힐 수 없다.
    assert not needs_judgement(_ambiguous().model_copy(update={"row": "R01"}))


def test_code_settles_only_what_a_stale_total_cannot_explain() -> None:
    def shown(*values: int) -> Problem:
        lines = tuple(
            item.model_copy(update={"shown": Decimal(value * MILLION), "decimals": -3})
            for item, value in zip(clean().lines, values, strict=True)
        )
        return clean().model_copy(update={"lines": lines})

    assert settled(shown(1204, 862_000, 415, 73)) is Settled.CODE
    # 전기와 같다는 것만으로는 합계를 그대로 뒀을 가능성을 물리치지 못한다.
    assert settled(shown(1204, 862, 377, 73)) is Settled.UNSURE
    assert settled(shown(1204, 862_000, 145, 73)) is Settled.MODEL
    assert settled(shown(1204, 862, 390, 73)) is Settled.NOTHING
