# api

Spring Boot 백엔드. 검증 요청을 받아 PostgreSQL 대기열에 넣고 결과를 돌려준다. 공시를 읽고 계산하는 일은 하지 않는다. 그 일은 파이썬 워커가 한다.

```bash
createdb tieout_test && createuser tieout_worker   # 한 번만
./gradlew check                                    # Checkstyle, SpotBugs, 테스트
```

- 테스트는 실제 PostgreSQL 16을 쓴다. 주소는 `TIEOUT_TEST_DB_URL`로 바꾼다.
- 설정은 모두 `src/main/resources/application.yaml`의 환경 변수로 받는다.
- 새 주소는 `SecurityConfig`에 적어야 열린다.
