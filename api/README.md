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

## 한도

모두 `application.yaml`의 `tieout.*`에서 환경 변수로 바꾼다. AI 분석은 로그인한 사람만 쓰고, `TIEOUT_MODEL_MONTHLY_USD`를 넣기 전에는 꺼져 있다.
