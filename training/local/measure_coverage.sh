#!/bin/bash
# 모델이 고른 줄 묶음의 효과를 이 컴퓨터에서 모두 잰다(docs/harness.md). 학습에는 쓰지 않는다.
#
#   bash training/local/measure_coverage.sh 질문.jsonl 결과폴더 [모델]
#
# vLLM 서버를 잠시 띄우고, 다 재거나 멈추면 끈다. 다시 실행하면 답하지 않은 질문만 묻는다.
# 처음에는 서비스와 같은 상한(models.yaml의 local)으로 묻고, 답이 잘린 질문만 32,768토큰까지 다시
# 묻는다. run.sh의 stage 안에서 불러도 된다. GPU가 비어 있어야 한다.
set -uo pipefail
questions=$1 out=$2 model=${3:-RedHatAI/gemma-4-26B-A4B-it-NVFP4}
bin=${TIEOUT_BIN:-.venv/bin}
url=http://localhost:8000
longer=32768
# 질문이 들어갈 자리. 가장 긴 질문도 이보다 짧다.
room=4096

mkdir -p "$out" || exit 1
if curl -s -o /dev/null "$url"; then
  echo "8000번 포트를 다른 프로그램이 쓰고 있습니다."
  exit 1
fi
# 이름과 생각 분리 설정은 worker/harness/models.yaml의 local과 맞춘다.
"$bin/vllm" serve "$model" --host 127.0.0.1 --port 8000 --served-model-name tieout \
  --reasoning-parser gemma4 --max-model-len $((longer + room)) --gpu-memory-utilization 0.9 \
  > "$out/server.log" 2>&1 &
server=$!
trap 'kill "$server" 2> /dev/null; wait "$server" 2> /dev/null' EXIT
trap 'exit 130' INT TERM

# 모델을 올리는 데 몇 분 걸린다. 30분이 넘으면 멈춘 것으로 본다.
for _ in $(seq 360); do
  curl -sf -o /dev/null "$url/health" && break
  kill -0 "$server" 2> /dev/null || break
  sleep 5
done
if ! curl -sf -o /dev/null "$url/health"; then
  echo "vLLM 서버가 뜨지 않았습니다. $out/server.log 를 확인해 주세요."
  tail -n 20 "$out/server.log"
  exit 1
fi
"$bin/python" -m training.measure_coverage ask "$questions" "$out/answers.jsonl" \
  --model local --workers 16 --longer $longer | tee "$out/summary.txt"
exit "${PIPESTATUS[0]}"
