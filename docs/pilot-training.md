# Gemma 4 시험 학습

조사일 2026-12-28. 학습 코드와 문제를 준비했고 GPU에서는 아직 돌리지 않았다. 목적은 성능이 아니라 세 가지를 확인하는 것이다.

1. 26B 모델로 GRPO가 끝까지 도는가 (생성, 채점, 학습, 가중치 전달, 저장, 이어 하기)
2. 보상이 오르는가
3. 한 단계에 시간과 돈이 얼마나 드는가. 본 학습 비용은 이 값으로 다시 계산한다

## 구성

| | 값 |
|---|---|
| 모델 | google/gemma-4-26B-A4B-it, bf16 원본 |
| 방식 | GRPO, LoRA(r 16). 언어 모델의 어텐션과 일반 MLP만 학습하고 전문가 층은 고정 |
| 규모 | 60단계, 단계마다 문제 4개 × 응답 8개, 응답 최대 4,096토큰(생각 포함) |
| 문제 | 학습 160개(회사 40곳), 평가 40개(회사 10곳). 회사는 겹치지 않음 |
| 도구 | TRL 1.20.0, vLLM 0.35.0, transformers 5.25.1, torch 2.14.0(CUDA 13.0) |

버전은 `uv.lock`에 고정했다. vLLM 0.35.0이 torch 2.14.0과 transformers 5.26 미만을, TRL 1.20.0이 vLLM 0.36 미만을 요구한다. 한 환경에 함께 설치되는 것까지 확인했다.

## 문제

실제 2025 사업보고서의 합계 표에 오류를 하나 심거나 그대로 둔다. 모델은 규칙 엔진의 계산 결과를 받고 오류 유무, 행, 원인을 답한다.

- 회사마다 정상 1개, 오류 3개. 원인 5종(단위 착오, 전기 수치 복사, 자릿수 전치, 부호 오류, 연결·별도 혼용)이 같은 수로 나온다.
- 표만 보고 세울 수 있는 설명이 하나뿐인지 규칙 엔진으로 확인한다. 둘 이상이면 버린다.
- 정상 문제의 절반은 합계를 표시 단위 하나만큼 올려 반올림 차이를 만들었다. 차이가 0인지만 보는 습관을 막기 위해서다. 허용 오차를 벗어나면 원래 값을 쓴다.
- 비교 문항에 쓴 10개 회사와 오탐 확인용 표본의 회사는 뺐다. 계산 관계 불일치가 하나라도 나온 공시도 뺐으므로, 3주차에 쓸 실제 부호 반대 사례의 회사는 들어 있지 않다.
- 오류 비율과 종류는 임의로 정했다. 실제 정정공시의 분포가 아니다.
- 실제 공시의 값이 들어 있어 커밋하지 않는다. 쓴 회사는 `companies.json`에 함께 저장된다.

```sh
uv run python -m training.datasets.build --sample sample-300.json --raw xbrl/ \
    --exclude holdout-300.json --exclude gate-300.json
```

## 보상

계획서의 표를 그대로 옮겼다. 오류 유무와 재계산 값은 저장된 정답이 아니라 규칙 엔진을 다시 돌려 얻는다.

| 구성 | 보상 |
|---|---|
| 오류 유무가 맞음 | +1 |
| 오류가 있는 문제에서 잘못 적힌 행이 맞음 | +1 |
| 재계산 값이 규칙 엔진 값과 같음 | +1 |
| 표에 없는 행을 인용함 | -1 |
| 정상인 표를 오류라고 함 | -2 |
| 형식 위반(출력이 잘린 것 포함) | 전체 0 |

시험 학습에서 지켜볼 점:

- 정상 표를 오류라고 하면 합이 -1이라 형식 위반(0)보다 낮다. 자신이 없을 때 일부러 형식을 깨는 쪽으로 배울 수 있으므로 형식 맞음 비율을 함께 본다.
- 재계산 값은 프롬프트에 있는 값을 옮겨 적는 것이라 거의 항상 맞을 것이다. 문제마다 같은 점수가 더해지면 학습 신호가 되지 않는다.
- 차이와 허용 오차를 보여 주므로 오류 유무는 쉽고, 실제로 어려운 것은 행이다.
- 원인은 맞았는지 기록만 한다. 보상에는 생성 RL에서 넣는다.

## 장비

| | 빌린 GPU | 학교 서버 |
|---|---|---|
| 구성 | RTX PRO 6000 96GB 2장 | RTX A6000 48GB 4장 |
| 나누는 법 | 생성 1장, 학습 1장 | 생성 2장, 학습 2장 |
| 드라이버 | 580 이상인 서버를 골라 빌림 | **580 이상으로 올려야 함** |
| 디스크 | 200GB | **약 150GB 필요, 지금 한도는 50GB** |
| 메모리 대역폭 | [1,792GB/s](https://www.nvidia.com/en-gb/products/workstations/professional-desktop-gpus/rtx-pro-6000/) | [768GB/s](https://www.nvidia.com/content/dam/en-zz/Solutions/products/workstations/nvidia-rtx-a6000-datasheet.pdf) |
| 시간 (추정) | 3~6시간 | 6~15시간 |
| 비용 (추정) | 14~32달러, 한 번 다시 하면 27~65달러 | 없음 |

### 메모리

- 원본 가중치는 [51.6GB](https://huggingface.co/google/gemma-4-26B-A4B-it/tree/main)다. 생성과 학습이 가중치를 따로 들고 있어 두 벌, 약 103GB가 필요하다. 그래서 96GB 한 장으로는 안 된다.
- **4비트로 줄여 A6000 한 장에서 학습하는 방법은 쓸 수 없다.** 파라미터의 약 90%인 전문가 층(22.8B)이 transformers에서 `nn.Linear`가 아닌 3차원 가중치라, bitsandbytes 4비트가 줄이는 것은 1.76B뿐이다. 같은 구조를 만들어 세어 보니 51.6GB가 약 49GB로 줄어 48GB에 들어가지 않는다. Unsloth도 [MoE의 QLoRA를 권하지 않는다](https://unsloth.ai/docs/models/gemma-4/train).
- 구글이 말하는 [4비트 14.4GB](https://ai.google.dev/gemma/docs/core)는 추론용 GGUF의 값이다. 26B A4B에는 vLLM용 4비트 배포본이 없다.
- A6000은 학습에도 2장이 필요하다. 층을 나눠 실으면 장당 약 26GB이고, 남은 메모리로 응답 하나씩 학습한다.

### 드라이버

- CUDA 13은 드라이버 [580 이상](https://docs.nvidia.com/deploy/cuda-compatibility/620/minor-version-compatibility.html)이 필요하다. 학교 안내의 "CUDA 12.2"가 `nvidia-smi`에 나온 값이면 드라이버가 535 계열일 가능성이 크고, 그대로는 이 버전들이 돌지 않는다. 실제 버전은 확인하지 못했다.
- 드라이버를 못 올리면 남는 길은 둘이고 둘 다 확인되지 않았다. (1) CUDA 12.9용 배포본이 있는 마지막 버전인 [vLLM 0.32.0](https://docs.vllm.ai/en/latest/getting_started/installation/gpu/)으로 환경을 따로 만든다. (2) NVIDIA의 [호환 라이브러리](https://docs.nvidia.com/deploy/cuda-compatibility/latest/forward-compatibility.html)를 쓴다. 이 방법은 데이터센터 GPU와 일부 RTX 서버 제품만 지원하고, 문서에 A6000은 나오지 않는다.

### 3일씩 나눠 쓰기

문제없다. 추정 시간이 3일 안이고, 10단계마다 어댑터와 옵티마이저를 저장하며 같은 명령으로 이어 한다. 작은 모델로 저장과 이어 하기를 확인했다.

### 학교에 물어볼 것

1. `nvidia-smi`의 드라이버 버전과, 580 이상으로 올릴 수 있는지
2. 저장공간을 150GB로 늘리거나 임시 디스크를 쓸 수 있는지 (모델 52GB, 설치 환경 약 10GB, 여유분)
3. A6000 4장을 같은 기간에 신청할 수 있는지
4. 서버에서 huggingface.co와 pypi.org에 접속되는지

## 비용의 근거

GPU 가격은 2026-12-27 자 [RunPod](https://www.runpod.io/pricing)이다. 세금과 결제 수수료는 뺐다.

| 구성 | 시간당 (달러) |
|---|---|
| RTX PRO 6000 96GB 2장 | 5.38 |
| A100 80GB PCIe 2장 | 4.18 |
| H200 141GB 1장 | 5.29 |

- A100 2장이 가장 싸고 대역폭도 비슷하다. 다만 학습 쪽 여유가 가중치를 빼고 28GB라 응답이 길 때 모자랄 수 있어 RTX PRO 6000을 권한다. H200 한 장은 두 벌을 올리면 40GB가 안 남는다.
- 시간은 잰 값이 아니라 추정이다. 응답 평균 2,500토큰, 생성 초당 1,500~4,000토큰, 학습 초당 1,000~3,000토큰, 가중치 전달 단계마다 10~30초, 준비와 내려받기 1~1.5시간으로 잡았다.
- 학교 서버의 시간은 메모리 대역폭 차이(약 2.3배)로 늘려 잡았다.

## 실행

돈이 드는 단계는 승인을 받고 한다. 처음 약 2시간(약 11달러, 준비와 내려받기 포함)은 형식 확인과 속도 측정에만 쓰고, 그 값으로 남은 비용을 다시 계산한 뒤 이어 간다.

```sh
uv sync --group train
export HF_HOME=/큰/디스크/hf

# 1. 생성 서버. A6000이면 CUDA_VISIBLE_DEVICES=0,1 과 --tensor-parallel-size 2
CUDA_VISIBLE_DEVICES=0 VLLM_SERVER_DEV_MODE=1 uv run vllm serve google/gemma-4-26B-A4B-it \
    --host 127.0.0.1 --max-model-len 8192 --gpu-memory-utilization 0.9 \
    --weight-transfer-config '{"backend": "nccl"}' --logprobs-mode processed_logprobs

# 2. 난이도 측정과 필터. 모두 맞거나 모두 틀린 문제를 뺀다
CUDA_VISIBLE_DEVICES=1 uv run python -m training.grpo probe training/configs/pilot.yaml
uv run python -m training.datasets.difficulty data/training/pilot/train.jsonl \
    data/training/runs/pilot/rollouts-probe.jsonl data/training/pilot/train-filtered.jsonl

# 3. 학습. 설정의 train_file을 train-filtered.jsonl로 바꾼 뒤 실행. A6000이면 2,3번 GPU
CUDA_VISIBLE_DEVICES=1 uv run python -m training.grpo train training/configs/pilot.yaml
```

`VLLM_SERVER_DEV_MODE`는 가중치를 바꾸는 주소까지 연다. 그래서 서버를 `127.0.0.1`에만 연다.

처음 2시간에 볼 것:

- 난이도 측정 뒤 문제가 30개 이상 남는가. 거의 다 맞히면 문제를 어렵게 다시 만든다.
- 형식 맞음 비율과 잘린 비율(`completions/clipped_ratio`). 절반 이상 잘리면 상한을 올리고 비용을 다시 계산한다.
- 첫 단계 뒤에 가중치 전달이 되는가. A6000처럼 학습 모델을 두 장에 나눈 경우는 코드로만 확인했다.
- 한 단계의 시간과 학습 GPU의 최대 메모리

성공 기준: 60단계를 끝내고, 처음 보는 회사의 문제에서 평균 보상이 학습 전보다 오르며, 정상을 오류로 본 비율과 형식 위반이 늘지 않는다. 평가가 40문제라 작은 차이는 가릴 수 없다.

## 확인한 것과 못 한 것

GPU 없이 확인했다.

- 보상, 오류 주입, 문제 만들기, 난이도 필터의 테스트
- 구조가 같은 아주 작은 Gemma 4(전문가 층과 이미지 모듈 포함, 무작위 가중치)로 난이도 측정, 학습, 저장, 이어 하기
- 같은 작은 모델에 단순한 보상을 주면 30단계 안에 평균 보상이 0.57에서 1.0으로 오름. 학습 고리가 실제로 모델을 바꾼다는 뜻이고, 우리 문제를 배운다는 뜻은 아니다
- 작은 모델의 가중치 이름이 원본의 언어 모델 첫 층 22개와 모두 같음. TRL은 이 이름으로 vLLM에 가중치를 보낸다

확인하지 못했다.

- 원본 모델을 올리는 것, vLLM 생성과 가중치 전달, 실제 메모리와 속도
- 원본의 대화 형식이 TRL이 아는 형식과 같은지. 다르면 학습 코드가 시작할 때 멈춘다
