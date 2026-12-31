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
class AdminUsesTest {

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    private AdminBrowser operator;

    @BeforeEach
    void enter() {
        // 한꺼번에 묻는 테스트는 되돌리지 않아 센 수가 남아 있을 수 있다.
        jdbc.sql("DELETE FROM daily_count").update();
        operator = AdminBrowser.entered(mvc, jdbc);
    }

    @Test
    void everyDayHasItsCounts() {
        jdbc.sql("""
                INSERT INTO daily_count
                SELECT (now() AT TIME ZONE 'Asia/Seoul')::date - ago, name, count
                FROM (VALUES (0, 'VERIFY', 5), (0, 'EXCEL', 2), (6, 'VERIFY', 3), (7, 'VERIFY', 100))
                    v(ago, name, count)
                """).update();
        var shown = assertThat(operator.get("/uses?days=7")).bodyJson();
        shown.extractingPath("$.days.length()").isEqualTo(7);
        shown.extractingPath("$.days[0].counts.VERIFY").isEqualTo(3);
        shown.extractingPath("$.days[3].counts").asMap().isEmpty();
        shown.extractingPath("$.days[6].counts.EXCEL").isEqualTo(2);
        shown.extractingPath("$.modelSeconds").isNull();
    }

    @Test
    void theFunnelCountsVisitorsNotRequests() {
        jdbc.sql("""
                INSERT INTO visit (address, browser, screen, is_phone, signed_in) VALUES
                    ('203.0.113.1', 'a', '/', false, false), ('203.0.113.1', 'a', '/list', false, true),
                    ('203.0.113.2', 'a', '/', false, false), ('203.0.113.3', 'a', '/', false, false)
                """).update();
        jdbc.sql("""
                INSERT INTO visit_step (address, browser, step) VALUES
                    ('203.0.113.1', 'a', 'VERIFY'), ('203.0.113.1', 'a', 'VERIFY'), ('203.0.113.1', 'a', 'AI'),
                    ('203.0.113.2', 'a', 'VERIFY'), ('203.0.113.9', 'a', 'VERIFY')
                """).update();
        assertThat(operator.get("/uses?days=1")).bodyJson().isLenientlyEqualTo("""
                {"funnel": {"visitors": 3, "verified": 2, "signedIn": 1, "analyzed": 1}}
                """);
    }

    @Test
    void theFunnelTellsPeopleOfOneBrowserApart() {
        UUID one = AdminBrowser.account(jdbc);
        UUID other = AdminBrowser.account(jdbc);
        jdbc.sql("""
                INSERT INTO visit (at, address, browser, screen, is_phone, signed_in, account_id) VALUES
                    (now(), '203.0.113.1', 'a', '/', false, false, NULL),
                    (now() + interval '1 second', '203.0.113.1', 'a', '/', false, true, :one),
                    (now() + interval '2 seconds', '203.0.113.1', 'a', '/', false, true, :other),
                    (now(), '203.0.113.2', 'b', '/', true, true, :other)
                """).param("one", one).param("other", other).update();
        jdbc.sql("""
                INSERT INTO visit_step (address, browser, step, account_id) VALUES
                    ('203.0.113.1', 'a', 'VERIFY', NULL), ('203.0.113.1', 'a', 'VERIFY', :one),
                    ('203.0.113.1', 'a', 'AI', :other), ('203.0.113.2', 'b', 'AI', :other)
                """).param("one", one).param("other", other).update();
        assertThat(operator.get("/uses?days=1")).bodyJson().isLenientlyEqualTo("""
                {"funnel": {"visitors": 3, "verified": 1, "signedIn": 3, "analyzed": 2}}
                """);
    }

    @Test
    void theTimeOfAnAnalysisIsTheMedian() {
        jdbc.sql("""
                INSERT INTO request (id, rcept_no, with_model, state, model_used, created_at, finished_at)
                SELECT gen_random_uuid(), '20260310000001', true, 'DONE', true, now() - make_interval(secs => s), now()
                FROM unnest(ARRAY[60, 100, 4000]) s
                """).update();
        assertThat(operator.get("/uses?days=1")).bodyJson().extractingPath("$.modelSeconds").isEqualTo(100);
    }

    @Test
    void anAccountShowsHowMuchButNotWhat() {
        UUID account = AdminBrowser.account(jdbc);
        jdbc.sql("""
                INSERT INTO request (id, account_id, rcept_no, company, with_model, model_used) VALUES
                    (gen_random_uuid(), :id, '20260310000001', '예시전자', true, true),
                    (gen_random_uuid(), :id, '20260310000001', '예시전자', false, false)
                """).param("id", account).update();
        jdbc.sql("""
                INSERT INTO account_use VALUES (:id, 'FILE', 2, now()), (:id, 'MCP_FILE', 1, now()),
                    (:id, 'EXCEL', 4, now()), (:id, 'MATRIX', 1, now()),
                    (:id, 'CONSISTENT', 1, now()), (:id, 'LIMIT', 2, now())
                """).param("id", account).update();
        String number = Operators.number(account);
        var answer = operator.get("/accounts?number=" + number);
        assertThat(answer).bodyJson().isLenientlyEqualTo("""
                {"total": 1, "items": [{"id": "%s", "number": "%s", "verifications": 2, "analyses": 1, "files": 3,
                                        "downloads": 4, "views": 2, "limits": 2}]}
                """.formatted(account, number));
        assertThat(answer).bodyText().doesNotContain("예시전자", "20260310000001");
        assertThat(operator.get("/accounts")).bodyJson().extractingPath("$.total").isEqualTo(2);
        assertThat(operator.get("/accounts?number=%25")).hasStatus(400);
        assertThat(jdbc.sql("SELECT count(*) FROM operator_log WHERE action = 'ACCOUNTS_SEEN'")
                .query(Integer.class).single()).isEqualTo(2);
    }
}
