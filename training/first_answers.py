"""평가에서 문제마다 받은 답 중 첫 답만 1,110문제 비교 모양으로 옮긴다.

    python -m training.first_answers 실행폴더 평가이름 결과.jsonl

평가이름이 eval-final이면 실행폴더의 eval-final(원인 추정), eval-final-mapping(처음 평가),
eval-final-service(서비스 모양 평가)를 읽는다. 한 줄은 {"set": "cause" | "first" | "svc",
"id", "content", "finish"}다. 비교는 답 상한 16,384토큰으로 잰다. 평가는 더 긴 상한으로 풀
수 있으므로, 16,384토큰 안에 끝나지 않은 답은 잘린 답(finish "length")으로 적는다. 같은
답이 이 상한에서는 거기서 잘렸을 것이기 때문이다.
"""

import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from training.durable import read_jsonl, write_atomic

LIMIT = 16384
SETS = {"": "cause", "-mapping": "first", "-service": "svc"}


def first(rows: Iterable[Mapping[str, Any]], kind: str) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        if row["k"] != 0:
            continue
        done = bool(row["finished"]) and row["tokens"] <= LIMIT
        out.append(
            {
                "set": kind,
                "id": row["id"],
                "content": row["content"] if done else "",
                "finish": "STOP" if done else "length",
            }
        )
    return out


def main(argv: Sequence[str] | None = None) -> int:
    runs, name, target = argv if argv is not None else sys.argv[1:]
    rows = [
        line
        for suffix, kind in SETS.items()
        for line in first(read_jsonl(Path(runs) / f"{name}{suffix}" / "answers.jsonl"), kind)
    ]
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    write_atomic(Path(target), "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    print(f"{target}: 답 {len(rows)}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
