# Tieout

상장사 공시의 숫자 불일치를 찾는 공시 정합성 검증 에이전트. 모든 지적에 원문 위치, 규칙, 재계산 식을 붙인다.

> 개발 1주차. 지금은 DART XBRL의 계산 링크베이스에 선언된 합계만 검증한다.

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
uv run tieout info <압축 파일>               # 보고서 종류, 택사노미 버전, 표준 이름이 없는 항목
uv run tieout verify <압축 파일>             # 합계 검증. 오류가 있으면 종료 코드 1
```

## 판정

| 판정 | 뜻 |
|---|---|
| 오류 | A·B등급 규칙 위반. 비교한 항목이 모두 있다 |
| 불일치 가능성 | C등급 규칙 위반. 또는 합계가 맞지 않지만 세부 항목 일부가 없거나, 부호만 바꾸면 맞거나, 모든 기간에서 어긋난다 |
| 검토 필요 | D등급. 사람의 판단이 필요하다 |
| 검증 불가 | 비교할 항목이 없거나 쓸 수 없다. 숨기지 않고 센다 |

허용 오차는 [XBRL Calculations 1.1](https://www.xbrl.org/Specification/calculation-1.1/REC-2023-02-22/calculation-1.1-REC-2023-02-22.html)의 반올림 구간으로 계산한다. 백만원 단위 항목 2개를 더한 합계라면 ±1.5백만원이다.

## 한계

- 회계 처리의 적정성은 판단하지 않는다. 투자 추천이 아니다. 내부적으로 일관되게 조작된 숫자는 찾지 못한다.
- 계산 관계 규칙은 사업보고서 600건에서 오탐이 0건이었다([기록](docs/false-positive-check.md)). 분기·반기보고서와 재현율은 아직 확인하지 않았다.
- 세부 항목이 많은 합계는 허용 오차도 커서 작은 차이를 놓친다. 백만원 단위 항목 20개면 ±10.5백만원이다.
- 2011 사업연도 사업보고서부터 읽는다. 2011년 분기·반기보고서와 그 이전 공시는 읽지 못한다([기록](docs/taxonomy-normalization.md)).
- 회계 전문가 검수를 받지 않았다. 규칙의 출처를 공식 문서로 한정한다.

## 구조

| 경로 | 내용 | 상태 |
|---|---|---|
| `rules/` | 규칙 YAML | 1개 |
| `worker/collectors/` | OpenDART 수집기 | 동작 |
| `worker/parsing/` | XBRL 파서 | 본문 숫자와 계산 관계 |
| `worker/verifier/` | 규칙 엔진. 산술은 여기서만 한다 | 계산 관계 |
| `taxonomies/` | 택사노미 버전별 매핑표와 옛 공시용 기본 계산 관계 | 9개 버전 |
| `worker/normalize/` | 항목 이름 표준화([기록](docs/taxonomy-normalization.md)) | 동작 |
| `worker/harness/`, `worker/mcp_server/` | 하네스, MCP | 예정 |
| `api/`, `web/`, `training/`, `eval/` | Spring Boot, Next.js, 학습, 평가 | 예정 |
