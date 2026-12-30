package tieout.verification;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import tieout.ApiTest;

@ApiTest
class StatusTest {

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    @Test
    void anEmptyServiceIsWell() {
        expect(200);
        assertThat(mvc.get().uri("/api/status")).bodyText().isEmpty();
    }

    @Test
    void aQueueNobodyTakesFromIsATrouble() {
        add(3, "QUEUED", "CODE", null, 0, "11 minutes", null);
        expect(503);
        // API가 바로 거절한 줄과 AI 분석이 끝난 것은 검증이 도는 증거가 아니다.
        add(1, "FAILED", "CODE", null, 0, "1 minute", "1 minute");
        add(1, "DONE", "MODEL", "MODEL", 1, "20 minutes", "1 minute");
        expect(503);
        // 워커가 다른 것을 끝내고 있으면 밀린 것일 뿐이다.
        add(1, "DONE", "CODE", "VERIFY", 1, "20 minutes", "1 minute");
        expect(200);
    }

    @Test
    void aNewRequestOrATurnedOffModelIsNoTrouble() {
        add(3, "QUEUED", "CODE", null, 0, "5 minutes", null);
        add(3, "QUEUED", "MODEL", null, 0, "5 hours", null);
        expect(200);
    }

    @Test
    void manyFailuresAreATrouble() {
        jdbc.sql("INSERT INTO filing VALUES ('20260318000001', '가상전자', '사업보고서')").update();
        jdbc.sql("""
                INSERT INTO verification (id, rcept_no, engine, issues, errors, unverifiable, result)
                VALUES (gen_random_uuid(), '20260318000001', '엔진', 0, 0, 0, '{}')
                """).update();
        // AI 분석을 기다리는 것도 검증은 된 것이다.
        add(5, "QUEUED", "MODEL", "VERIFY", 0, "20 minutes", null);
        jdbc.sql("UPDATE request SET verification_id = (SELECT id FROM verification)").update();
        add(4, "FAILED", "CODE", "VERIFY", 1, "20 minutes", "10 minutes");
        expect(200);
        add(1, "FAILED", "CODE", "FETCH", 3, "20 minutes", "10 minutes");
        expect(503);
        jdbc.sql("UPDATE request SET created_at = now() - interval '2 hours'").update();
        expect(200);
    }

    @Test
    void askingForAMissingFilingIsNoTrouble() {
        add(20, "FAILED", "CODE", "FETCH", 1, "20 minutes", "10 minutes");
        add(20, "FAILED", "CODE", null, 0, "20 minutes", "10 minutes");
        expect(200);
    }

    private void expect(int status) {
        assertThat(mvc.get().uri("/api/status")).hasStatus(status);
    }

    private void add(int count, String state, String stage, String step, int attempts, String created,
            String finished) {
        jdbc.sql("""
                INSERT INTO request (id, rcept_no, with_model, state, stage, step, attempts, created_at, finished_at)
                SELECT gen_random_uuid(), '20260318000001', false, :state, :stage, :step, :attempts,
                       now() - CAST(:created AS interval), now() - CAST(:finished AS interval)
                FROM generate_series(1, :count)
                """).param("count", count).param("state", state).param("stage", stage).param("step", step)
                .param("attempts", attempts).param("created", created).param("finished", finished).update();
    }
}
