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
- 한도와 안내에 쓰는 이름
  - `TIEOUT_MODEL_DAILY`: 서비스 전체에서 하루에 받는 AI 분석의 수. 적지 않으면 1,000건이다.
  - `TIEOUT_MODEL_PROVIDER`: 공시 내용을 받는 외부 회사의 이름. 화면에 "테스트 중"이라는 말과 함께 어디로 전송되는지 나온다. `models.yaml`에 `external: true`인 모델인데 비어 있으면 워커가 켜지지 않는다.
  - `TIEOUT_MODEL_QUESTIONS`: 공시 하나에 묻는 질문의 수. 적지 않으면 100개, 0이면 모두 묻는다. 결과를 바꿀 수 있는 질문(원인, 감사보고서, 한 기간만 맞는 주석)부터 묻고, 묻지 않은 항목은 "검증 불가"로 둔다.
  - `TIEOUT_MODEL_NOTES`: 주석에서 짝을 찾지 못한 항목도 묻는지. 기본은 켜짐이고, `false`이면 묻지 않고 "검증 불가"로 둔다. 감사보고서에서 찾지 못한 항목은 이 값과 관계없이 묻는다. 바꾸면 저장된 결과를 쓰지 않고 다시 검증한다.
  - `TIEOUT_MODEL_TOKENS_PER_MINUTE`: 모델 서버의 분당 입력 토큰 한도. 넘지 않게 쉬면서 묻고, 거절되거나 버린 답도 한도에 넣는다. 공시와 공시 전 파일의 모든 분석이 함께 지킨다. 워커를 여러 대 띄우면 대수로 나눠 적는다. 적지 않거나 0이면 제한하지 않는다.
  - `TIEOUT_MODEL_AT_ONCE`: 함께 묻는 질문의 수. 적지 않으면 1개다.
- 받은 답은 바로 DB에 저장한다. 10분이 지나거나 모델 서버가 계속 거절하면 대기열의 다른 분석 뒤로 보내고, 차례가 오면 멈춘 곳부터 이어서 한다. 세 번 잇달아 답을 하나도 받지 못하면 그만두고 이유와 다시 시도 버튼을 보인다. 중간에 끊긴 분석을 다시 요청해도 받은 답은 다시 묻지 않는다. 답은 30일 뒤에 지운다.
- 무료 Gemini API로 띄울 때: `TIEOUT_MODEL=gemma-4-26b-a4b-gemini`, `TIEOUT_MODEL_KEY=키`, `TIEOUT_MODEL_PROVIDER=Google`, `TIEOUT_MODEL_HOURLY_USD=0`, `TIEOUT_MODEL_MONTHLY_USD=1`. `TIEOUT_MODEL_URL`은 비운다. 돈이 들지 않아 지출 한도로는 막히지 않으므로 `TIEOUT_MODEL_DAILY`를 정하고, 분당 한도(2026년 12월에 16,000토큰으로 확인)에 맞춰 `TIEOUT_MODEL_TOKENS_PER_MINUTE=14000`, `TIEOUT_MODEL_AT_ONCE=5`로 둔다.
- 모델 서버가 붐비거나 분당 한도에 걸리면 워커가 서버가 알려 준 시간만큼 기다렸다가 다시 묻는다. 서버의 하루 한도가 차면 기다리지 않고 코드 검증 결과만 보여 주며, 그 계정의 하루 횟수에서 빼지 않는다.
- 직접 띄운 모델 서버는 워커의 주소에서만 닿게 막고 인증키를 건다.

## 운영

- 올리기: `git pull && docker compose up -d --build`. DB 구조는 `api`가 켜질 때 바꾼다. 처리하던 검증은 새 워커가 다시 잡는다.
- AI 앱 연결(MCP)은 `TIEOUT_APPS=true`일 때만 열린다. 적지 않으면 `/mcp`와 앱이 쓰는 인가 주소가 모두 404로 답하고 계정 화면에도 보이지 않는다.
- 이용약관 동의와 공시 전 파일의 AI 분석 동의는 `consent` 표에 계정, 시각, 종류, 문구 버전만 남긴다. 문구를 바꾸면 `Consents.java`와 `web/src/lib/operator.ts`의 버전을 함께 올린다. 파일 분석의 동의 문구에는 받는 회사가 Google로 적혀 있어, 다른 외부 회사로 바꾸고 켜면 워커가 켜지지 않는다.
- 운영 화면(`/admin`)은 지정한 계정(`operator` 표)이 `TIEOUT_OPERATOR_KEY`로 만든 인증번호를 넣어야 열린다([운영 화면 열기](deploy.md#운영-화면-열기)). 한 일은 `operator_log`에 3년 동안 남는다.
- 화면을 열 때마다 `visit` 표에 IP 주소, 화면의 종류, 들어온 사이트의 도메인, 홍보 링크의 `utm_source`·`utm_medium`·`utm_campaign`, 기기 종류, 나라를 적고 3개월 뒤에 지운다. 계정과 잇지 않고, 접수번호·검색어·주소의 뒷부분은 적지 않는다. 나라는 서버가 받아 둔 목록(`blocked.sh`)에서 찾아 IP를 밖으로 보내지 않는다. 적는 것을 바꾸면 개인정보 처리방침도 함께 바꾼다.
- 기능을 쓴 수는 날마다 `daily_count`에, 계정마다 `account_use`에 더한다. 검증과 AI 분석은 `request`에 있어 계정 쪽에는 다시 적지 않는다. 무엇을 검증했는지, 올린 파일의 이름과 내용은 적지 않는다. 계정을 지우면 `daily_count`만 남는다. 공시별 AI 분석이 걸린 시간과 계정별 수는 남아 있는 요청으로 센다.
- 약관 변경, 이용 제한, 장애 같은 알림은 `notice` 표에 넣으면 모든 화면 위에 보인다. `account_id`를 비우면 모두에게, 적으면 그 계정에만 보인다. `link`에는 `/terms`처럼 우리 화면만 적는다.
  ```sql
  INSERT INTO notice (title, body, link, shown_from, shown_until)
  VALUES ('2027년 2월 1일부터 이용약관이 바뀝니다.', '바뀌는 내용: …', '/terms', '2027-01-01 00:00+09', '2027-02-08 00:00+09');
  ```
- 약관을 어긴 계정은 `account.suspended_until`에 끝나는 시각을 넣어 정지한다. 그때까지 새 검증, 파일 올리기, AI 분석을 거절하고, 저장된 결과를 보거나 계정을 지우는 것은 막지 않는다. 이미 맡긴 분석은 끝까지 한다. 지우고 다시 가입해도 정지는 이어진다. 약관 제12조에 따라 이유, 기간, 이의를 제기하는 방법을 그 계정에 알리는 `notice`를 함께 넣는다.
  ```sql
  UPDATE account SET suspended_until = now() + interval '30 days' WHERE id = '계정';
  -- 풀기. 끝나는 시각이 같은 것이 한 정지다. 지웠거나 해제한 로그인에 남긴 것까지 함께 푼다.
  WITH lifted AS (SELECT suspended_until AS until FROM account WHERE id = '계정'),
       kept AS (UPDATE deleted_usage SET suspended_until = NULL FROM lifted WHERE suspended_until = until)
  UPDATE account SET suspended_until = NULL FROM lifted WHERE suspended_until = until;
  ```
- `TIEOUT_DRAFT_ANALYSIS=true`이면 공시 전 파일도 이용자가 파일마다 동의할 때 AI로 분석한다. 파일은 `reader`에서 지우고, 뽑은 질문만 `worker`가 모델에 보낸다. 질문과 답은 `worker`의 메모리에만 있어 다시 띄우면 사라진다.
- `TIEOUT_SERVER_LOCATION`에 서버가 있는 곳을 적는다(예: `호주 시드니`). 공시 전 파일을 올리기 전에 어디로 전송되는지 알리고, 확인란을 체크해야 올릴 수 있다. 서버를 옮기면 함께 바꾼다.
- 받는 보고서를 줄이려면 `TIEOUT_REPORTS`에 받을 것만 쉼표로 적는다(`ANNUAL`, `HALF`, `Q1`, `Q3`). 적지 않으면 모두 받는다.
- 백업: `docker compose exec -T db pg_dump -U postgres -Fc tieout > tieout.dump`. 계정과 검증 결과가 들어 있으므로 서버 밖에 암호를 걸어 둔다. 받아 둔 공시(`filings`)는 다시 받을 수 있다.
- 로그에는 공시 전 파일의 이름과 내용, 인증키를 남기지 않는다. 본문에서 찾지 못한 것이 있으면 `reader`의 로그에 무엇을 못 찾았는지 종류만 남긴다("본문에서 찾지 못함").
- `TIEOUT_TOKEN_KEY`를 바꾸면 저장된 네이버·카카오·Google 갱신 토큰을 읽지 못해, 탈퇴할 때 그쪽 연결을 끊지 못한다.
