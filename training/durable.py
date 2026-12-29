"""전원이 갑자기 꺼져도 이어 할 수 있게 파일을 쓰고 읽는다.

- 고쳐 쓰는 파일(진행 시간, 최고점 기록)은 임시 파일에 다 쓴 뒤 이름을 바꾼다.
- 덧붙이는 기록(답, 단계 기록)은 끝 줄이 반만 써졌을 수 있어 읽을 때 그 줄을 버린다.
- 체크포인트는 저장 도중 꺼지면 폴더가 반만 남는다. 온전한 것 가운데 가장 늦은 것부터 잇고,
  반만 남은 폴더는 이름을 바꿔 다시 고르지 않게 한다.

표준 라이브러리만 쓴다.
"""

import json
import os
import shutil
from pathlib import Path
from typing import Any

# 저장을 다 마친 폴더에 남기는 표시.
COMPLETE = "COMPLETE"


def fsync_folder(folder: Path) -> None:
    descriptor = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_atomic(path: Path, text: str) -> None:
    """다 쓴 뒤에만 path가 바뀐다. 도중에 꺼지면 예전 내용이 그대로 남는다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    with temporary.open("w", encoding="utf-8") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temporary, path)
    fsync_folder(path.parent)


def append_lines(path: Path, lines: list[str]) -> None:
    """줄을 덧붙이고 디스크에 내린다."""
    with path.open("a", encoding="utf-8") as file:
        file.writelines(lines)
        file.flush()
        os.fsync(file.fileno())


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """줄마다 JSON. 끝 줄이 반만 써졌으면 버린다. 가운데 줄이 깨졌으면 알린다."""
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    rows = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            if number == len(lines):
                break
            raise ValueError(f"{path} {number}번째 줄이 깨졌습니다") from None
    return rows


def keep_complete(path: Path, per_problem: int) -> set[str]:
    """답을 per_problem개 모두 저장한 문제만 남기고 나머지 줄과 반만 쓴 끝 줄을 지운다.

    한 문제의 답은 한 번에 덧붙이지만, 도중에 꺼지면 일부만 남을 수 있다. 그런 문제는 처음부터
    다시 푼다. 남긴 문제의 번호를 돌려준다.
    """
    rows = read_jsonl(path)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["id"]] = counts.get(row["id"], 0) + 1
    done = {key for key, count in counts.items() if count >= per_problem}
    kept = [row for row in rows if row["id"] in done]
    if path.is_file() and (len(kept) != len(rows) or _has_broken_tail(path)):
        write_atomic(path, "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in kept))
    return done


def _has_broken_tail(path: Path) -> bool:
    text = path.read_text(encoding="utf-8", errors="replace")
    return bool(text) and not text.endswith("\n")


def checkpoint_ok(folder: Path) -> bool:
    """학습기가 저장을 끝낸 체크포인트인지. 단계 기록이 읽히고 빈 파일이 없어야 한다."""
    state = folder / "trainer_state.json"
    try:
        json.loads(state.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    files = [path for path in folder.rglob("*") if path.is_file()]
    weights = [path for path in files if path.suffix in {".safetensors", ".bin"}]
    return bool(weights) and all(path.stat().st_size > 0 for path in files)


def last_checkpoint(output_dir: Path) -> str | None:
    """온전한 체크포인트 가운데 가장 늦은 것. 반만 남은 것은 broken-으로 이름을 바꾼다."""
    if not output_dir.is_dir():
        return None
    found = []
    for path in output_dir.glob("checkpoint-*"):
        number = path.name.removeprefix("checkpoint-")
        if path.is_dir() and number.isdigit():
            found.append((int(number), path))
    for _, path in sorted(found, reverse=True):
        if checkpoint_ok(path):
            return str(path)
        print(f"{path.name}은 저장 도중 끊겨 건너뜁니다(broken-{path.name}).", flush=True)
        path.rename(path.with_name(f"broken-{path.name}"))
    return None


def replace_folder(target: Path, save: Any) -> None:  # noqa: ANN401
    """save(임시 폴더)로 다 쓴 뒤 target과 바꾼다. 도중에 꺼지면 recover_folder가 되돌린다."""
    temporary = target.with_name(f"{target.name}.tmp")
    old = target.with_name(f"{target.name}.old")
    shutil.rmtree(temporary, ignore_errors=True)
    save(temporary)
    for path in temporary.rglob("*"):
        if path.is_file():
            with path.open("rb") as file:
                os.fsync(file.fileno())
    (temporary / COMPLETE).touch()
    fsync_folder(temporary)
    if target.exists():
        target.rename(old)
    temporary.rename(target)
    fsync_folder(target.parent)
    shutil.rmtree(old, ignore_errors=True)


def recover_folder(target: Path) -> None:
    """replace_folder가 도중에 끊겼으면 다 쓴 쪽으로 되돌린다."""
    temporary = target.with_name(f"{target.name}.tmp")
    old = target.with_name(f"{target.name}.old")
    if not target.exists():
        if (temporary / COMPLETE).is_file():
            temporary.rename(target)
        elif old.exists():
            old.rename(target)
    shutil.rmtree(temporary, ignore_errors=True)
    if target.exists():
        shutil.rmtree(old, ignore_errors=True)
