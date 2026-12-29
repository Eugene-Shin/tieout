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
- 처음 보는 로그인은 새 계정을 만들지, 쓰던 계정에 연결할지 고른 뒤에 저장한다. 이메일로 합치지 않는다.
- 갱신 토큰은 연결을 해제할 때 그 서비스에 알리는 데에만 쓴다.

## 앱 연결

다른 앱(MCP 클라이언트)이 이용자의 허락을 받아 그 계정으로 검증을 요청하게 하는 OAuth 2.1 인가 서버다(`tieout.connect`).

- 앱을 미리 등록받지 않는다. `client_id`로 온 https 주소의 설명 문서([Client ID Metadata Document](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/client-registration))를 읽는다. 동적 등록(DCR)은 지원하지 않는다.
- 설명 문서는 로그인한 사람이 연결을 시작할 때만 읽고, 공개된 인터넷 주소가 아니면 열지 않는다.
- 권한은 `read`(내 검증 목록과 결과 보기)와 `verify`(검증과 AI 분석 요청) 둘이다. 이용자가 화면에서 하나만 허용할 수도 있다. 계정을 바꾸거나 지우는 권한은 없다.
- 돌아갈 주소는 설명 문서에 적힌 것과 똑같아야 한다. 이용자의 컴퓨터에서 도는 앱(`localhost`, `127.0.0.1`)만 포트를 견주지 않는다([RFC 8252 7.3](https://www.rfc-editor.org/rfc/rfc8252#section-7.3)).
- 연결할 때마다 `/connect` 화면에서 허락을 받는다. 접근 토큰은 15분, 갱신 토큰은 30일이고 쓸 때마다 바뀐다. 이미 쓴 갱신 토큰이 다시 오면 그 연결을 끊는다. DB에는 해시만 남긴다.

## 한도

모두 `application.yaml`의 `tieout.*`에서 환경 변수로 바꾼다. AI 분석은 로그인한 사람만 쓰고, `TIEOUT_MODEL_MONTHLY_USD`를 넣기 전에는 꺼져 있다.
