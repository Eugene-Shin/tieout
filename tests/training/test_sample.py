"""답 만들기와 채점, 요약. vLLM은 가짜 생성기로 바꾼다."""

import json
from importlib.util import find_spec
from pathlib import Path
from typing import Any

import pytest

from tests.training.samples import broken, clean
from tests.training.test_mapping_reward import answer as mapped
from tests.training.test_mapping_reward import problem as mapping
from training.problem import Problem, save_problems
from training.roles import Role, Task, is_example
from training.sample import record, repeating, summarize

ANSWER = {
    "has_error": True,
    "row": "R03",
    "cause": "전기 수치 복사",
    "recalculated": "1166000000",
    "evidence": ["R03"],
    "explanation": "재고 당기 값이 전기와 같다.",
}


def answer(**changes: object) -> str:
    return json.dumps(ANSWER | changes, ensure_ascii=False)


def task(problem: Problem) -> Task:
    return Task(
        Role.CAUSE, problem.id, problem.corp_code, problem.messages(), problem.model_dump_json()
    )


def test_a_full_score_with_the_right_cause_is_an_example() -> None:
    row = record(task(broken()), 0, answer(), [1, 2, 3], finished=True)
    assert (row["reward"], row["role"], row["group"]) == (1.0, "원인 추정", "전기 수치 복사")
    assert is_example(row)


@pytest.mark.parametrize(
    ("content", "finished"),
    [(answer(), False), (answer(cause="단위 착오"), True), (answer(row="R02"), True)],
)
def test_a_cut_or_partly_wrong_answer_is_not_an_example(content: str, finished: bool) -> None:
    assert not is_example(record(task(broken()), 0, content, [1, 2], finished))


def test_a_normal_table_has_the_same_best_score() -> None:
    content = answer(has_error=False, row=None, cause="오류 없음", recalculated="1204000000")
    row = record(task(clean()), 0, content, [1], finished=True)
    assert row["reward"] == 1.0
    assert is_example(row)


def test_the_summary_counts_cuts_by_length_and_solved_answers() -> None:
    rows = [
        record(task(broken()), 0, answer(), [0] * 5000, finished=True),
        record(task(broken()), 1, "", [0] * 16384, finished=False),
    ]
    summary = summarize([task(broken())], rows)
    assert summary["answers"] == 2
    assert summary["solved"] == 0.5
    assert summary["cut_at"]["4096"] == 1.0
    assert summary["cut_at"]["8192"] == 0.5
    assert summary["solved_count"] == {"1": 1}
    assert summary["examples"] == 1
    assert summary["finished_by_group"] == {"전기 수치 복사": 0.5}
    assert summary["examples_by_group"] == {"전기 수치 복사": 1}


def test_a_loop_at_the_end_is_told_apart_from_a_long_solution() -> None:
    long_solution = list(range(20000))
    loop = list(range(3000)) + [7, 8, 9, 10, 11] * 4000
    assert not repeating(long_solution)
    assert repeating(loop)
    assert not repeating([])


def test_unfinished_answers_are_split_into_loops_and_cut_solutions() -> None:
    loop = list(range(1000)) + [1, 2, 3] * 5000
    rows = [
        record(task(broken()), 0, answer(), [0] * 5000, finished=True),
        record(task(broken()), 1, "", loop, finished=False),
        record(task(clean()), 0, "", list(range(16384)), finished=False),
    ]
    summary = summarize([task(broken()), task(clean())], rows)
    assert summary["unfinished"] == {
        "answers": 2,
        "repeating": 1,
        "normal": 1,
        "by_group": {
            "오류 없음": {"answers": 1, "repeating": 0},
            "전기 수치 복사": {"answers": 1, "repeating": 1},
        },
    }


def test_the_summary_counts_each_kind_of_mapping_apart() -> None:
    problem = mapping("C02")
    one = Task(
        Role.MAPPING, problem.id, problem.corp_code, problem.messages(), problem.model_dump_json()
    )
    rows = [record(one, 0, mapped("C02"), [1], finished=True)]
    rows.append(record(one, 1, mapped("C01"), [1], finished=True))
    summary = summarize([one], rows)
    assert summary["solved_by_group"] == {"감사보고서": 0.5}
    assert summary["false_alarm"] == 0


def test_the_summary_counts_none_chosen_where_a_match_exists() -> None:
    """짝이 있는 문제에서 "해당 없음"을 고른 비율. 짝 없는 문제는 세지 않는다."""
    has = mapping("C02")
    none = mapping(None).model_copy(update={"id": "2"})
    tasks = [
        Task(Role.MAPPING, p.id, p.corp_code, p.messages(), p.model_dump_json())
        for p in (has, none)
    ]
    rows = [
        record(tasks[0], 0, mapped(None), [1], finished=True),
        record(tasks[0], 1, mapped("C02"), [1], finished=True),
        record(tasks[0], 2, mapped("C02"), [1], finished=True),
        record(tasks[0], 3, mapped("C02"), [1], finished=True),
        record(tasks[1], 0, mapped(None), [1], finished=True),
    ]
    assert summarize(tasks, rows)["missed_share"] == 0.25
    assert "missed_share" not in summarize(
        [task(broken())], [record(task(broken()), 0, answer(), [1], finished=True)]
    )


def test_an_old_record_without_a_group_is_counted_by_its_cause() -> None:
    row = record(task(broken()), 0, answer(), [1], finished=True)
    del row["group"]
    assert summarize([task(broken())], [row])["finished_by_group"] == {"전기 수치 복사": 1.0}


needs_trl = pytest.mark.skipif(find_spec("trl") is None, reason="학습 도구가 없다")


@needs_trl
def test_answers_are_saved_and_a_rerun_skips_them(
    tiny: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from training import rollout, sample
    from training.grpo import read_tokenizer

    tokenizer = read_tokenizer(str(tiny))
    reply = tokenizer.encode(f"<|channel>thought\n짧게<channel|>{answer()}<turn|>")
    calls: list[int] = []
    slept: list[bool] = []

    def start(*_: object, **__: object) -> Any:  # noqa: ANN401
        def generate(prompts: list[list[int]], n: int, *_: object) -> Any:  # noqa: ANN401
            calls.append(len(prompts))
            return [[(reply, [])] * n for _ in prompts]

        return generate, lambda: slept.append(True), lambda: None

    monkeypatch.setattr(rollout, "start_vllm", start)
    monkeypatch.setattr(sample, "MODEL", str(tiny))
    save_problems(tmp_path / "p.jsonl", [broken(), clean()])
    out = tmp_path / "out"
    assert sample.main([str(tmp_path / "p.jsonl"), str(out), "--answers", "2"]) == 0
    assert sample.main([str(tmp_path / "p.jsonl"), str(out), "--answers", "2"]) == 0
    assert calls == [2]
    # 다 풀면 vLLM을 내린다(프로세스 방식이면 GPU를 비운다).
    assert slept == [True]
    rows = [json.loads(line) for line in (out / "answers.jsonl").read_text().splitlines()]
    assert [(row["id"], row["finished"]) for row in rows] == [("P2", True)] * 2 + [("P1", True)] * 2
    assert [row["solved"] for row in rows] == [True, True, False, False]
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["examples"] == 2


@needs_trl
def test_sampling_yields_the_gpu_and_keeps_what_it_solved(
    tiny: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from training import rollout, sample
    from training.courtesy import YIELD_CODE
    from training.grpo import read_tokenizer

    tokenizer = read_tokenizer(str(tiny))
    reply = tokenizer.encode(f"<|channel>thought\n짧게<channel|>{answer()}<turn|>")
    slept: list[bool] = []

    def start(*_: object, **__: object) -> Any:  # noqa: ANN401
        def generate(prompts: list[list[int]], n: int, *_: object) -> Any:  # noqa: ANN401
            return [[(reply, [])] * n for _ in prompts]

        return generate, lambda: slept.append(True), lambda: None

    monkeypatch.setattr(rollout, "start_vllm", start)
    monkeypatch.setattr(sample, "MODEL", str(tiny))
    monkeypatch.setattr(sample, "CHUNK_ANSWERS", 2)
    pause = tmp_path / "PAUSE"
    pause.touch()
    monkeypatch.setenv("TIEOUT_PAUSE_FILE", str(pause))
    save_problems(tmp_path / "p.jsonl", [broken(), clean()])
    out = tmp_path / "out"
    args = [str(tmp_path / "p.jsonl"), str(out), "--answers", "2"]
    assert sample.main(args) == YIELD_CODE
    assert slept == [True]
    assert len((out / "answers.jsonl").read_text().splitlines()) == 2
    pause.unlink()
    # 전원이 꺼져 한 문제의 답이 하나만, 끝 줄은 반만 남았다.
    saved = (out / "answers.jsonl").read_text().splitlines()
    (out / "answers.jsonl").write_text(saved[0] + "\n" + saved[1][:20])
    assert sample.main(args) == 0
    rows = [json.loads(line) for line in (out / "answers.jsonl").read_text().splitlines()]
    assert len(rows) == 4
    assert sorted(row["id"] for row in rows) == sorted(
        [broken().id, broken().id, clean().id, clean().id]
    )


@needs_trl
def test_sampling_stops_in_time_and_leaves_the_rest_unsolved(
    tiny: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--until 시각까지 끝낼 수 없는 묶음은 시작하지 않고, 푼 데까지로 정상 종료한다."""
    from training import rollout, sample
    from training.grpo import read_tokenizer

    tokenizer = read_tokenizer(str(tiny))
    reply = tokenizer.encode(f"<|channel>thought\n짧게<channel|>{answer()}<turn|>")

    def start(*_: object, **__: object) -> Any:  # noqa: ANN401
        def generate(prompts: list[list[int]], n: int, *_: object) -> Any:  # noqa: ANN401
            return [[(reply, [])] * n for _ in prompts]

        return generate, lambda: None, lambda: None

    monkeypatch.setattr(rollout, "start_vllm", start)
    monkeypatch.setattr(sample, "MODEL", str(tiny))
    monkeypatch.setattr(sample, "CHUNK_ANSWERS", 2)
    save_problems(tmp_path / "p.jsonl", [broken(), clean()])
    out = tmp_path / "out"
    args = [
        str(tmp_path / "p.jsonl"),
        str(out),
        "--answers",
        "2",
        "--until",
        "2000-01-01T00:00+09:00",
    ]
    assert sample.main(args) == 0
    assert len((out / "answers.jsonl").read_text().splitlines()) == 2
    assert (out / "summary.json").is_file()


def test_a_chunk_holds_the_same_number_of_answers_however_many_per_problem() -> None:
    from training import sample

    assert sample.CHUNK_ANSWERS // 8 == 32
    assert sample.CHUNK_ANSWERS // 2 == 128


@pytest.mark.parametrize(
    "role",
    [["--role", "항목 매핑"], ["--role", "항목", "매핑"], []],
    ids=["quoted", "split", "none"],
)
def test_the_role_is_read_even_when_its_words_come_apart(role: list[str]) -> None:
    """run.sh는 인자 파일을 따옴표 없이 펼치므로 "항목 매핑"이 두 낱말로 들어올 수 있다."""
    from training.sample import parse_args

    args = parse_args(["p.jsonl", "out", *role, "--answers", "2", "--max-tokens", "16384"])
    assert args.role == (Role.MAPPING if role else Role.CAUSE)
    assert (args.answers, args.max_tokens) == (2, 16384)


def test_an_unknown_role_is_an_error() -> None:
    from training.sample import parse_args

    with pytest.raises(SystemExit) as stopped:
        parse_args(["p.jsonl", "out", "--role", "없는", "역할"])
    assert stopped.value.code == 2
