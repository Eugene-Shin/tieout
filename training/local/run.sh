#!/bin/bash
# GPU 한 장(48GB)짜리 컴퓨터의 WSL Ubuntu에서 시험 학습과 본 학습을 한다(docs/main-training.md).
#
#   오전 시험 학습:  bash run.sh           vLLM 생성 측정, 풀이 예시 학습과 GRPO를 짧게 돌린다.
#   본 학습:         bash run.sh main      시험 결과로 정한 설정으로 답을 모으고 확인 지점에서 멈춘다.
#   자동 진행:       bash run.sh auto      main과 같되, plan.md의 자동 진행 기준을 모두 넘으면 확인 없이 잇는다.
#   확인 뒤 잇기:    bash run.sh go        plan.md를 확인한 뒤 풀이 예시 학습, GRPO, 평가까지 돌린다.
#   이어 하기:       같은 명령을 다시      끝난 단계는 건너뛰고, 학습은 마지막 저장 단계부터 잇는다.
#   창 없이 끝내기:  bash run.sh stop      Ctrl+C와 같다. 저장을 마칠 때까지 기다린다.
#   멈추기:          Ctrl+C                언제든 괜찮다. 재부팅, 절전 뒤에도 같은 명령으로 잇는다.
#   정리:            python3 -m training.cleanup (모으고 확인한 뒤에만 지운다)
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
# 공시를 서비스 코드로 돌려 모은 질문. 학습 전후 모델의 답을 받아 코드와 함께 견준다(학습에 쓰지 않음).
FLOW=data/training/full-flow/questions.jsonl
# 시험에서 답을 만들어 볼 학습 문제 수. 본 학습의 풀이 예시에도 그대로 쓴다.
PILOT_PROBLEMS=128

MIN_DISK_GB=${TIEOUT_MIN_DISK_GB:-130}
MIN_RAM_GB=${TIEOUT_MIN_RAM_GB:-14}
WINDOWS=${TIEOUT_WINDOWS:-/mnt/c/tieout-pilot}
UV=${TIEOUT_UV:-$ROOT/tools/uv}
PAUSE=${TIEOUT_PAUSE:-5}
# GPU가 빌 때까지 기다리는 최대 시간(초). 음수면 끝없이 기다린다.
WAIT_LIMIT=${TIEOUT_GPU_WAIT_LIMIT:--1}
WAIT_STEP=${TIEOUT_GPU_WAIT_STEP:-60}
# 이 파일을 만들면 하던 곳까지 저장하고 GPU를 비운 뒤, 파일을 지울 때까지 기다린다.
#   멈추기: touch ~/tieout-pilot/PAUSE    다시 하기: rm ~/tieout-pilot/PAUSE
export TIEOUT_PAUSE_FILE=$ROOT/PAUSE
# training/courtesy.py가 양보하고 끝날 때 쓰는 코드.
YIELD_CODE=75
# 마감 시각(ISO 8601). 이 폴더의 DEADLINE 파일이나 환경 변수로 준다. 넘기기 전에 저장하고 멈춘 뒤
# 다른 컴퓨터로 옮길 묶음(carry.zip)을 만든다. 정해진 시각까지만 쓸 수 있는 컴퓨터를 위한 것이다.
DEADLINE_CODE=76
# 마감 전에 SFT와 학습 전 평가를 할 시간. 답 모으기는 그만큼 일찍 끝낸다.
RESERVE_HOURS=${TIEOUT_RESERVE_HOURS:-4}
AUTO=0
if [[ -z ${TIEOUT_DEADLINE:-} && -f DEADLINE ]]; then
  TIEOUT_DEADLINE=$(tr -d '[:space:]' < DEADLINE)
fi
export TIEOUT_DEADLINE=${TIEOUT_DEADLINE:-}
LATE=0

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

# 다른 작업이 GPU를 쓰는지 본다. 잠깐 쉬는 중일 수 있어 세 번 본다. 비어 있으면 그때 쓰던 양
# (화면 표시 등)을 바탕으로 남겨, 학습 중에 다른 작업의 몫을 어림할 때 뺀다(training/courtesy.py).
gpu_is_free() {
  local used load lowest=999999
  for _ in 1 2 3; do
    IFS=, read -r _ _ used load _ < <(gpu)
    # 값을 주지 않는 드라이버도 있다.
    used=${used//[^0-9]/} load=${load//[^0-9]/}
    if (( ${used:-0} > 3000 || ${load:-0} > 30 )); then
      BUSY="메모리 ${used:-?}MiB, 사용률 ${load:-?}%"
      return 1
    fi
    (( ${used:-0} < lowest )) && lowest=${used:-0}
    sleep "$PAUSE"
  done
  export TIEOUT_GPU_BASELINE_MIB=$lowest
}

# GPU가 빌 때까지 기다린다(다른 작업이 GPU를 쓰면 양보). 멈춤 파일이 있어도 기다린다.
# 남의 프로그램은 끄거나 건드리지 않는다. 기다린 시간은 단계 시간과 속도 측정에 넣지 않는다.
wait_for_gpu() {
  local waited=0 told=-1
  while [[ -f $TIEOUT_PAUSE_FILE ]] || ! gpu_is_free; do
    [[ -f $TIEOUT_PAUSE_FILE ]] && BUSY="멈춤 파일 $TIEOUT_PAUSE_FILE 이 있음"
    if (( WAIT_LIMIT >= 0 && waited >= WAIT_LIMIT )); then
      say "GPU를 다른 작업이 쓰고 있습니다($BUSY). 그 작업이 끝난 뒤 다시 실행해 주세요."
      return 1
    fi
    if (( told < 0 || waited - told >= 600 )); then
      say "GPU를 다른 작업이 쓰고 있습니다($BUSY). 빌 때까지 기다립니다." \
        "다른 작업은 건드리지 않습니다."
      told=$waited
    fi
    sleep "$WAIT_STEP"
    (( waited += WAIT_STEP ))
  done
  (( waited == 0 )) || say "GPU가 비었습니다. ${waited}초 기다렸습니다."
  WAITED=$(( ${WAITED:-0} + waited ))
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
  wait_for_gpu || exit 1
  say "$name, 드라이버 $driver, WSL 메모리 ${ram}GB. 시작할 수 있습니다."
}

# 단계 하나를 실행하고 기록한다. 끝난 단계는 건너뛴다.
# 단계가 다른 작업에 GPU를 양보하고 끝나면(코드 75) GPU가 빌 때까지 기다렸다가 같은 명령으로
# 저장한 곳부터 다시 한다. 최대 시간과 걸린 시간에는 기다린 시간을 넣지 않는다.
# 디스크와 CPU는 낮은 우선순위로 쓴다. GPU 연산 우선순위는 WSL에서 낮출 방법이 없다.
# 사용법: stage 이름 최대시간 명령...
stage() {
  local name=$1 limit=$2 started code low=(nice -n 10)
  shift 2
  [[ ! -f state/$name.done ]] || { say "$name: 이미 끝났습니다."; return 0; }
  command -v ionice > /dev/null && low=(ionice -c 3 "${low[@]}")
  say "$name: 시작합니다. 기록은 result/$name.log 에 남습니다."
  started=$SECONDS WAITED=0
  while true; do
    echo "=== $(date '+%F %T')" >> "result/$name.log"
    timeout --foreground --signal=INT --kill-after=60 "$limit" "${low[@]}" "$@" 2>&1 |
      tee -i -a "result/$name.log"
    code=${PIPESTATUS[0]}
    (( code == DEADLINE_CODE )) && LATE=1
    (( code == YIELD_CODE )) || break
    say "$name: 다른 작업에 GPU를 양보했습니다. 저장한 곳부터 다시 합니다." |
      tee -a result/summary.txt
    wait_for_gpu || break
  done
  local took=$((SECONDS - started - WAITED))
  if (( code == 0 )); then
    # 단계가 쓴 파일을 디스크에 내린 뒤에 끝난 표시를 남긴다. 전원이 꺼져도 표시만 남지 않게.
    sync
    touch "state/$name.done"
    sync
    say "$name 완료 (${took}초, 기다린 시간 ${WAITED}초 제외)" | tee -a result/summary.txt
  else
    say "$name 실패 (코드 $code, ${took}초)" | tee -a result/summary.txt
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


# 마감이 지났으면 새 단계를 시작하지 않는다.
past_deadline() {
  [[ -n $TIEOUT_DEADLINE ]] || return 1
  (( $(date +%s) >= $(date -d "$TIEOUT_DEADLINE" +%s) ))
}

gpu_stage() {
  [[ -f state/$1.done ]] && { stage "$@"; return; }
  if past_deadline; then
    say "$1: 마감 시각($TIEOUT_DEADLINE)이 지나 시작하지 않습니다."
    LATE=1
    return "$DEADLINE_CODE"
  fi
  wait_for_gpu || return
  stage "$@"
}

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
  # 창 없이 돌린 기록(run-*.log)도 넣는다.
  cp run-*.log result/ 2> /dev/null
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
# 창 없이 돌릴 때 끝내기: bash run.sh stop. Ctrl+C와 같은 신호를 하위 프로세스까지 보내고,
# 저장을 마치고 끝날 때까지 기다린다.
if [[ $MODE == stop ]]; then
  pid=$(cat state/run.pid 2> /dev/null)
  if [[ -z $pid ]] || ! kill -0 "$pid" 2> /dev/null; then
    say "실행 중인 학습이 없습니다."
    exit 0
  fi
  group=$(ps -o pgid= "$pid" | tr -d ' ')
  say "끝내라고 알렸습니다. 저장을 마칠 때까지 기다립니다(몇 분 걸릴 수 있습니다)."
  kill -INT -- "-${group:-$pid}" 2> /dev/null || kill -INT "$pid"
  exec 9> state/lock
  flock 9
  say "끝났습니다. 같은 명령으로 다시 시작하면 이어서 합니다."
  exit 0
fi
exec 9> state/lock
flock -n 9 || stop "이미 실행 중입니다. 다른 창을 확인해 주세요."
echo $$ > state/run.pid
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
# vLLM 방식을 하나씩 바꿔 가며 되는 것을 고르고, 다음 단계에 넘긴다. GRPO가 모두 안 되고
# vLLM 답 만들기만 되면 코드 3으로 끝난다. 이때 시험 학습은 답 만들기와 풀이 예시 학습만 하고,
# 본 학습은 하지 않는다. 아무것도 안 되면 긴 단계와 본 학습 시간 추정을 하지 않고 멈춘다.
GRPO_OK=1
gpu_check() {
  local code=0
  gpu_stage gpu-check 3h $PY training.gpu_check $RUNS/gpu-check --sample $MAIN/train.jsonl \
    $CONFIGS/pilot.yaml $CONFIGS/local-fast.yaml $CONFIGS/local-check.yaml || code=$?
  if (( code == 3 )); then
    GRPO_OK=0
    say "GRPO가 어느 방식으로도 돌지 않았습니다. vLLM 답 만들기만 됩니다." \
      "원인은 result/gpu-check/summary.json 에 있습니다."
  elif (( code != 0 )); then
    return "$code"
  fi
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
  if (( ! GRPO_OK )); then
    $PY training.plan $RUNS --out result/plan-preview --pilot-problems $PILOT_PROBLEMS
    return 1
  fi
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
  # 옮긴 컴퓨터에는 모델이 없다. 이미 받은 곳에서는 건너뛴다.
  stage download-26b 12h bash -c "download $MODEL" || return
  stage download-fast 6h bash -c "download $FAST_MODEL" || return
  gpu_check || return
  (( GRPO_OK )) || return 1
  # 학습 전 모델이 매핑을 얼마나 맞히는지, 답이 얼마나 긴지, "해당 없음"을 얼마나 고르는지
  # 감사보고서와 주석 학습 문제 각 100개로 잰다. 결과는 plan.md에 함께 적는다.
  if [[ -f $MAPPING/train.jsonl ]]; then
    stage mapping-probe 10m $PY training.plan $RUNS --probe $RUNS/mapping-probe.jsonl || return
    gpu_stage sample-probe 12h $PY training.sample $RUNS/mapping-probe.jsonl $RUNS/sample-probe \
      --role "항목 매핑" --answers 4 --max-tokens 16384 || return
  fi
  # 정상 풀이가 시험 상한에서 잘렸으면 계획이 코드 4로 끝난다. 상한을 다시 정할 때까지 멈춘다.
  if ! stage plan 10m $PY training.plan $RUNS --pilot-problems $PILOT_PROBLEMS; then
    say "본 학습을 시작하지 않았습니다. 이유는 $RUNS/plan/plan.md 의 \"멈춤\"에 있습니다."
    return 1
  fi
  local plan=$RUNS/plan adapter=()
  say "본 학습 설정: $plan/plan.md"
  cat "$plan/plan.md"
  # 마감이 있으면 SFT와 학습 전 평가를 이 컴퓨터에서 할 시간(RESERVE_HOURS)을 남기고 답 모으기를
  # 끝낸다. 풀지 못한 문제는 GRPO에 그대로 남는다.
  local until=()
  if [[ -n $TIEOUT_DEADLINE ]]; then
    until=(--until "$(python3 -c 'import sys, datetime as d
print((d.datetime.fromisoformat(sys.argv[1]) - d.timedelta(hours=float(sys.argv[2]))).isoformat())' \
      "$TIEOUT_DEADLINE" "$RESERVE_HOURS")")
  fi
  if grep -q '"sft": true' "$plan/plan.json"; then
    # 본 학습은 며칠에 걸쳐 멈췄다 이어 하므로 최대 시간은 멈춘 단계를 가려내는 데만 쓴다.
    # 먼저 모든 문제를 2번씩 푼다. MAPPING_FIRST 파일이 있으면 매핑부터 푼다(멈췄다 다시 시작해도
    # 이미 저장한 답은 그대로 이어 쓴다).
    local first=(sample-train sample-mapping)
    [[ -f MAPPING_FIRST ]] && first=(sample-mapping sample-train)
    local name
    for name in "${first[@]}"; do
      if [[ $name == sample-train ]]; then
        # shellcheck disable=SC2046
        gpu_stage sample-train 14d $PY training.sample $MAIN/train.jsonl $RUNS/sample-train \
          $(cat "$plan/sample-train.args") "${until[@]}" || return
      elif [[ -f $plan/sample-mapping.args ]]; then
        # shellcheck disable=SC2046
        gpu_stage sample-mapping 14d $PY training.sample $MAPPING/train.jsonl $RUNS/sample-mapping \
          $(cat "$plan/sample-mapping.args") "${until[@]}" || return
      fi
    done
    # 두 번 다 맞힌 문제만 2번 더 푼다. 네 번 모두 맞힌 문제만 쉽다고 보고 GRPO에서 뺀다.
    stage more 10m $PY training.plan $RUNS --more || return
    local length
    length=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["max_completion_length"])' \
      "$plan/plan.json")
    if [[ -s $plan/more.jsonl ]]; then
      gpu_stage sample-more 7d $PY training.sample $plan/more.jsonl $RUNS/sample-more \
        --answers 2 --max-tokens "$length" "${until[@]}" || return
    fi
    if [[ -s $plan/more-mapping.jsonl ]]; then
      gpu_stage sample-mapping-more 7d $PY training.sample $plan/more-mapping.jsonl \
        $RUNS/sample-mapping-more --role "항목 매핑" --answers 2 --max-tokens "$length" \
        "${until[@]}" || return
    fi
    # 답을 모두 맞힌 문제는 GRPO에서 배울 것이 없어 빼고 단계 수를 다시 정한다.
    # 끝까지 쓴 답이 적은 원인의 문제는 long.jsonl에 모은다.
    stage refine 10m $PY training.plan $RUNS --refine || return
    if [[ -s $plan/long.jsonl ]]; then
      gpu_stage sample-long 7d $PY training.sample $plan/long.jsonl $RUNS/sample-long \
        --answers 4 --max-tokens 32768 "${until[@]}" || return
    fi
  fi
  # 여기까지는 모델을 바꾸지 않아 되돌릴 수 있다. plan.md를 사람이 확인한 뒤
  # bash run.sh go 로 풀이 예시 학습과 GRPO를 시작한다. bash run.sh auto 로 시작했으면
  # plan.md의 "자동 진행 기준"을 모두 넘을 때 확인 없이 잇는다.
  if [[ ! -f state/plan-approved ]] && (( AUTO )) &&
    grep -q '"auto_ok": true' "$plan/plan.json"; then
    say "자동 진행 기준을 모두 넘었습니다. 확인 없이 풀이 예시 학습으로 넘어갑니다."
    touch state/plan-approved
  fi
  if [[ ! -f state/plan-approved ]]; then
    say "확인 지점에서 멈췄습니다. $plan/plan.md 를 보낸 뒤, 확인이 끝나면 bash run.sh go 로 잇습니다."
    STOPPED_FOR_REVIEW=1
    return 0
  fi
  if grep -q '"sft": true' "$plan/plan.json"; then
    gpu_stage sft 7d $PY training.sft $CONFIGS/sft.yaml $plan/sft.yaml || return
    adapter=(--adapter $RUNS/sft/adapter)
  fi
  # 평가도 GRPO와 같은 답 길이 상한으로 한다(main-grpo.yaml, 없으면 plan.json).
  local length
  length=$(sed -n 's/^ *max_completion_length: \([0-9]*\).*/\1/p' $CONFIGS/main-grpo.yaml 2> /dev/null)
  [[ -n $length ]] ||
    length=$(sed -n 's/.*"max_completion_length": \([0-9]*\).*/\1/p' "$plan/plan.json")
  evaluate eval-base "$length" || return
  compare compare-base "$length" || return
  if (( ${#adapter[@]} )); then
    evaluate eval-sft "$length" "${adapter[@]}" || return
  fi
  # 생성 방식(vLLM 또는 느린 방식)은 plan/grpo.yaml이 정한다.
  gpu_stage grpo 30d $PY training.grpo train $CONFIGS/pilot.yaml $CONFIGS/local-fast.yaml \
    $plan/grpo.yaml $CONFIGS/main-grpo.yaml || return
  # 정기 평가에서 점수가 가장 높았던 어댑터로 잰다. 평가가 한 번도 없었으면 마지막 것.
  local final=$RUNS/main/best-adapter
  [[ -d $final ]] || final=$RUNS/main/adapter
  evaluate eval-final "$length" --adapter "$final" || return
  compare compare-final "$length" --adapter "$final" || return
  # 학습 전후 평가의 첫 답을 1,110문제 비교 모양으로 옮긴다(GPU를 쓰지 않음).
  stage same-1110 10m bash -c "$PY training.first_answers $RUNS eval-base $RUNS/same-1110/before.jsonl &&
    $PY training.first_answers $RUNS eval-final $RUNS/same-1110/after.jsonl" || return
  if [[ -f $FLOW ]]; then
    gpu_stage flow-base 1d $PY training.ask $FLOW $RUNS/flow-base || return
    gpu_stage flow-final 1d $PY training.ask $FLOW $RUNS/flow-final --adapter "$final" || return
  fi
  # 모델이 고른 범위 차이 묶음 전체 측정(학습에 쓰지 않음). 본 학습을 늦추지
  # 않도록 마지막에 한다.
  if [[ -f $COVERAGE ]]; then
    gpu_stage coverage 24h bash training/local/measure_coverage.sh $COVERAGE result/coverage
  fi
}

# 학습 중 최고점 고르기에 쓰지 않은 문제(data/training/final/)로 학습 전과 마지막 모델을 한 번씩
# 비교한다. 파일 이름이 mapping-으로 시작하면 매핑, 아니면 원인 추정 문제다.
compare() {
  local name=$1 length=$2 file kind role
  shift 2
  for file in data/training/final/*.jsonl; do
    [[ -f $file ]] || continue
    kind=$(basename "$file" .jsonl)
    role="원인 추정"
    [[ $kind == mapping-* ]] && role="항목 매핑"
    same_length "$name-$kind" "$length"
    gpu_stage "$name-$kind" 1d $PY training.sample "$file" "$RUNS/$name-$kind" \
      --role "$role" --answers 1 --max-tokens "$length" "$@" || return
  done
}

# 답 길이 상한이 다른 평가 답은 섞지 않는다. 상한이 적혀 있지 않거나 다르면 처음부터 다시 잰다
# (옮기기 전 plan.json의 상한으로 잰 답).
same_length() {
  local name=$1 length=$2
  [[ $(cat "$RUNS/$name/max-tokens" 2> /dev/null) == "$length" ]] && return 0
  rm -rf "${RUNS:?}/$name" "state/$name.done"
  mkdir -p "$RUNS/$name" && echo "$length" > "$RUNS/$name/max-tokens"
}

# 평가 문제를 역할마다 4번씩 푼다. 매핑 문제가 있으면 따로 잰다.
evaluate() {
  local name=$1 length=$2
  shift 2
  same_length "$name" "$length"
  gpu_stage "$name" 1d $PY training.sample $MAIN/eval.jsonl $RUNS/$name \
    --answers 4 --max-tokens "$length" "$@" || return
  if [[ -f $MAPPING/eval.jsonl ]]; then
    same_length "$name-mapping" "$length"
    gpu_stage "$name-mapping" 1d $PY training.sample $MAPPING/eval.jsonl $RUNS/$name-mapping \
      --role "항목 매핑" --answers 4 --max-tokens "$length" "$@" || return
  fi
  # 서비스와 같은 후보 수로 만든 매핑 평가. 위 평가와 점수를 섞지 않고 따로 적는다.
  if [[ -f $MAPPING/eval-service.jsonl ]]; then
    same_length "$name-service" "$length"
    gpu_stage "$name-service" 1d $PY training.sample $MAPPING/eval-service.jsonl \
      $RUNS/$name-service --role "항목 매핑" --answers 4 --max-tokens "$length" "$@" || return
  fi
}

STOPPED_FOR_REVIEW=0
case $MODE in
  pilot) pilot || failed=1 ;;
  main) main_run || failed=1 ;;
  go) touch state/plan-approved && main_run || failed=1 ;;
  auto) AUTO=1 && main_run || failed=1 ;;
  *) stop "모르는 명령입니다: $MODE (bash run.sh, bash run.sh main, bash run.sh auto, bash run.sh go)" ;;
esac
if (( LATE )); then
  say "마감 시각($TIEOUT_DEADLINE)에 맞춰 저장하고 멈췄습니다. 옮길 묶음을 만듭니다."
  $PY training.carry pack "$ROOT" carry.zip || exit 1
  if [[ -d $WINDOWS ]] && cp carry.zip "$WINDOWS/carry.zip"; then
    say "옮길 파일: $WINDOWS/carry.zip (윈도우에서는 C:\\tieout-pilot\\carry.zip)"
  else
    say "옮길 파일: $ROOT/carry.zip"
  fi
  exit 0
fi
if (( STOPPED_FOR_REVIEW && failed == 0 )); then
  say "확인 지점까지 끝났습니다. 결과 파일을 보내 주세요."
  exit 0
fi

(( failed == 0 )) && say "모두 끝났습니다." || say "끝나지 않은 단계가 있습니다. 결과 파일을 보내 주세요."
exit "$failed"
