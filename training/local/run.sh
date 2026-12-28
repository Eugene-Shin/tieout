#!/bin/bash
# GPU 한 장(48GB)짜리 컴퓨터의 WSL Ubuntu에서 첫 측정을 한다.
#
#   시작, 이어 하기: bash run.sh      끝난 단계는 건너뛴다.
#   멈추기:          Ctrl+C          언제든 괜찮다.
#   지우기:          rm -rf ~/tieout-pilot
#
# 모든 파일은 이 폴더 안에만 만든다. 관리자 권한을 쓰지 않고 시스템 설정과 드라이버를 바꾸지 않는다.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1
ROOT=$PWD
PATH=$PATH:/usr/lib/wsl/lib

UV_VERSION=0.11.32
SMALL_MODEL=google/gemma-4-E2B-it
MODEL=google/gemma-4-26B-A4B-it
FAST_MODEL=RedHatAI/gemma-4-26B-A4B-it-NVFP4
CONFIGS=training/configs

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

train() { .venv/bin/python -m training.grpo train "${@/#/$CONFIGS/}"; }

speed() { .venv/bin/python -m training.speed "$@"; }

gpu_stage() { [[ -f state/$1.done ]] || gpu_is_free || return; stage "$@"; }

pack() {
  [[ -d result ]] || return
  {
    gpu
    uname -r
    grep -E '^(MemTotal|MemAvailable|SwapTotal)' /proc/meminfo
    echo "cpu $(nproc)"
  } > result/computer.txt 2>&1
  for run in data/training/runs/*/; do
    [[ -d $run ]] || continue
    mkdir -p "result/$(basename "$run")"
    cp "$run"/*.json "$run"/*.jsonl "result/$(basename "$run")/" 2> /dev/null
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

export -f install download train speed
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
stage install 2h bash -c install || exit 1

# 작은 모델은 vLLM까지 포함한 전체 과정이 이 버전들로 도는지 본다. 실패해도 26B는 잰다.
stage download-small 3h bash -c "download $SMALL_MODEL" &&
  gpu_stage small 1h bash -c 'train pilot.yaml local-small.yaml' || failed=1

# 26B는 먼저 짧게 돌려 보고, 되면 실제 길이로 잰다.
stage download-26b 12h bash -c "download $MODEL" &&
  gpu_stage quick 1h bash -c 'train pilot.yaml local-48gb.yaml local-quick.yaml' &&
  gpu_stage measure 4h bash -c 'train pilot.yaml local-48gb.yaml local-measure.yaml' || failed=1

# 생성이 느려서, vLLM용으로 줄인 26B로 속도와 답 길이를 잰다.
RUNS=data/training/runs
if stage download-fast 6h bash -c "download $FAST_MODEL"; then
  gpu_stage answers 2h bash -c "speed answers $RUNS/speed $RUNS/measure/adapter" || failed=1
  gpu_stage sleep 1h bash -c "speed sleep $RUNS/speed" || failed=1
else
  failed=1
fi

(( failed == 0 )) && say "모두 끝났습니다." || say "끝나지 않은 단계가 있습니다. 결과 파일을 보내 주세요."
exit "$failed"
