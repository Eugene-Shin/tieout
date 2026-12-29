# 서비스 띄우기

서버 한 대에 컨테이너 여섯 개를 띄운다(`compose.yaml`). 모델 서버(vLLM)는 GPU가 있는 다른 서버에서 돈다.

| 컨테이너 | 하는 일 | 연결되는 곳 |
|---|---|---|
| `proxy` | HTTPS, 주소 나누기 | 밖, `web`, `api` |
| `web` | 화면 | `proxy`, `api`와 같은 안쪽 망. 밖으로 나가지 못함 |
| `api` | 로그인, 한도, 요청 등록, MCP | 밖(로그인 서비스), `db`, `reader` |
| `worker` | 공시 받기, 검증, 모델 호출 | 밖(OpenDART, 모델 서버), `db` |
| `reader` | 공시 전 파일을 열어 검증 | `api`만. 밖으로 나가는 길, 인증키, DB 비밀번호가 없음 |
| `db` | PostgreSQL | `api`, `worker` |

`db`를 뺀 컨테이너는 디스크를 읽기 전용으로 쓰고 관리자 권한이 없다. 밖에 여는 포트는 `proxy`의 80과 443뿐이다.

## 처음 띄우기

1. 도메인이 서버를 가리키게 하고 80과 443을 연다. 인증서는 `proxy`가 받는다.
2. `cp .env.example .env && chmod 600 .env` 뒤에 값을 채운다. 비밀번호 세 개는 서로 다르게 만든다.
3. `docker compose up -d --build`
4. `docker compose ps`와 `docker compose logs worker`로 "워커 시작"을 확인한다. 회사 목록을 받는 동안에는 회사 이름으로 찾을 수 없다.

예시 공시는 워커가 처음 켜질 때 받아 검증한다. 로컬에서는 `TIEOUT_DOMAIN=localhost`로 띄우면 `proxy`가 스스로 만든 인증서를 쓴다.

## 로그인

세 곳 모두 되돌아올 주소를 `https://도메인/login/oauth2/code/이름`으로 등록한다. 이름은 `naver`, `kakao`, `google`이다. 키를 넣지 않은 곳은 버튼이 나오지 않는다. 카카오는 OpenID Connect를 켠다. 이메일과 이름은 요청하지 않는다.

## AI 분석

- `TIEOUT_MODEL`과 `TIEOUT_MODEL_URL`, `TIEOUT_MODEL_KEY`를 넣고 `TIEOUT_MODEL_MONTHLY_USD`를 0보다 크게 두어야 켜진다.
- 한 달 지출은 `TIEOUT_MODEL_HOURLY_USD`(GPU 한 시간 값)에 모델이 돈 시간을 곱해 센다. GPU를 켜 둔 채 놀린 시간은 세지 않으므로, GPU를 빌린 곳에도 지출 한도를 건다.
- 모델 서버는 워커의 주소에서만 닿게 막고 인증키를 건다.

## 운영

- 올리기: `git pull && docker compose up -d --build`. DB 구조는 `api`가 켜질 때 바꾼다. 처리하던 검증은 새 워커가 다시 잡는다.
- 받는 보고서를 줄이려면 `TIEOUT_REPORTS`에 받을 것만 쉼표로 적는다(`ANNUAL`, `HALF`, `Q1`, `Q3`). 적지 않으면 모두 받는다.
- 백업: `docker compose exec -T db pg_dump -U postgres -Fc tieout > tieout.dump`. 계정과 검증 결과가 들어 있으므로 서버 밖에 암호를 걸어 둔다. 받아 둔 공시(`filings`)는 다시 받을 수 있다.
- 로그에는 공시 전 파일의 이름과 내용, 인증키를 남기지 않는다. 본문에서 찾지 못한 것이 있으면 `reader`의 로그에 무엇을 못 찾았는지 종류만 남긴다("본문에서 찾지 못함").
- `TIEOUT_TOKEN_KEY`를 바꾸면 저장된 네이버·카카오·Google 갱신 토큰을 읽지 못해, 탈퇴할 때 그쪽 연결을 끊지 못한다.
