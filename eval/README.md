# eval

평가 문제와 채점. 정상 공시 300건으로 하는 오탐 검사의 방법과 결과는 [docs/false-positive-check.md](../docs/false-positive-check.md)에 있다.

- `base_model/` 학습 후보 두 모델을 비교하는 문항 50개, 실행, 채점. 방법과 결과는 [docs/model-comparison.md](../docs/model-comparison.md). **문항의 일부 금액은 오류를 찾는 문제를 만들려고 일부러 바꾼 값이라 회사가 실제로 공시한 금액과 다르다.** 바꾼 행은 문항의 `changed`에 원래 값과 함께 적혀 있다
- `corrections/` 정정공시의 전후 짝을 모으고 바뀐 금액과 사유를 나눈다. `score.py`로 고치기 전 공시를 채점한다. 평가에만 쓰고 학습에는 쓰지 않는다. 방법과 분포는 [docs/correction-filings.md](../docs/correction-filings.md)
- `synthetic/` 정상 공시에 오류를 심어 유형별 문제와 초안 상황 문제를 만들고, 코드만으로 푼 점수와 모델을 비교한다. 방법과 결과는 [docs/synthetic-eval.md](../docs/synthetic-eval.md)
