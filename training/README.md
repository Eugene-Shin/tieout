# training

시험 학습(검증 우선 RL)에 필요한 것만 있다. 실행 방법, 장비 조건, 비용은 `docs/pilot-training.md`에 있다.

- `problem.py` 학습 문제와 정답. 표는 `worker/verifier/table.py`, 질문과 답의 형식은 `worker/harness/prompt.py`의 것을 그대로 쓴다
- `mapping.py` 항목 매핑 문제와 정답. 만드는 방법과 결과는 `docs/mapping-problems.md`에 있다
- `inject/` 오류 주입기. 지금은 합계 표 하나에 오류 하나만 심는다
- `datasets/` 문제 만들기와 난이도 필터
- `rewards/` 보상 함수. `worker.verifier`를 그대로 쓴다
- `configs/` GRPO 설정
- `grpo.py` 난이도 측정과 학습 실행
- `quantized.py` 48GB 한 장에 싣기 위해 전문가 층만 4비트로 줄인다
- `speed.py` vLLM에 올린 4비트 26B의 생성 속도와 답 길이를 잰다
- `local/` GPU 한 장짜리 컴퓨터(WSL)에서 첫 측정을 하는 스크립트와 압축 파일 만들기

남은 것: 실제 정정공시의 오류 분포 반영(3주차), SFT, 생성 RL(4주차).
