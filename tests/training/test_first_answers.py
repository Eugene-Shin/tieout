"""평가 답을 1,110문제 비교 모양으로 옮기기."""

import json
from pathlib import Path

from training.first_answers import first, main


def row(id_: str, k: int, tokens: int, finished: bool = True) -> dict[str, object]:
    return {"id": id_, "k": k, "tokens": tokens, "finished": finished, "content": f"{id_}-{k}"}


def test_only_the_first_answer_is_kept_and_long_ones_count_as_cut() -> None:
    rows = [row("A", 0, 900), row("A", 1, 800), row("B", 0, 16385), row("C", 0, 16384, False)]
    assert first(rows, "svc") == [
        {"set": "svc", "id": "A", "content": "A-0", "finish": "STOP"},
        {"set": "svc", "id": "B", "content": "", "finish": "length"},
        {"set": "svc", "id": "C", "content": "", "finish": "length"},
    ]


def test_the_three_evaluations_go_into_one_file(tmp_path: Path) -> None:
    for folder, id_ in (
        ("eval-final", "c"),
        ("eval-final-mapping", "m"),
        ("eval-final-service", "s"),
    ):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "answers.jsonl").write_text(json.dumps(row(id_, 0, 10)) + "\n")
    target = tmp_path / "after.jsonl"
    assert main([str(tmp_path), "eval-final", str(target)]) == 0
    lines = [json.loads(line) for line in target.read_text().splitlines()]
    assert [(line["set"], line["id"]) for line in lines] == [
        ("cause", "c"),
        ("first", "m"),
        ("svc", "s"),
    ]
