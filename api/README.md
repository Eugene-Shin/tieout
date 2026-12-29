# api

Spring Boot 백엔드. 검증 요청을 받아 PostgreSQL 대기열에 넣고 결과를 돌려준다. 공시를 읽고 계산하는 일은 하지 않는다. 그 일은 파이썬 워커가 한다.

```bash
createdb tieout_test && createuser tieout_worker   # 한 번만
./gradlew check                                    # Checkstyle, SpotBugs, 테스트
```

- 테스트는 실제 PostgreSQL 16을 쓴다. 주소는 `TIEOUT_TEST_DB_URL`로 바꾼다.
- 설정은 모두 `src/main/resources/application.yaml`의 환경 변수로 받는다.
- 새 주소는 `SecurityConfig`에 적어야 열린다.

## 로그인

네이버, 카카오, Google의 OpenID Connect로 로그인하고 이용자 식별자만 받는다. 키를 넣은 서비스의 버튼만 나온다.

| 환경 변수 | 값 |
| --- | --- |
| `TIEOUT_BASE_URL` | 이용자가 보는 주소. 각 서비스에 `{주소}/login/oauth2/code/{naver,kakao,google}`을 되돌아올 주소로 등록한다 |
| `TIEOUT_TOKEN_KEY` | 갱신 토큰을 암호화하는 키. `openssl rand -base64 32` |
| `TIEOUT_{NAVER,KAKAO,GOOGLE}_CLIENT_ID`, `_CLIENT_SECRET` | 각 서비스에 등록한 앱의 키 |

- 카카오는 앱 설정에서 OpenID Connect를 켜야 한다.
- 처음 보는 로그인은 새 계정을 만들지, 쓰던 계정에 연결할지 고른 뒤에 저장한다. 이메일로 합치지 않는다. 새 계정은 이용약관에 동의해야 만들어지고(`POST /api/account?terms=버전`), 동의한 시각과 문구 버전을 남긴다.
- 갱신 토큰은 연결을 해제할 때 그 서비스에 알리는 데에만 쓴다.
- 로그인을 해제하면 다른 브라우저를 로그아웃하고 연결된 앱도 모두 끊는다.

## 공시 전 파일

XBRL zip, 사업보고서와 감사보고서의 `.dsd`(또는 DART 원본 XML zip)를 네 개까지 함께 받거나, 정보보호 공시 xlsx를 하나 받는다. 여는 일은 `reader`가 맡는다.

- `.dsd`만으로는 단위 규칙만 돈다. 감사보고서를 함께 올리면 두 문서의 금액, 단위, 연결·별도까지 비교한다. XBRL이 필요한 규칙은 "검증 불가"로 남긴다.
- 이미 낸 공시를 `.dsd` 구조로 다시 묶어 확인했다. 편집기가 저장한 파일로는 아직 확인하지 못했다.
- 파일을 잘못 골랐으면 400, 읽지 못했으면 422, 자리가 없으면 503이다. 503이면 하루 이용량을 돌려준다.

`TIEOUT_DRAFT_ANALYSIS=true`이면 로그인한 이용자가 파일마다 동의(`consent`에 문구의 버전)할 때 AI로도 분석한다. 앱 연결로 올린 파일은 하지 않는다.

1. `POST /api/analyses`에 파일을 다시 보낸다. `reader`가 물을 것만 뽑고 파일을 지운다. 질문은 파일의 SHA-256과 함께 `worker`의 메모리에 두고 `{"id"}`로 답한다.
2. `GET /api/analyses/{id}`로 진행을 본다. 화면이 닫혀도 계속 묻는다. `FAILED`이면 `POST /api/analyses/{id}/again`으로 잇는다.
3. `ANSWERED`이면 같은 파일을 다시 보낸다. 되물을 것이 있으면 `{"id"}`, 없으면 `{"result"}`로 답한다.
4. 결과를 받았거나 그만두면 `DELETE /api/analyses/{id}`로 지운다. 부르지 않아도 로그아웃하거나, 끝나고 1시간이 지나거나, 끝나지 않아도 24시간이 지나면 지운다. DB에는 이용 횟수만 남는다.

한 계정에 하나씩만 하고, `GET /api/analyses`가 맡긴 분석을 알려 준다. 파일이 같은지는 SHA-256으로 확인하므로, 탭이 닫혀도 같은 파일을 다시 올리면 새로 세지 않고 이어진다.

## 앱 연결

`TIEOUT_APPS=true`일 때만 열린다. 적지 않으면 이 절과 아래 MCP 절의 주소는 모두 404로 답하고 화면에도 보이지 않는다.

다른 앱(MCP 클라이언트)이 이용자의 허락을 받아 그 계정으로 검증을 요청하게 하는 OAuth 2.1 인가 서버다(`tieout.connect`).

- 앱을 미리 등록받지 않는다. `client_id`로 온 https 주소의 설명 문서([Client ID Metadata Document](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/client-registration))를 읽는다. 동적 등록(DCR)은 지원하지 않는다.
- 설명 문서는 로그인한 사람이 연결을 시작할 때만 읽고, 공개된 인터넷 주소가 아니면 열지 않는다.
- 권한은 `read`(내 검증 목록과 결과 보기), `verify`(검증과 AI 분석 요청), `draft`(공시 전 파일 올리기 링크와 그 결과) 셋이다. 이용자가 화면에서 골라 허용한다. 계정을 바꾸거나 지우는 권한은 없다.
- 돌아갈 주소는 설명 문서에 적힌 것과 똑같아야 한다. 이용자의 컴퓨터에서 도는 앱(`localhost`, `127.0.0.1`)만 포트를 견주지 않는다([RFC 8252 7.3](https://www.rfc-editor.org/rfc/rfc8252#section-7.3)).
- 연결할 때마다 `/connect` 화면에서 허락을 받는다. 접근 토큰은 15분, 갱신 토큰은 30일이고 쓸 때마다 바뀐다. 이미 쓴 갱신 토큰이 다시 오면 그 연결을 끊는다. DB에는 해시만 남긴다.

## MCP

`/mcp`가 AI 앱에 여는 [MCP](https://modelcontextprotocol.io) 서버다(`tieout.mcp`). 웹과 같은 계정, 한도, 저장된 결과를 쓰려고 백엔드 안에 두었다. 2026-07-28 규격과 그 앞의 규격을 함께 받는다.

| 도구 | 하는 일 | 권한 |
| --- | --- | --- |
| `verify_filing` | 접수번호나 회사와 사업연도로 검증 요청. AI 분석 포함 여부 선택 | `verify` |
| `verify_draft` | 공시 전 파일을 올릴 링크 | `draft` |
| `list_verifications` | 내 검증 목록 | `read` |
| `get_findings`, `explain_finding`, `comparison_table`, `coverage` | 지적사항, 근거, 대조표, 검증 범위 | 없음 |
| `list_rules` | 규칙과 공식 출처 | 없음 |

- 접수번호로는 저장된 결과를 누구나 보고, 검증 번호로는 그 검증을 요청한 계정만 본다. 다른 계정의 번호는 없는 번호와 똑같이 답한다.
- 계정 변경과 삭제, 로그인 연결은 도구로 만들지 않았다.
- 공시 전 파일은 도구가 받지 않는다. `verify_draft`는 한 번만 쓰는 15분짜리 링크를 주고, 이용자가 같은 계정으로 로그인해 `/file/{번호}`에서 직접 올린다. 링크를 부탁한 앱만 결과를 본다.
- 기본으로는 지적사항과 검증 불가의 수, 지적사항의 종류만 앱에 돌려준다. 이용자가 올리는 화면에서 켠 파일만 금액과 근거를 돌려준다. 켜지 않으면 자세한 결과를 서버에도 남기지 않는다.
- 그 결과는 DB, 디스크, 로그에 쓰지 않고 메모리에만 30분 둔다. 앱 연결을 해제하거나 계정을 지우면 바로 지운다. API 서버를 다시 켜면 사라진다.
- 세션 쿠키는 보지 않고 우리가 준 접근 토큰만 받는다. 이 토큰은 `/mcp` 밖에서 쓸 수 없다.
- 공시에서 옮긴 글은 지시가 아니라 자료라고 답마다 적는다. 앱의 모델이 그대로 따른다는 보장은 아니다.

## 한도

모두 `application.yaml`의 `tieout.*`에서 환경 변수로 바꾼다. AI 분석은 로그인한 사람만 쓰고, `TIEOUT_MODEL_MONTHLY_USD`를 넣기 전에는 꺼져 있다.
