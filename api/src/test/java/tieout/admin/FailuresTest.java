package tieout.admin;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import tieout.ApiTest;

@ApiTest
class FailuresTest {

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    private AdminBrowser operator;

    @BeforeEach
    void enter() {
        operator = AdminBrowser.entered(mvc, jdbc);
    }

    @Test
    void failuresAreGroupedByReasonAndShowTheAccount() {
        UUID account = AdminBrowser.account(jdbc);
        add(account, "FAILED", "CODE", "FETCH", "서버가 응답하지 않습니다.", null);
        add(null, "FAILED", "CODE", "VERIFY", "읽지 못했습니다.", null);
        add(null, "FAILED", "CODE", "VERIFY", "읽지 못했습니다.", null);
        add(account, "DONE", "MODEL", "MODEL", null, "AI 분석을 끝내지 못했습니다.");
        // 넣지 못한 줄, 한도로 거절한 AI 분석, 잘 끝난 것은 실패한 작업이 아니다.
        add(account, "FAILED", "CODE", null, "회사를 찾을 수 없습니다.", null);
        add(account, "DONE", "CODE", "VERIFY", null, "오늘 한도를 썼습니다.");
        add(account, "DONE", "CODE", "VERIFY", null, null);
        assertThat(operator.get("/failures")).bodyJson().isLenientlyEqualTo("""
                {"total": 4, "reasons": [{"reason": "읽지 못했습니다.", "count": 2, "ai": false},
                    {"reason": "AI 분석을 끝내지 못했습니다.", "count": 1, "ai": true},
                    {"reason": "서버가 응답하지 않습니다.", "count": 1, "ai": false}]}
                """);
        String number = account.toString().substring(0, 8);
        assertThat(operator.get("/failures")).bodyJson().extractingPath("$.items[*].account").asArray()
                .containsExactlyInAnyOrder(number, number, null, null);
        assertThat(jdbc.sql("SELECT DISTINCT detail FROM operator_log WHERE action = 'FAILURES_SEEN'")
                .query(String.class).list()).containsExactly("1쪽");
        assertThat(operator.get("/failures?reason=읽지 못했습니다.")).bodyJson()
                .extractingPath("$.total").isEqualTo(2);
        assertThat(jdbc.sql("SELECT detail FROM operator_log ORDER BY id DESC LIMIT 1").query(String.class).single())
                .isEqualTo("읽지 못했습니다. 이유, 1쪽");
    }

    @Test
    void aFailedVerificationRunsAgainFromTheStart() {
        UUID id = add(null, "FAILED", "CODE", "VERIFY", "읽지 못했습니다.", null);
        assertThat(operator.post("/failures/" + id + "/retry", "{}")).hasStatus(204);
        assertThat(jdbc.sql("""
                SELECT state || stage || attempts || (failure IS NULL) || (step IS NULL) || (finished_at IS NULL)
                FROM request
                """).query(String.class).single()).isEqualTo("QUEUEDCODE0truetruetrue");
        assertThat(operator.post("/failures/" + id + "/retry", "{}")).hasStatus(409);
        assertThat(operator.post("/failures/" + UUID.randomUUID() + "/retry", "{}")).hasStatus(409);
        assertThat(jdbc.sql("SELECT count(*) FROM operator_log WHERE action = 'RETRIED'")
                .query(Integer.class).single()).isEqualTo(1);
    }

    @Test
    void aFailedAnalysisKeepsTheCodeResultAndAsksTheModelAgain() {
        UUID id = add(null, "DONE", "MODEL", "MODEL", null, "AI 분석을 끝내지 못했습니다.");
        assertThat(operator.post("/failures/" + id + "/retry", "{}")).hasStatus(204);
        assertThat(jdbc.sql("""
                SELECT state || stage || attempts || (model_failure IS NULL) || model_used || (rcept_no IS NOT NULL)
                FROM request
                """).query(String.class).single()).isEqualTo("QUEUEDMODEL0truetruetrue");
    }

    @Test
    void theSpendingLimitAlsoHoldsForAnalysesRunAgain() {
        UUID id = add(null, "DONE", "MODEL", "MODEL", null, "AI 분석을 끝내지 못했습니다.");
        jdbc.sql("INSERT INTO model_usage VALUES ((now() AT TIME ZONE 'Asia/Seoul')::date, 1e9)").update();
        assertThat(operator.post("/failures/" + id + "/retry", "{}")).hasStatus(409);
        assertThat(jdbc.sql("SELECT state FROM request").query(String.class).single()).isEqualTo("DONE");
    }

    @Test
    void aVerificationRunAgainDoesNotSneakPastTheLimit() {
        UUID id = add(null, "FAILED", "CODE", "VERIFY", "읽지 못했습니다.", null);
        jdbc.sql("UPDATE request SET with_model = true").update();
        jdbc.sql("INSERT INTO model_usage VALUES ((now() AT TIME ZONE 'Asia/Seoul')::date, 1e9)").update();
        assertThat(operator.post("/failures/" + id + "/retry", "{}")).hasStatus(204);
        assertThat(jdbc.sql("SELECT state || with_model || (model_failure IS NOT NULL) FROM request")
                .query(String.class).single()).isEqualTo("QUEUEDfalsetrue");
    }

    @Test
    void anAnalysisRunAgainCountsForToday() {
        UUID id = add(null, "DONE", "MODEL", "MODEL", null, "AI 분석을 끝내지 못했습니다.");
        jdbc.sql("UPDATE request SET created_at = now() - interval '3 days', finished_at = now() - interval '2 days'")
                .update();
        assertThat(operator.get("/settings")).bodyJson().extractingPath("$.usedToday").isEqualTo(0);
        assertThat(operator.post("/failures/" + id + "/retry", "{}")).hasStatus(204);
        assertThat(operator.get("/settings")).bodyJson().extractingPath("$.usedToday").isEqualTo(1);
    }

    private UUID add(UUID account, String state, String stage, String step, String failure, String modelFailure) {
        UUID id = UUID.randomUUID();
        boolean ai = stage.equals("MODEL");
        jdbc.sql("""
                INSERT INTO request (id, account_id, rcept_no, with_model, stage, state, step, failure, model_failure,
                                     model_used, attempts, finished_at)
                VALUES (:id, CAST(:account AS uuid), '20260318000001', :ai, :stage, :state, :step, :failure,
                        :modelFailure, :ai, 3, now())
                """).param("id", id).param("account", account).param("ai", ai).param("stage", stage)
                .param("state", state).param("step", step).param("failure", failure)
                .param("modelFailure", modelFailure).update();
        return id;
    }
}
