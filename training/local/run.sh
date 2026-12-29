#!/bin/bash
# GPU 한 장(48GB)짜리 컴퓨터의 WSL Ubuntu에서 시험 학습과 본 학습을 한다(docs/main-training.md).
#
#   오전 시험 학습:  bash run.sh           vLLM 생성 측정, 풀이 예시 학습과 GRPO를 짧게 돌린다.
#   점심 본 학습:    bash run.sh main      시험 결과로 정한 설정으로 끝까지 돌린다.
#   이어 하기:       같은 명령을 다시      끝난 단계는 건너뛰고, 학습은 마지막 저장 단계부터 잇는다.
#   멈추기:          Ctrl+C                언제든 괜찮다. 재부팅, 절전 뒤에도 같은 명령으로 잇는다.
#   지우기:          rm -rf ~/tieout-pilot
#
# 모든 파일은 이 폴더 안에만 만든다. 관리자 권한을 쓰지 않고 시스템 설정과 드라이버를 바꾸지 않는다.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1
ROOT=$PWD
PATH=$PATH:/usr/lib/wsl/lib
MODE=${1:-pilot}

UV_VERSION=0.11.32
MODEL=google/gemma-4-26B-A4B-it
FAST_MODEL=RedHatAI/gemma-4-26B-A4B-it-NVFP4
CONFIGS=training/configs
PY=".venv/bin/python -m"
RUNS=data/training/runs
MAIN=data/training/main
# 항목 매핑 문제. 있으면 본 학습에서 원인 추정과 섞는다(training/roles.py).
MAPPING=data/training/mapping
COVERAGE=data/training/coverage/questions-206.jsonl
# 시험에서 답을 만들어 볼 학습 문제 수. 본 학습의 풀이 예시에도 그대로 쓴다.
PILOT_PROBLEMS=128

MIN_DISK_GB=${TIEOUT_MIN_DISK_GB:-130}
MIN_RAM_GB=${TIEOUT_MIN_RAM_GB:-14}
WINDOWS=${TIEOUT_WINDOWS:-/mnt/c/tieout-pilot}
UV=${TIEOUT_UV:-$ROOT/tools/uv}
PAUSE=${TIEOUT_PAUSE:-5}

export UV_CACHE_DIR=$ROOT/cache/uv UV_PYTHON_INSTALL_DIR=$ROOT/tools/python
export UV_PYTHON_PREFERENCE=only-managed UV_PROJECT_ENVIRONMENT=$ROOT/.venv
export HF_HOME=$ROOT/cache/huggingface XDG_CACHE_HOME=$ROOT/cache XDG_CONFIG_HOME=$ROOT/cache/config
export CUDA_CACHE_PATH=$ROOT/cache/nvidia VLLM_CACHE_ROOT=$ROOT/cache/vllm
# 사용 통계를 보내지 않고, 이 컴퓨터에 저장된 로그인 정보도 쓰지 않는다.
export HF_HUB_DISABLE_TELEMETRY=1 HF_HUB_DISABLE_IMPLICIT_TOKEN=1 VLLM_NO_USAGE_STATS=1 DO_NOT_TRACK=1
unset HF_TOKEN HUGGING_FACE_HUB_TOKEN
# CPU는 절반만 쓴다.
OMP_NUM_THREADS=$(( ($(nproc) + 1) / 2 ))
export OMP_NUM_THREADS PYTHONUNBUFFERED=1

say() { echo "[$(date +%H:%M:%S)] $*"; }
stop() { say "$*"; exit 1; }

gpu() { nvidia-smi --query-gpu=name,memory.total,memory.used,utilization.gpu,driver_version \
  --format=csv,noheader,nounits | head -n 1; }

# 다른 작업이 GPU를 쓰면 시작하지 않는다. 잠깐 쉬는 중일 수 있어 세 번 본다.
gpu_is_free() {
  local used load
  for _ in 1 2 3; do
    IFS=, read -r _ _ used load _ < <(gpu)
    # 값을 주지 않는 드라이버도 있다.
    used=${used//[^0-9]/} load=${load//[^0-9]/}
    if (( ${used:-0} > 3000 || ${load:-0} > 30 )); then
      say "GPU를 다른 작업이 쓰고 있습니다(메모리 ${used:-?}MiB, 사용률 ${load:-?}%)." \
        "그 작업이 끝난 뒤 다시 실행해 주세요."
      return 1
    fi
    sleep "$PAUSE"
  done
}

check() {
  local name total driver free ram folder
  [[ $ROOT != /mnt/* ]] || stop "윈도우 폴더에서는 매우 느립니다. ~/tieout-pilot에 풀어 주세요."
  for tool in nvidia-smi curl tar flock timeout; do
    command -v "$tool" > /dev/null || stop "$tool 명령이 없습니다. 이 화면을 그대로 알려 주세요."
  done
  # vLLM과 torch가 처음 실행될 때 작은 프로그램을 직접 컴파일한다.
  command -v cc > /dev/null || command -v gcc > /dev/null || command -v clang > /dev/null ||
    stop "C 컴파일러가 없습니다. 이 화면을 그대로 알려 주세요."
  IFS=, read -r name total _ _ driver < <(gpu)
  [[ -n ${driver:-} ]] || stop "WSL에서 그래픽카드가 보이지 않습니다. 이 화면을 그대로 알려 주세요."
  driver=${driver// /}
  (( ${driver%%.*} >= 580 )) || stop "드라이버가 $driver 입니다. 580 이상이 필요합니다."
  (( total >= 45000 )) || stop "GPU 메모리가 ${total// /}MiB입니다. 48GB 카드가 필요합니다."
  ram=$(( $(awk '/^MemTotal/ {print $2}' /proc/meminfo) / 1000000 ))
  (( ram >= MIN_RAM_GB )) || stop "WSL이 쓸 수 있는 메모리가 ${ram}GB로 부족합니다(${MIN_RAM_GB}GB 필요)." \
    "설정을 바꾸지 말고 이 숫자를 알려 주세요."
  for folder in "$ROOT" /mnt/c; do
    [[ -d $folder ]] || continue
    free=$(( $(df --output=avail -k "$folder" | tail -n 1) / 1000000 ))
    # 이미 받은 만큼은 다시 필요하지 않다.
    (( free + $(du -sk "$ROOT" | cut -f 1) / 1000000 >= MIN_DISK_GB )) ||
      stop "$folder 의 저장 공간이 ${free}GB로 부족합니다(${MIN_DISK_GB}GB 필요)."
  done
  gpu_is_free || exit 1
  say "$name, 드라이버 $driver, WSL 메모리 ${ram}GB. 시작할 수 있습니다."
}

# 단계 하나를 실행하고 기록한다. 끝난 단계는 건너뛴다.
# 사용법: stage 이름 최대시간 명령...
stage() {
  local name=$1 limit=$2 started code
  shift 2
  [[ ! -f state/$name.done ]] || { say "$name: 이미 끝났습니다."; return 0; }
  say "$name: 시작합니다. 기록은 result/$name.log 에 남습니다."
  started=$SECONDS
  echo "=== $(date '+%F %T')" >> "result/$name.log"
  timeout --foreground --signal=INT --kill-after=60 "$limit" nice -n 10 "$@" 2>&1 |
    tee -i -a "result/$name.log"
  code=${PIPESTATUS[0]}
  if (( code == 0 )); then
    touch "state/$name.done"
    say "$name 완료 ($((SECONDS - started))초)" | tee -a result/summary.txt
  else
    say "$name 실패 (코드 $code, $((SECONDS - started))초)" | tee -a result/summary.txt
  fi
  return "$code"
}

install() {
  if [[ ! -x $UV ]]; then
    curl --proto '=https' -LsSf \
      "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-installer.sh" \
      -o tools/uv-installer.sh || return
    UV_UNMANAGED_INSTALL=$ROOT/tools sh tools/uv-installer.sh || return
  fi
  "$UV" sync --frozen --no-dev --group train --python 3.13
}

download() {
  .venv/bin/python -c '
import sys
from huggingface_hub import snapshot_download
snapshot_download(sys.argv[1])
' "$1"
}


gpu_stage() { [[ -f state/$1.done ]] || gpu_is_free || return; stage "$@"; }

pack() {
  [[ -d result ]] || return
  {
    gpu
    uname -r
    grep -E '^(MemTotal|MemAvailable|SwapTotal)' /proc/meminfo
    echo "cpu $(nproc)"
  } > result/computer.txt 2>&1
  for run in $RUNS/*/; do
    [[ -d $run ]] || continue
    mkdir -p "result/$(basename "$run")"
    cp "$run"/*.json "$run"/*.jsonl "$run"/*.md "$run"/*.yaml "result/$(basename "$run")/" 2> /dev/null
  done
  # 답의 토큰 번호는 크고 결과를 보는 데 필요 없다. 채팅에 올릴 수 있게 뺀다.
  for answers in result/*/answers.jsonl; do
    [[ -f $answers ]] || continue
    python3 -c '
import json, sys
path = sys.argv[1]
rows = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
with open(path, "w", encoding="utf-8") as file:
    for row in rows:
        row.pop("completion_ids", None)
        file.write(json.dumps(row, ensure_ascii=False) + "\n")
' "$answers"
  done
  # 기록에 남은 사용자 폴더 이름을 지운다.
  find result -type f -exec sed -i "s|$HOME|~|g" {} +
  rm -f result.zip
  python3 -m zipfile -c result.zip result/ || return
  if [[ -d $WINDOWS ]] && cp result.zip "$WINDOWS/result.zip"; then
    say "결과 파일: $WINDOWS/result.zip (윈도우에서는 C:\\tieout-pilot\\result.zip)"
  else
    say "결과 파일: $ROOT/result.zip"
  fi
}

finish() {
  trap - EXIT INT TERM
  [[ -z ${WATCH:-} ]] || kill "$WATCH" 2> /dev/null
  pack
}

export -f install download
export ROOT UV UV_VERSION CONFIGS

mkdir -p state
exec 9> state/lock
flock -n 9 || stop "이미 실행 중입니다. 다른 창을 확인해 주세요."
check
mkdir -p result tools cache
trap finish EXIT
trap 'say "멈췄습니다. 다시 실행하면 이어서 합니다."; exit 130' INT TERM

# 10초마다 GPU 메모리와 온도를 남긴다.
nvidia-smi --query-gpu=timestamp,memory.used,utilization.gpu,temperature.gpu,power.draw \
  --format=csv,noheader -l 10 >> result/gpu.csv 2> /dev/null 9>&- &
WATCH=$!

failed=0
# 새 압축 파일을 덮어 풀어 의존성이 바뀌었으면 다시 설치한다.
lock=$(cat pyproject.toml uv.lock 2> /dev/null | sha256sum | cut -c 1-16)
[[ $(cat state/install.done 2> /dev/null) == "$lock" ]] || rm -f state/install.done
stage install 2h bash -c install || exit 1
echo "$lock" > state/install.done
# 함수 안에서 가져오는 이름은 GPU 단계를 시작해야 실행된다. 패키지 버전과 맞지 않으면 미리 멈춘다.
$PY training.preflight > result/preflight.log 2>&1 ||
  { cat result/preflight.log; stop "설치된 패키지에 학습 코드가 쓰는 이름이 없습니다. 결과 파일을 보내 주세요."; }

# 긴 단계 전에 본 학습과 같은 코드로 GRPO 두 단계를 짧게 돌린다(training/gpu_check.py).
# vLLM 재우기 방식이 안 되면 별도 프로세스 방식으로 넘어가고, 고른 방식을 다음 단계에 넘긴다.
# 둘 다 안 되면 긴 단계와 본 학습 시간 추정을 하지 않고 멈춘다.
gpu_check() {
  gpu_stage gpu-check 3h $PY training.gpu_check $RUNS/gpu-check $CONFIGS/pilot.yaml \
    $CONFIGS/local-fast.yaml $CONFIGS/local-check.yaml || return
  if [[ -f $RUNS/gpu-check/mode ]]; then
    TIEOUT_VLLM=$(cat "$RUNS/gpu-check/mode")
    export TIEOUT_VLLM
    say "vLLM 방식: $TIEOUT_VLLM"
  fi
}

pilot() {
  stage download-26b 12h bash -c "download $MODEL" || return
  stage download-fast 6h bash -c "download $FAST_MODEL" || return
  gpu_check || return
  # 문제마다 답 8개를 16,384토큰까지 만든다. 난이도, 답 길이, 풀이 예시 후보를 한 번에 잰다.
  gpu_stage sample-pilot 8h $PY training.sample $MAIN/train.jsonl $RUNS/sample-pilot \
    --limit $PILOT_PROBLEMS --answers 8 --max-tokens 16384 || failed=1
  # 풀이 예시 학습과 GRPO는 몇 단계만 돌려 메모리, 속도, 이어 하기를 본다.
  if [[ -f state/sample-pilot.done ]]; then
    gpu_stage pilot-sft 2h $PY training.sft $CONFIGS/sft.yaml $CONFIGS/local-pilot-sft.yaml ||
      failed=1
  fi
  local start=()
  if [[ -d $RUNS/pilot-sft/adapter ]]; then
    echo "init_adapter: $RUNS/pilot-sft/adapter" > state/pilot-start.yaml
    start=(state/pilot-start.yaml)
  fi
  # 본 학습과 같은 답 길이 상한으로 메모리와 한 단계 시간을 잰다. 답을 못 쟀으면 8,192토큰.
  rm -f state/pilot-length.yaml
  $PY training.plan $RUNS --grpo-length state/pilot-length.yaml
  [[ -f state/pilot-length.yaml ]] && start+=(state/pilot-length.yaml)
  gpu_stage pilot-grpo 6h $PY training.grpo train $CONFIGS/pilot.yaml $CONFIGS/local-fast.yaml \
    $CONFIGS/local-pilot-grpo.yaml "${start[@]}" || failed=1
  # 본 학습 설정 미리 보기. 점심에 다시 계산한다.
  $PY training.plan $RUNS --out result/plan-preview --pilot-problems $PILOT_PROBLEMS
  return $failed
}

main_run() {
  gpu_check || return
  stage plan 10m $PY training.plan $RUNS --pilot-problems $PILOT_PROBLEMS || return
  local plan=$RUNS/plan adapter=()
  say "본 학습 설정: $plan/plan.md"
  cat "$plan/plan.md"
  if grep -q '"sft": true' "$plan/plan.json"; then
    # 본 학습은 며칠에 걸쳐 멈췄다 이어 하므로 최대 시간은 멈춘 단계를 가려내는 데만 쓴다.
    # shellcheck disable=SC2046
    gpu_stage sample-train 14d $PY training.sample $MAIN/train.jsonl $RUNS/sample-train \
      $(cat "$plan/sample-train.args") || return
    if [[ -f $plan/sample-mapping.args ]]; then
      # shellcheck disable=SC2046
      gpu_stage sample-mapping 14d $PY training.sample $MAPPING/train.jsonl $RUNS/sample-mapping \
        $(cat "$plan/sample-mapping.args") || return
    fi
    # 답을 모두 맞힌 문제는 GRPO에서 배울 것이 없어 빼고 단계 수를 다시 정한다.
    # 끝까지 쓴 답이 적은 원인의 문제는 long.jsonl에 모은다.
    stage refine 10m $PY training.plan $RUNS --refine || return
    if [[ -s $plan/long.jsonl ]]; then
      gpu_stage sample-long 7d $PY training.sample $plan/long.jsonl $RUNS/sample-long \
        --answers 4 --max-tokens 32768 || return
    fi
    gpu_stage sft 7d $PY training.sft $CONFIGS/sft.yaml $plan/sft.yaml || return
    adapter=(--adapter $RUNS/sft/adapter)
  fi
  local length
  length=$(sed -n 's/.*"max_completion_length": \([0-9]*\).*/\1/p' "$plan/plan.json")
  evaluate eval-base "$length" || return
  if (( ${#adapter[@]} )); then
    evaluate eval-sft "$length" "${adapter[@]}" || return
  fi
  # 생성 방식(vLLM 또는 느린 방식)은 plan/grpo.yaml이 정한다.
  gpu_stage grpo 30d $PY training.grpo train $CONFIGS/pilot.yaml $CONFIGS/local-fast.yaml \
    $plan/grpo.yaml || return
  # 정기 평가에서 점수가 가장 높았던 어댑터로 잰다. 평가가 한 번도 없었으면 마지막 것.
  local final=$RUNS/main/best-adapter
  [[ -d $final ]] || final=$RUNS/main/adapter
  evaluate eval-final "$length" --adapter "$final" || return
  # 모델이 고른 범위 차이 묶음 전체 측정(학습에 쓰지 않음, 유진 요청 12-29). 본 학습을 늦추지
  # 않도록 마지막에 한다.
  if [[ -f $COVERAGE ]]; then
    gpu_stage coverage 24h bash training/local/measure_coverage.sh $COVERAGE result/coverage
  fi
}

# 평가 문제를 역할마다 4번씩 푼다. 매핑 문제가 있으면 따로 잰다.
evaluate() {
  local name=$1 length=$2
  shift 2
  gpu_stage "$name" 3h $PY training.sample $MAIN/eval.jsonl $RUNS/$name \
    --answers 4 --max-tokens "$length" "$@" || return
  if [[ -f $MAPPING/eval.jsonl ]]; then
    gpu_stage "$name-mapping" 3h $PY training.sample $MAPPING/eval.jsonl $RUNS/$name-mapping \
      --role "항목 매핑" --answers 4 --max-tokens "$length" "$@" || return
  fi
  # 서비스와 같은 후보 수로 만든 매핑 평가. 위 평가와 점수를 섞지 않고 따로 적는다.
  if [[ -f $MAPPING/eval-service.jsonl ]]; then
    gpu_stage "$name-service" 3h $PY training.sample $MAPPING/eval-service.jsonl \
      $RUNS/$name-service --role "항목 매핑" --answers 4 --max-tokens "$length" "$@" || return
  fi
}

case $MODE in
  pilot) pilot || failed=1 ;;
  main) main_run || failed=1 ;;
  *) stop "모르는 명령입니다: $MODE (bash run.sh 또는 bash run.sh main)" ;;
esac

(( failed == 0 )) && say "모두 끝났습니다." || say "끝나지 않은 단계가 있습니다. 결과 파일을 보내 주세요."
exit "$failed"
