# Tieout

상장사 공시의 숫자 불일치를 찾는 공시 정합성 검증 에이전트. 모든 지적에 원문 위치, 규칙, 재계산 식을 붙인다.

> 개발 1주차. 지금은 DART XBRL의 계산 링크베이스에 선언된 합계와 정보보호 공시의 비율을 검증한다. 비율 검증은 아직 명령줄에 연결하지 않았다.

## 시작하기

Python 3.13과 [uv](https://docs.astral.sh/uv/)가 필요하다.

```sh
make setup
make check
```

OpenDART에서 받아 오는 명령은 환경 변수 `OPENDART_API_KEY`가 필요하다.

```sh
uv run tieout corps 삼성전자                 # 고유번호 찾기
uv run tieout fetch 20260310002820           # XBRL 원본 받기 (data/raw/opendart/)
uv run tieout relations <압축 파일>          # 계산 관계 목록
uv run tieout verify <압축 파일>             # 합계 검증. 오류가 있으면 종료 코드 1
```

## 판정

| 판정 | 뜻 |
|---|---|
| 오류 | A·B등급 규칙 위반. 비교한 항목이 모두 있다 |
| 불일치 가능성 | C등급 규칙 위반, 또는 합계가 맞지 않지만 세부 항목 일부가 없다 |
| 검토 필요 | D등급. 사람의 판단이 필요하다 |
| 검증 불가 | 비교할 항목이 없거나 쓸 수 없다. 숨기지 않고 센다 |

허용 오차는 [XBRL Calculations 1.1](https://www.xbrl.org/Specification/calculation-1.1/REC-2023-02-22/calculation-1.1-REC-2023-02-22.html)의 반올림 구간으로 계산한다. 백만원 단위 항목 2개를 더한 합계라면 ±1.5백만원이다.

## 한계

- 회계 처리의 적정성은 판단하지 않는다. 투자 추천이 아니다. 내부적으로 일관되게 조작된 숫자는 찾지 못한다.
- 정상 공시 300건 오탐 검사를 아직 하지 않았다. 그 전까지 판정은 시험 결과로만 본다.
- 실제 공시로 확인한 것은 삼성전자 2025 사업보고서 1건이다(계산 관계 120건 모두 일치). 다른 회사의 공시에서는 아직 시험하지 않았다.
- 세부 항목이 많은 합계는 허용 오차도 커서 작은 차이를 놓친다. 백만원 단위 항목 20개면 ±10.5백만원이다.
- 회계 전문가 검수를 받지 않았다. 규칙의 출처를 공식 문서로 한정한다.

## 구조

| 경로 | 내용 | 상태 |
|---|---|---|
| `rules/` | 규칙 YAML | 5개 |
| `worker/collectors/` | OpenDART 수집기 | 동작 |
| `worker/parsing/` | XBRL, KISA Excel 파서 | 본문 숫자와 계산 관계, 정보보호 공시 |
| `worker/verifier/` | 규칙 엔진. 산술은 여기서만 한다 | 계산 관계, 정보보호 비율 |
| `worker/normalize/`, `worker/harness/`, `worker/mcp_server/` | 정규화, 하네스, MCP | 예정 |
| `api/`, `web/`, `training/`, `eval/` | Spring Boot, Next.js, 학습, 평가 | 예정 |
