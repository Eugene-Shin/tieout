"""시험 학습에서 잰 값으로 본 학습 설정을 정한다. 기준과 근거는 docs/main-training.md에 있다.

    python -m training.plan 결과폴더 [--out 결과폴더/plan]

단계 수는 데이터 양으로 정하고 시간에 맞춰 줄이지 않는다(유진, 12-28). 본 학습은 며칠에 나눠
멈췄다 이어 하며, 정기 평가에서 점수가 더 오르지 않으면 일찍 멈춘다. 시험에서 잰 속도는 예상
시간을 알리는 데만 쓴다. 정한 값은 plan 폴더에 설정 파일로 쓰고 이유를 plan.md에 남긴다.
"""

import argparse
import json
import math
import random
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from statistics import mean, median
from typing import Any

import yaml

from training.mapping import MappingProblem, load_mapping, save_mapping
from training.problem import Cause, Problem, load_problems, save_problems
from training.roles import Role
from training.sample import read_rows

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "data" / "training" / "main"
# 학습 문제에서 역할이 차지하는 비율(임시, 12-29). 매핑 문제 수가 정해지면 다시 맞춘다.
SHARES = {Role.MAPPING: 0.85, Role.CAUSE: 0.15}
# 끝까지 쓴 답이 이보다 적은 원인은 풀이 예시가 모자라 LONG_TOKENS까지 다시 푼다.
LONG_BELOW = 0.5
LONG_TOKENS = 32768

MIN_LENGTH = 4096
# 시험의 상한에서 끝나지 못한 답이 이보다 많으면 정상인 긴 답이 잘렸을 수 있다.
MAX_UNFINISHED = 0.02
# 이보다 많이 맞히는 원인은 GRPO 신호가 거의 없어 GRPO 문제에서 뺀다. 정상 문제는 늘 남긴다.
EASY = 0.95
# 풀이 예시가 이보다 적으면 SFT를 하지 않는다. 몇십 개로는 형식만 흔들린다.
MIN_EXAMPLES = 50
# 먼저 모든 문제를 이만큼 풀고, 모두 맞힌 문제만 MORE_ANSWERS개를 더 푼다.
# 답을 DROP_AFTER개 넘게 모은 문제 중 모두 맞힌 것만 GRPO에서 뺀다. 더 풀지 못한 문제는 남긴다.
SAMPLE_ANSWERS = 2
MORE_ANSWERS = 2
DROP_AFTER = 4
EVAL_ANSWERS = 4
SFT_EPOCHS = 2
# GRPO 한 단계의 문제 수(pilot.yaml: 응답 8개 × 문제 4개 = 32).
PROMPTS_PER_STEP = 4
GRPO_EPOCHS = 1
# 위 끝은 잘못된 설정으로 끝없이 도는 것만 막는다. 보통은 일찍 멈추기가 먼저 끝낸다.
MIN_STEPS, MAX_STEPS = 100, 1500
WARMUP = 0.05
EVAL_STEPS = 40
# 평가 점수가 최고점보다 MIN_DELTA 넘게 오르지 않은 평가가 PATIENCE번 이어지면 멈춘다.
# 평가 480개 답의 평균 보상은 표준오차가 약 0.06이라 그보다 작은 차이는 가리지 못한다.
PATIENCE = 4
MIN_DELTA = 0.03
# 짝 있는 매핑에서 "해당 없음" 비율이 첫 평가보다 이만큼 넘게 오른 평가를 최고점에서 뺀다.
# None이면 끄고 경고만 남긴다.
MISSED_RISE_LIMIT: float | None = None
# 학습 전 매핑 표본. 감사보고서와 주석에서 각각 이만큼 학습 문제를 뽑는다.
PROBE_PER_KIND = 100
# 첫 측정(transformers 생성)의 한 단계. 빠른 생성이 안 될 때 쓴다.
SLOW_STEP_SECONDS = 2050.0


@dataclass
class Plan:
    max_completion_length: int
    generator: str
    sft: bool
    sample_problems: int
    grpo_problems: int
    grpo_steps: int
    step_seconds: float
    dropped_causes: list[str]
    hours: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    # 한 단계 중 vLLM을 올리고 내리는 시간. 프로세스 방식이면 모델을 다시 올리는 시간이다.
    switch_seconds: float = 0.0
    # GPU 점검이 고른 vLLM 방식(sleep, process). 점검 전이면 빈 값.
    vllm_mode: str = ""
    # 본 학습을 시작하면 안 되는 이유. 있으면 run.sh가 계획 단계에서 멈춘다.
    stop: str = ""
    # 답 모으기 뒤 자동 진행 기준. bash run.sh auto 는 모두 넘을 때만 확인 없이 SFT로 간다.
    checks: list[str] = field(default_factory=list)
    auto_ok: bool = False


def _json(path: Path) -> Any:  # noqa: ANN401
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def answer_length(summary: Mapping[str, Any]) -> tuple[int, bool]:
    """끝까지 쓴 답이 모두 들어가는 길이. 가장 긴 답에 10%를 더해 1,024토큰 단위로 올린다.

    시험의 상한(16,384)에서 끝나지 못한 답이 많으면 그중에 정상인 긴 답이 섞였을 수 있어
    (16384보다 긴 값, False)를 돌려준다. 끝나지 못한 답은 같은 말을 되풀이하는 경우로 보고
    GRPO에서 손실에서 뺀다(mask_truncated_completions).
    """
    longest = summary["finished_tokens"]["max"]
    length = max(MIN_LENGTH, math.ceil(longest * 1.1 / 1024) * 1024)
    return length, summary["finished"] >= 1 - MAX_UNFINISHED


# 정상 풀이가 잘리면 다시 재 볼 상한.
LONGER = 32768
# 본 학습을 시작하지 않을 때 계획 단계가 끝나는 코드.
STOPPED = 4


def cut_solutions(summary: Mapping[str, Any]) -> str:
    """시험 상한에서 끝나지 못한 답 가운데 되풀이가 아닌 것이 많으면 경고를 돌려준다.

    상한을 끝까지 쓴 답의 최대 길이로 정하므로, 정상인 긴 풀이가 잘렸다면 본 학습에서도 계속
    잘린다. 나눈 기록이 없는 옛 요약은
    끝나지 못한 답 전부를 정상 풀이로 본다.
    """
    split = summary.get("unfinished")
    answers = summary["answers"]
    normal = split["normal"] if split else round((1 - summary["finished"]) * answers)
    share = normal / answers
    if share <= MAX_UNFINISHED:
        return ""
    groups = (split or {}).get("by_group", {})
    kinds = ", ".join(
        f"{group} {row['answers'] - row.get('repeating', 0)}개" for group, row in groups.items()
    )
    return (
        f"상한에서 끝나지 못한 답 가운데 되풀이가 아닌 것이 {normal}개({share:.1%})로 "
        f"{MAX_UNFINISHED:.0%}를 넘습니다{f'({kinds})' if kinds else ''}. 정상 풀이가 잘렸을 수 "
        f"있습니다. 끝난 답이 절반이 안 되는 원인은 {LONGER:,}토큰까지 다시 풉니다(sample-long)."
    )


def probe(mapping: Path, out: Path, per_kind: int = PROBE_PER_KIND) -> int:
    """학습 전 매핑 표본을 학습 문제에서 종류마다 같은 수로 뽑는다. 평가 문제는 쓰지 않는다."""
    problems = load_mapping(mapping / "train.jsonl")
    rng = random.Random(0)  # noqa: S311
    chosen = []
    for kind in sorted({p.kind for p in problems}):
        mine = [p for p in problems if p.kind == kind]
        chosen += rng.sample(mine, min(per_kind, len(mine)))
    save_mapping(out, chosen)
    return len(chosen)


def probe_reason(runs: Path) -> str | None:
    """학습 전 매핑 표본의 결과(sample-probe). 비율을 정하기 전에 본다."""
    summary = _json(runs / "sample-probe" / "summary.json")
    if not summary or not summary.get("answers"):
        return None
    kinds = ", ".join(
        f"{kind} {rate:.0%}" for kind, rate in summary.get("solved_by_group", {}).items()
    )
    missed = summary.get("missed_share")
    return (
        f"학습 전 매핑 표본 {summary['problems']}문제 × 답 4개: 정답 {summary['solved']:.0%}"
        f"({kinds}), 끝까지 쓴 답 {summary['finished']:.0%}, 답 길이 중앙값 "
        f"{summary.get('tokens', {}).get('p50', 0):,}토큰"
        + (f', 짝 있는 문제에서 "해당 없음" {missed:.0%}' if missed is not None else "")
        + "."
    )


def easy_causes(summary: Mapping[str, Any]) -> list[str]:
    # 시험 학습(옛 코드)의 요약은 solved_by_cause, 지금 코드는 solved_by_group에 적는다.
    rates = summary.get("solved_by_group", summary.get("solved_by_cause", {}))
    return [cause for cause, rate in rates.items() if cause != Cause.NONE and rate >= EASY]


def step_seconds(runs: Path) -> float | None:
    """빠른 생성으로 돈 시험 학습의 한 단계(생성과 학습). 첫 단계는 준비가 섞여 뺀다."""
    timing = runs / "pilot-grpo" / "timing.jsonl"
    if not (runs / "pilot-grpo" / "adapter").is_dir() or not timing.is_file():
        return None
    rows = read_rows(timing)
    steps = [row["generate_seconds"] + row["update_seconds"] for row in rows[1:] or rows]
    return float(median(steps)) if steps else None


def switch_seconds(runs: Path) -> float:
    """한 단계 중 vLLM을 올리고 내린 시간의 중앙값. 첫 단계는 디스크 캐시가 비어 있어 뺀다."""
    timing = runs / "pilot-grpo" / "timing.jsonl"
    if not timing.is_file():
        return 0.0
    rows = read_rows(timing)
    switches = [r.get("wake_seconds", 0) + r.get("sleep_seconds", 0) for r in rows[1:] or rows]
    return float(median(switches)) if switches else 0.0


def check_reason(runs: Path) -> str | None:
    """GPU 점검에서 잰 올리기·내리기 시간(training/gpu_check.py)."""
    results = _json(runs / "gpu-check" / "summary.json") or []
    chosen = next((r for r in results if r.get("ok")), None)
    if not chosen or not chosen.get("steps"):
        return None
    steps = chosen["steps"]
    parts = [f"첫 올리기 {steps[0]['wake_seconds']}초"]
    if len(steps) > 1:
        parts[0] += f", 두 번째 {steps[1]['wake_seconds']}초"
    if "sleep_seconds" in steps[0]:
        parts.append(f"내리고 GPU 비우기 {steps[0]['sleep_seconds']}초")
    if "model_load_seconds" in chosen:
        parts.append(f"학습 모델 올리기 {chosen['model_load_seconds']}초")
    return "GPU 점검의 vLLM " + ", ".join(parts) + "."


def train_speed(runs: Path) -> float | None:
    """풀이 예시 학습의 초당 토큰."""
    state = _json(runs / "pilot-sft" / "trainer_state.json")
    if not state:
        return None
    tokens = max((row.get("num_tokens", 0) for row in state["log_history"]), default=0)
    runtime = max((row.get("train_runtime", 0) for row in state["log_history"]), default=0)
    return tokens / runtime if tokens and runtime else None


def grpo_steps(problems: int) -> int:
    """남은 문제를 GRPO_EPOCHS번 쓰는 단계 수. 너무 적거나 많으면 끝을 정한다."""
    return max(MIN_STEPS, min(MAX_STEPS, math.ceil(GRPO_EPOCHS * problems / PROMPTS_PER_STEP)))


def decide(runs: Path, train: Sequence[Problem], eval_count: int) -> Plan:
    summary = _json(runs / "sample-pilot" / "summary.json")
    warnings: list[str] = []
    reasons: list[str] = []
    if not summary or not summary.get("answers"):
        warnings.append(
            "vLLM 생성 측정이 없습니다. 빠른 생성이 되지 않아 첫 측정의 느린 방식(한 단계 약 "
            "34분)으로 계산했습니다. 이 속도로는 본 학습에 몇 주가 걸리니 "
            "GPU 임대(비용 승인 필요)를 검토해야 합니다."
        )
        steps = grpo_steps(len(train))
        hours = {"grpo": round(steps * SLOW_STEP_SECONDS / 3600, 1)}
        return Plan(
            4096, "trainer", False, 0, len(train), steps, SLOW_STEP_SECONDS, [], hours, warnings
        )

    length, enough = answer_length(summary)
    unfinished = 1 - summary["finished"]
    reasons.append(
        f"답 길이 상한 {length:,}토큰: 끝까지 쓴 답 가운데 가장 긴 것"
        f"({summary['finished_tokens']['max']:,}토큰)에 10%를 더했습니다. 끝까지 쓴 답은 "
        f"하나도 잘리지 않습니다. 시험 상한 16,384토큰에서도 끝나지 못한 답은 {unfinished:.1%}"
        "이고, GRPO에서는 이런 답을 0점으로 학습하지 않고 손실에서 뺀 뒤 비율만 기록합니다."
    )
    stop = ""
    if cut := cut_solutions(summary):
        warnings.append(cut)
    if not enough:
        warnings.append(
            f"16,384토큰에서 끝나지 못한 답이 {unfinished:.1%}로 {MAX_UNFINISHED:.0%}를 넘습니다. "
            "정상인 긴 답이 잘렸을 수 있습니다. result.zip의 answers.jsonl에서 끝나지 못한 답이 "
            "같은 말을 되풀이하는지 먼저 확인해야 합니다."
        )
    if summary["well_formed"] < 0.8:
        warnings.append(
            f"형식을 지킨 답이 {summary['well_formed']:.0%}입니다. 형식 위반은 보상이 0이라 "
            "학습 신호가 약합니다. 풀이 예시 학습 뒤에 다시 보세요."
        )
    if summary["false_alarm"] > 0.2:
        warnings.append(f"정상 표를 오류라고 한 답이 {summary['false_alarm']:.0%}입니다.")

    speed = summary.get("tokens_per_second") or 0.0
    seconds_per_answer = summary["tokens"]["mean"] / speed if speed else 0.0
    seconds: dict[str, float] = {}

    # 풀이 예시: 시험에서 풀지 않은 학습 문제를 모두 푼다.
    picked = _json(runs / "pilot-sft" / "examples.json") or {}
    per_problem = picked.get("examples", 0) / max(summary["problems"], 1)
    sample_problems = max(len(train) - summary["problems"], 0)
    expected = picked.get("examples", 0) + per_problem * sample_problems
    sft = expected >= MIN_EXAMPLES
    if sft:
        seconds["sample"] = sample_problems * SAMPLE_ANSWERS * seconds_per_answer
        tokens_per_example = picked.get("tokens", 0) / max(picked.get("examples", 1), 1)
        rate = train_speed(runs)
        if rate:
            seconds["sft"] = SFT_EPOCHS * expected * tokens_per_example / rate
        else:
            warnings.append("풀이 예시 학습 속도를 재지 못해 SFT 예상 시간을 빼고 계산했습니다.")
        reasons.append(
            f"풀이 예시 학습: 시험에서 문제당 정답 예시가 {per_problem:.2f}개 나와, 학습 문제 "
            f"{sample_problems}개를 더 풀면 예시가 약 {expected:.0f}개가 됩니다. "
            f"{SFT_EPOCHS}바퀴 학습합니다."
        )
    else:
        sample_problems = 0
        reasons.append(
            f"풀이 예시 학습을 하지 않습니다. 예상 예시가 {expected:.0f}개로 {MIN_EXAMPLES}개보다 "
            "적습니다. GRPO를 원래 모델에서 바로 시작합니다."
        )

    dropped = easy_causes(summary)
    kept = [problem for problem in train if problem.cause not in dropped]
    steps = grpo_steps(len(kept))
    if dropped:
        reasons.append(
            f"GRPO 문제에서 뺀 원인: {', '.join(dropped)}. 시험에서 {EASY:.0%} 이상 맞혀 "
            "점수 차이가 나지 않습니다."
        )
    reasons.append(
        f"GRPO 최대 {steps}단계: 문제 {len(kept)}개를 {GRPO_EPOCHS}번씩 쓰는 수입니다"
        f"({MIN_STEPS}~{MAX_STEPS}단계로 제한). 학습률은 처음 {WARMUP:.0%} 동안 올린 뒤 "
        f"코사인으로 내립니다. {EVAL_STEPS}단계마다 평가해 최고점보다 {MIN_DELTA} 넘게 오르지 "
        f"않은 평가가 {PATIENCE}번 이어지면 멈추고, 최고점의 어댑터를 씁니다."
    )

    fast = step_seconds(runs)
    generator = "vllm" if fast else "trainer"
    per_step = fast or SLOW_STEP_SECONDS
    if not fast:
        warnings.append(
            "vLLM과 학습을 번갈아 하는 시험이 끝나지 않았습니다. 느린 방식(한 단계 약 34분)으로 "
            "계산했습니다. result.zip의 pilot-grpo.log를 보내 주세요."
        )
    evaluations = steps // EVAL_STEPS + 3
    seconds["eval"] = evaluations * eval_count * EVAL_ANSWERS * seconds_per_answer
    switch = switch_seconds(runs) if fast else 0.0
    seconds["grpo"] = steps * (per_step - switch)
    if switch:
        seconds["switch"] = steps * switch
        reasons.append(
            f"모델 전환: GRPO 한 단계 약 {per_step:.0f}초 중 {switch:.0f}초는 vLLM을 올리고 "
            "내리는 시간입니다(시험 GRPO 중앙값, 첫 단계 제외). 예상 시간에 따로 적었습니다."
        )
    if reason := check_reason(runs):
        reasons.append(reason)
    if reason := probe_reason(runs):
        reasons.append(reason)
    mode_file = runs / "gpu-check" / "mode"
    mode = mode_file.read_text(encoding="utf-8").strip() if mode_file.is_file() else ""
    return Plan(
        length,
        generator,
        sft,
        sample_problems,
        len(kept),
        steps,
        round(per_step, 1),
        dropped,
        {key: round(value / 3600, 1) for key, value in seconds.items()},
        warnings,
        reasons,
        round(switch, 1),
        mode,
        stop,
    )


# 원인 추정 문제를 푼 결과. sample-long은 끝난 답이 적은 원인을 더 길게 다시 푼 것이다.
CAUSE_SAMPLES = ("sample-pilot", "sample-train", "sample-more", "sample-long")
MAPPING_SAMPLES = ("sample-probe", "sample-mapping", "sample-mapping-more")


def write(
    plan: Plan,
    out: Path,
    runs: Path,
    problems: Path,
    pilot_problems: int,
    mapping: Path | None = None,
) -> None:
    """설정 파일과 설명을 쓴다. 실행 파일(run.sh)이 이 파일들만 읽는다."""
    out.mkdir(parents=True, exist_ok=True)
    (out / "plan.json").write_text(json.dumps(asdict(plan), ensure_ascii=False, indent=1))
    train = load_problems(problems / "train.jsonl")
    kept = [problem for problem in train if problem.cause not in plan.dropped_causes]
    save_problems(out / "grpo-train.jsonl", kept)
    grpo: dict[str, Any] = {
        "train_file": str(out / "grpo-train.jsonl"),
        "eval_file": str(problems / "eval.jsonl"),
        "output_dir": str(runs / "main"),
        "generator": plan.generator,
        "patience": PATIENCE,
        "min_delta": MIN_DELTA,
        "missed_rise_limit": MISSED_RISE_LIMIT,
        "grpo": {
            "max_steps": plan.grpo_steps,
            "max_completion_length": plan.max_completion_length,
            "lr_scheduler_type": "cosine",
            "warmup_steps": max(1, round(WARMUP * plan.grpo_steps)),
            # 끊겨도 잃는 것이 한 시간을 넘지 않게 저장한다.
            "save_steps": max(1, min(10, int(3600 // max(plan.step_seconds, 1)))),
            "save_total_limit": 3,
            "eval_strategy": "steps",
            "eval_steps": EVAL_STEPS,
            # 시작 점수는 SFT 뒤 평가(eval-sft)가 따로 잰다.
            "eval_on_start": False,
        },
    }
    if plan.sft:
        grpo["init_adapter"] = str(runs / "sft" / "adapter")
    cause_answers = [str(runs / name / "answers.jsonl") for name in CAUSE_SAMPLES]
    sft: dict[str, Any] = {
        "output_dir": str(runs / "sft"),
        "answers": cause_answers,
        "sft": {"max_length": plan.max_completion_length + 4096, "num_train_epochs": SFT_EPOCHS},
    }
    # 원인 추정 문제 폴더 옆의 mapping 폴더(data/training/mapping).
    mapping = problems.parent / "mapping" if mapping is None else mapping
    if (mapping / "train.jsonl").is_file():
        save_mapping(out / "grpo-mapping.jsonl", load_mapping(mapping / "train.jsonl"))
        grpo["roles"] = {
            str(Role.CAUSE): {
                "train": grpo.pop("train_file"),
                "eval": grpo.pop("eval_file"),
                "share": SHARES[Role.CAUSE],
            },
            str(Role.MAPPING): {
                "train": str(out / "grpo-mapping.jsonl"),
                "eval": str(mapping / "eval.jsonl"),
                "share": SHARES[Role.MAPPING],
            },
        }
        sft["roles"] = {
            str(Role.CAUSE): {
                "train": str(problems / "train.jsonl"),
                "eval": str(problems / "eval.jsonl"),
                "answers": cause_answers,
            },
            str(Role.MAPPING): {
                "train": str(mapping / "train.jsonl"),
                "eval": str(mapping / "eval.jsonl"),
                "answers": [str(runs / "sample-mapping" / "answers.jsonl")],
            },
        }
        (out / "sample-mapping.args").write_text(
            f"--role {Role.MAPPING} --answers {SAMPLE_ANSWERS} "
            f"--max-tokens {plan.max_completion_length}\n",
            encoding="utf-8",
        )
    (out / "grpo.yaml").write_text(yaml.safe_dump(grpo, allow_unicode=True), encoding="utf-8")
    (out / "sft.yaml").write_text(yaml.safe_dump(sft, allow_unicode=True), encoding="utf-8")
    sample = f"--start {pilot_problems} --limit {plan.sample_problems} --answers {SAMPLE_ANSWERS}"
    (out / "sample-train.args").write_text(
        f"{sample} --max-tokens {plan.max_completion_length}\n", encoding="utf-8"
    )
    (out / "plan.md").write_text(describe(plan), encoding="utf-8")


def always_solved(runs: Path, names: Sequence[str] = CAUSE_SAMPLES) -> set[str]:
    """시험과 학습 표본에서 답을 모두 맞힌 문제. 보상이 모두 같아 GRPO 신호가 없다."""
    results: dict[str, list[bool]] = {}
    for name in names:
        path = runs / name / "answers.jsonl"
        for row in read_rows(path) if path.is_file() else []:
            results.setdefault(row["id"], []).append(bool(row["solved"]))
    return {key for key, found in results.items() if len(found) >= DROP_AFTER and all(found)}


def solved_so_far(runs: Path, names: Sequence[str]) -> set[str]:
    """지금까지의 답을 모두 맞혔지만 아직 DROP_AFTER개가 안 되는 문제. 더 풀어 본다."""
    results: dict[str, list[bool]] = {}
    for name in names:
        path = runs / name / "answers.jsonl"
        for row in read_rows(path) if path.is_file() else []:
            results.setdefault(row["id"], []).append(bool(row["solved"]))
    return {key for key, found in results.items() if len(found) < DROP_AFTER and all(found)}


def more(runs: Path, problems: Path = MAIN) -> tuple[int, int]:
    """두 번 다 맞힌 문제를 모아 더 풀게 한다(plan/more.jsonl, plan/more-mapping.jsonl)."""
    out = runs / "plan"
    again = solved_so_far(runs, CAUSE_SAMPLES)
    causes = [p for p in load_problems(problems / "train.jsonl") if p.id in again]
    save_problems(out / "more.jsonl", causes)
    mapped: list[MappingProblem] = []
    if (problems.parent / "mapping" / "train.jsonl").is_file():
        again = solved_so_far(runs, MAPPING_SAMPLES)
        mapping = load_mapping(problems.parent / "mapping" / "train.jsonl")
        mapped = [p for p in mapping if p.id in again]
    save_mapping(out / "more-mapping.jsonl", mapped)
    return len(causes), len(mapped)


def long_problems(runs: Path, train: Sequence[Problem]) -> list[Problem]:
    """끝까지 쓴 답이 적은 원인의 문제 중 풀이 예시가 없는 것. 더 긴 길이로 다시 푼다.

    답이 모두 잘리는 원인은 풀이 예시가 없어 SFT에서 빠지고 GRPO에서도 배울 것이 없다.
    """
    rows = [row for name in CAUSE_SAMPLES for row in read_rows(runs / name / "answers.jsonl")]
    by_cause: dict[str, list[bool]] = {}
    solved: set[str] = set()
    for row in rows:
        by_cause.setdefault(row.get("group") or row["true_cause"], []).append(row["finished"])
        if row["finished"] and row["solved"]:
            solved.add(row["id"])
    short = {cause for cause, done in by_cause.items() if sum(done) / len(done) < LONG_BELOW}
    asked = {row["id"] for row in rows}
    return [p for p in train if p.cause in short and p.id in asked and p.id not in solved]


# 자동 진행 기준. 사람의 확인 없이 SFT로 넘어가도 되는 최소 조건이다.
AUTO_WELL_FORMED = 0.90
AUTO_FALSE_ALARM = 0.20
AUTO_MIN_EXAMPLES = 300
AUTO_MIN_PROBLEMS = 500
AUTO_MAX_MISSED = 0.50


def auto_checks(runs: Path, plan: Plan, left: Mapping[str, int]) -> list[tuple[bool, str]]:
    """답 모으기 결과가 사람의 확인 없이 SFT와 GRPO로 넘어가도 되는지 보는 기준."""
    checks = [(not plan.stop, "멈춤 이유 없음")]
    rows = [
        row
        for name in (*CAUSE_SAMPLES, *MAPPING_SAMPLES)
        for row in read_rows(runs / name / "answers.jsonl")
    ]
    for name in ("sample-train", "sample-mapping"):
        summary = _json(runs / name / "summary.json")
        if not summary:
            continue
        # 상한에서 끝나지 못한 답은 형식을 지킬 수 없으므로 끝낸 답만 본다.
        done = [row for row in read_rows(runs / name / "answers.jsonl") if row.get("finished")]
        formed = mean(bool(row.get("well_formed")) for row in done) if done else 0.0
        checks.append(
            (formed >= AUTO_WELL_FORMED, f"{name} 끝낸 답 중 형식 지킨 답 {formed:.0%} ≥ 90%")
        )
        if name == "sample-train":
            alarm = summary.get("false_alarm", 0.0)
            checks.append((alarm <= AUTO_FALSE_ALARM, f"정상 표를 오류라 한 답 {alarm:.0%} ≤ 20%"))
    examples = sum(bool(row.get("solved")) and bool(row.get("finished")) for row in rows)
    checks.append(
        (examples >= AUTO_MIN_EXAMPLES, f"정답으로 확인된 풀이 예시 후보 {examples}개 ≥ 300")
    )
    for role, count in left.items():
        checks.append((count >= AUTO_MIN_PROBLEMS, f"GRPO에 남은 {role} 문제 {count}개 ≥ 500"))
    return checks


def refine(runs: Path, problems: Path = MAIN) -> Plan:
    """풀이 예시를 모은 뒤 GRPO 문제와 단계 수를 다시 정한다. 몇 번 돌려도 결과가 같다."""
    out = runs / "plan"
    plan = Plan(**json.loads((out / "plan.json").read_text(encoding="utf-8")))
    train = load_problems(problems / "train.jsonl")
    solved = always_solved(runs)
    by_cause = [problem for problem in train if problem.cause not in plan.dropped_causes]
    kept = [problem for problem in by_cause if problem.id not in solved]
    save_problems(out / "grpo-train.jsonl", kept)
    save_problems(out / "long.jsonl", long_problems(runs, train))
    mixed = len(kept)
    left = {str(Role.CAUSE): len(kept)}
    if (out / "grpo-mapping.jsonl").is_file():
        mapped = load_mapping(problems.parent / "mapping" / "train.jsonl")
        easy = always_solved(runs, MAPPING_SAMPLES)
        remaining = [problem for problem in mapped if problem.id not in easy]
        save_mapping(out / "grpo-mapping.jsonl", remaining)
        left[str(Role.MAPPING)] = len(remaining)
        # 가장 모자라는 역할에 맞춰 섞는다(training/roles.py의 mix).
        mixed = round(min(len(kept) / SHARES[Role.CAUSE], len(remaining) / SHARES[Role.MAPPING]))
    before = plan.grpo_steps
    plan.grpo_problems, plan.grpo_steps = mixed, grpo_steps(mixed)
    if before and plan.hours.get("grpo"):
        plan.hours["grpo"] = round(plan.hours["grpo"] * plan.grpo_steps / before, 1)
    note = "학습 표본에서 모두 맞힌"
    plan.reasons = [reason for reason in plan.reasons if not reason.startswith(note)]
    plan.reasons.append(
        f"{note} 문제 {len(by_cause) - len(kept)}개를 GRPO에서 뺐습니다. 답이 모두 같은 점수라 "
        f"배울 것이 없습니다. 남은 문제 {len(kept)}개로 최대 {plan.grpo_steps}단계입니다."
    )
    # 매핑에서 "해당 없음"이 많은 것은 GRPO가 고칠 문제라 SFT를 막지 않고 경고만 남긴다.
    missed = (_json(runs / "sample-mapping" / "summary.json") or {}).get("missed_share")
    note = '짝 있는 매핑에서 "해당 없음"'
    plan.warnings = [warning for warning in plan.warnings if not warning.startswith(note)]
    if missed is not None and missed > AUTO_MAX_MISSED:
        plan.warnings.append(
            f"{note} {missed:.0%}로 {AUTO_MAX_MISSED:.0%}를 넘습니다. GRPO 전에 놓침 보상을 다시 "
            "봐야 합니다."
        )
    checks = auto_checks(runs, plan, left)
    plan.checks = [("통과 " if ok else "미달 ") + text for ok, text in checks]
    plan.auto_ok = all(ok for ok, _ in checks)
    grpo = yaml.safe_load((out / "grpo.yaml").read_text(encoding="utf-8"))
    grpo["grpo"]["max_steps"] = plan.grpo_steps
    grpo["grpo"]["warmup_steps"] = max(1, round(WARMUP * plan.grpo_steps))
    (out / "grpo.yaml").write_text(yaml.safe_dump(grpo, allow_unicode=True), encoding="utf-8")
    (out / "plan.json").write_text(json.dumps(asdict(plan), ensure_ascii=False, indent=1))
    (out / "plan.md").write_text(describe(plan), encoding="utf-8")
    return plan


def describe(plan: Plan) -> str:
    names = {
        "sample": "풀이 예시 모으기",
        "sft": "SFT",
        "eval": "평가",
        "grpo": "GRPO",
        "switch": "모델 전환",
    }
    modes = {"sleep": "재우기", "process": "별도 프로세스"}
    lines = [
        "# 본 학습 설정",
        "",
        "- 생성: "
        + ("vLLM(4비트)과 학습을 번갈아" if plan.generator == "vllm" else "학습 모델로 직접"),
        *([f"- vLLM 방식: {modes.get(plan.vllm_mode, plan.vllm_mode)}"] if plan.vllm_mode else []),
        f"- 답 길이 상한: {plan.max_completion_length:,}토큰",
        f"- 풀이 예시 학습: {'함' if plan.sft else '안 함'}"
        + (f" (문제 {plan.sample_problems}개를 더 풀어 예시를 모음)" if plan.sft else ""),
        f"- GRPO: 최대 {plan.grpo_steps}단계(문제 {plan.grpo_problems}개), "
        f"한 단계 약 {plan.step_seconds / 60:.1f}분",
        "- 예상 시간(추정, 일찍 멈추면 줄어듦): "
        + ", ".join(f"{names[key]} {value:g}시간" for key, value in plan.hours.items() if value)
        + f", 합계 약 {sum(plan.hours.values()):.0f}시간",
        "",
        "## 이유",
        *(f"- {reason}" for reason in plan.reasons),
    ]
    if plan.stop:
        lines += ["", "## 멈춤", f"- {plan.stop}"]
    if plan.checks:
        verdict = (
            "모두 통과, bash run.sh auto 면 확인 없이 잇는다"
            if plan.auto_ok
            else "미달 있음, 확인 필요"
        )
        lines += ["", f"## 자동 진행 기준 ({verdict})", *(f"- {check}" for check in plan.checks)]
    if plan.warnings:
        lines += ["", "## 확인할 것", *(f"- {warning}" for warning in plan.warnings)]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--problems", type=Path, default=MAIN, help="본 학습 문제 폴더")
    parser.add_argument("--pilot-problems", type=int, default=128)
    parser.add_argument(
        "--refine", action="store_true", help="풀이 예시를 모은 뒤 GRPO 문제를 다시 고른다"
    )
    parser.add_argument(
        "--grpo-length", type=Path, help="시험 GRPO에 쓸 답 길이 설정만 이 파일에 쓴다"
    )
    parser.add_argument("--probe", type=Path, help="학습 전 매핑 표본을 이 파일에 쓴다")
    parser.add_argument("--more", action="store_true", help="두 번 다 맞힌 문제를 모은다")
    args = parser.parse_args(argv)
    if args.more:
        causes, mapped = more(args.runs, args.problems)
        print(f"더 풀 문제: 원인 추정 {causes}개, 항목 매핑 {mapped}개")
        return 0
    if args.probe:
        print(f"매핑 표본 {probe(args.problems.parent / 'mapping', args.probe)}문제")
        return 0
    if args.grpo_length:
        summary = _json(args.runs / "sample-pilot" / "summary.json")
        if summary and summary.get("answers"):
            grpo = {"grpo": {"max_completion_length": answer_length(summary)[0]}}
            args.grpo_length.write_text(yaml.safe_dump(grpo), encoding="utf-8")
        return 0
    if args.refine:
        print(describe(refine(args.runs, args.problems)))
        return 0
    train = load_problems(args.problems / "train.jsonl")
    evaluation = load_problems(args.problems / "eval.jsonl")
    plan = decide(args.runs, train, len(evaluation))
    write(plan, args.out or args.runs / "plan", args.runs, args.problems, args.pilot_problems)
    print(describe(plan))
    return STOPPED if plan.stop else 0


if __name__ == "__main__":
    sys.exit(main())
