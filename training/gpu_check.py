"""긴 단계 전에 실제 GPU에서 본 학습과 같은 코드로 GRPO 두 단계를 짧게 돌린다.

vLLM 올리기, 짧은 답 생성, LoRA 붙이기, GPU 비우기, 학습 한 걸음과 저장을 한 번에 본다.
두 단계를 도는 것은 vLLM을 두 번 올려 첫 번째(디스크 캐시 없음)와 두 번째 시간을 따로 재기
위해서다. vLLM은 본 학습의 가장 긴 길이로 띄워 KV 캐시가 충분한지도 본다(local-check.yaml).

방식을 차례로 시도해 처음 되는 것을 폴더/mode에 쓴다(training/rollout.py MODES). 모두 안 되면
학습 모델 없이 vLLM만 띄워 답을 만들어 본다. 그것만 되면 종료 코드 3으로 알려, 답 모으기
단계(sample-pilot)는 진행하고 GRPO는 하지 않게 한다.

python -m training.gpu_check 폴더 --sample 문제파일 설정파일...
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from training.courtesy import YIELD_CODE
from training.rollout import MODE, MODES
from training.sample import read_rows

NAMES = {
    "sleep": "재우기",
    "process": "별도 프로세스",
    "process-eager": "별도 프로세스, CUDA 그래프 없이",
    "process-offload": "별도 프로세스, 생성 중 학습 모델을 일반 메모리로",
    "sample": "vLLM만(학습 모델 없이)",
}
# 26B 학습 모델을 올리는 데만 몇 분 걸린다. 이보다 길면 멈춘 것으로 본다.
LIMIT_SECONDS = 3600
# GRPO는 안 되고 vLLM만 되는 경우.
SAMPLE_ONLY = 3
MEMORY_LINE = re.compile(r"vLLM 메모리: (\{.*\})")


def run(command: list[str], env: dict[str, str], log: Path, limit: float) -> int | None:
    """출력을 화면과 파일에 함께 남긴다. 출력 없이 멈춰도 시간을 넘기면 끝내고 None."""
    with log.open("w", encoding="utf-8") as file:
        process = subprocess.Popen(  # noqa: S603
            command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )

        def copy() -> None:
            for line in process.stdout or []:
                sys.stdout.write(line)
                file.write(line)

        copier = threading.Thread(target=copy)
        copier.start()
        try:
            return process.wait(limit)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            return None
        finally:
            copier.join()
            sys.stdout.flush()


def reason(log: Path) -> str:
    """실패 이유: 기록의 마지막 오류 줄."""
    lines = log.read_text(encoding="utf-8").splitlines() if log.is_file() else []
    errors = [line.strip() for line in lines if re.search(r"(Error|Exception)\b.*:", line)]
    return errors[-1][:300] if errors else (lines[-1].strip()[:300] if lines else "")


def memory(log: Path) -> list[dict[str, Any]]:
    text = log.read_text(encoding="utf-8") if log.is_file() else ""
    return [json.loads(match) for match in MEMORY_LINE.findall(text)]


def check(mode: str, folder: Path, command: list[str], done: Path) -> dict[str, Any]:
    run_dir = folder / mode
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True)
    print(f"=== vLLM {NAMES[mode]} 방식 점검", flush=True)
    begin = time.perf_counter()
    env = {**os.environ, MODE: "process" if mode == "sample" else mode}
    log = folder / f"{mode}.log"
    command = [part.replace("{run}", str(run_dir)) for part in command]
    code = run(command, env, log, LIMIT_SECONDS)
    result: dict[str, Any] = {
        "mode": mode,
        "ok": code == 0 and (run_dir / done).exists(),
        "exit_code": code,
        "seconds": round(time.perf_counter() - begin, 1),
        "memory": memory(log),
    }
    if not result["ok"]:
        result["reason"] = "시간 초과" if code is None else reason(log)
    load = run_dir / "load.json"
    if load.is_file():
        result.update(json.loads(load.read_text(encoding="utf-8")))
    timing = run_dir / "timing.jsonl"
    result["steps"] = read_rows(timing) if timing.is_file() else []
    metrics = run_dir / "metrics.jsonl"
    key = "sampling/logp_difference/mean"
    rows = read_rows(metrics) if metrics.is_file() else []
    result["logp_difference"] = [row[key] for row in rows if key in row]
    return result


def describe(result: dict[str, Any]) -> str:
    name = NAMES[result["mode"]]
    if not result["ok"]:
        failed = f"{name} 방식: 실패(코드 {result['exit_code']}, {result['seconds']}초)"
        return f"{failed}: {result.get('reason', '')}"
    parts = [f"{name} 방식: 성공"]
    if "model_load_seconds" in result:
        parts.append(f"학습 모델 올리기 {result['model_load_seconds']}초")
    for index, step in enumerate(result["steps"], 1):
        parts.append(
            f"{index}단계 vLLM 올리기 {step['wake_seconds']}초"
            f"(올리기 전 빈 메모리 {step.get('free_gb_before', '?')}GB), "
            f"내리고 GPU 비우기 {step['sleep_seconds']}초(빈 메모리 {step['free_gb']}GB), "
            f"학습 {step['update_seconds']}초, 최대 {step['peak_gb']}GB"
        )
    if result["memory"]:
        cache = result["memory"][-1]
        parts.append(
            f"vLLM 비율 {cache.get('utilization')}, KV 캐시 {cache.get('kv_tokens', '?')}토큰"
            f"(가장 긴 답 {cache.get('longest_at_once', '?')}개 동시)"
        )
    if result.get("logp_difference"):
        values = ", ".join(f"{value:.3f}" for value in result["logp_difference"])
        parts.append(f"생성·학습 모델 로그 확률 차이 평균 {values}")
    return ", ".join(parts)


def on_wsl(version: Path = Path("/proc/version")) -> bool:
    return version.is_file() and "microsoft" in version.read_text(encoding="utf-8").lower()


def modes(wsl: bool) -> tuple[str, ...]:
    """WSL에서는 점검에서 되었던 process-offload를 먼저 쓰고, 재우기는 시도하지 않는다
    (cuMemSetAccess 오류). 다른 리눅스(빌린 GPU)에서는 교체가 빠른 재우기부터 시도한다."""
    if not wsl:
        return MODES
    first = "process-offload"
    return (first, *(mode for mode in MODES if mode not in {first, "sleep"}))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--sample", type=Path, required=True, help="vLLM만 점검할 때 풀 문제")
    parser.add_argument("configs", nargs="+")
    args = parser.parse_args(argv)
    folder: Path = args.folder
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "mode").unlink(missing_ok=True)
    python = [sys.executable, "-m"]
    results = []
    for mode in modes(on_wsl()):
        override = folder / f"{mode}.yaml"
        override.write_text(f"output_dir: {folder / mode}\n", encoding="utf-8")
        command = [*python, "training.grpo", "train", *args.configs, str(override)]
        results.append(check(mode, folder, command, Path("adapter")))
        print(describe(results[-1]), flush=True)
        if results[-1]["exit_code"] == YIELD_CODE:
            # 다른 작업에 GPU를 양보했다. run.sh가 GPU가 빈 뒤 점검을 처음부터 다시 한다.
            return YIELD_CODE
        if results[-1]["ok"]:
            break
    code = 0
    if not results[-1]["ok"]:
        sample = [*python, "training.sample", str(args.sample), "{run}"]
        sample += ["--limit", "1", "--answers", "2", "--max-tokens", "64"]
        results.append(check("sample", folder, sample, Path("summary.json")))
        print(describe(results[-1]), flush=True)
        if results[-1]["exit_code"] == YIELD_CODE:
            return YIELD_CODE
        code = SAMPLE_ONLY if results[-1]["ok"] else 1
    if code != 1:
        chosen = results[-1]["mode"]
        (folder / "mode").write_text("process" if chosen == "sample" else chosen, encoding="utf-8")
    text = json.dumps(results, ensure_ascii=False, indent=1)
    (folder / "summary.json").write_text(text, encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())
