"""긴 단계 전에 실제 GPU에서 본 학습과 같은 코드로 GRPO 두 단계를 짧게 돌린다.

vLLM 올리기, 짧은 답 생성, LoRA 붙이기, GPU 비우기, 학습 한 걸음과 저장을 한 번에 본다.
두 단계를 도는 것은 vLLM을 두 번 올려 첫 번째(디스크 캐시 없음)와 두 번째 시간을 따로 재기
위해서다. 재우기 방식이 안 되면 프로세스 방식으로 넘어가고, 고른 방식을 폴더/mode에 쓴다.

python -m training.gpu_check 폴더 설정파일...
"""

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from training.rollout import MODE
from training.sample import read_rows

# 앞의 것이 되면 그것을 쓴다. 재우기 방식은 모델을 다시 올리지 않아 빠르다.
MODES = ("sleep", "process")
NAMES = {"sleep": "재우기", "process": "별도 프로세스"}
# 26B 학습 모델을 올리는 데만 몇 분 걸린다. 이보다 길면 멈춘 것으로 본다.
LIMIT_SECONDS = 3600


def check(mode: str, folder: Path, configs: Sequence[str]) -> dict[str, Any]:
    run = folder / mode
    shutil.rmtree(run, ignore_errors=True)
    run.mkdir(parents=True)
    override = run / "check.yaml"
    override.write_text(f"output_dir: {run}\n", encoding="utf-8")
    command = [sys.executable, "-m", "training.grpo", "train", *configs, str(override)]
    print(f"=== vLLM {NAMES[mode]} 방식 점검", flush=True)
    begin = time.perf_counter()
    try:
        code: int | None = subprocess.run(  # noqa: S603
            command, env={**os.environ, MODE: mode}, timeout=LIMIT_SECONDS, check=False
        ).returncode
    except subprocess.TimeoutExpired:
        code = None
    result: dict[str, Any] = {
        "mode": mode,
        "ok": code == 0 and (run / "adapter").is_dir(),
        "exit_code": code,
        "seconds": round(time.perf_counter() - begin, 1),
    }
    load = run / "load.json"
    if load.is_file():
        result.update(json.loads(load.read_text(encoding="utf-8")))
    timing = run / "timing.jsonl"
    result["steps"] = read_rows(timing) if timing.is_file() else []
    return result


def describe(result: dict[str, Any]) -> str:
    name = NAMES[result["mode"]]
    if not result["ok"]:
        return f"{name} 방식: 실패(코드 {result['exit_code']}, {result['seconds']}초)"
    parts = [f"{name} 방식: 성공"]
    if "vllm_start_seconds" in result:
        parts.append(f"vLLM 시작 {result['vllm_start_seconds']}초")
    if "model_load_seconds" in result:
        parts.append(f"학습 모델 올리기 {result['model_load_seconds']}초")
    for index, step in enumerate(result["steps"], 1):
        parts.append(
            f"{index}단계 vLLM 올리기 {step['wake_seconds']}초"
            f"(올리기 전 빈 메모리 {step.get('free_gb_before', '?')}GB), "
            f"내리고 GPU 비우기 {step['sleep_seconds']}초(빈 메모리 {step['free_gb']}GB), "
            f"학습 {step['update_seconds']}초, 최대 {step['peak_gb']}GB"
        )
    return ", ".join(parts)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    folder, configs = Path(args[0]), args[1:]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "mode").unlink(missing_ok=True)
    results = []
    for mode in MODES:
        result = check(mode, folder, configs)
        results.append(result)
        print(describe(result), flush=True)
        if result["ok"]:
            (folder / "mode").write_text(mode, encoding="utf-8")
            break
    text = json.dumps(results, ensure_ascii=False, indent=1)
    (folder / "summary.json").write_text(text, encoding="utf-8")
    return 0 if results[-1]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
