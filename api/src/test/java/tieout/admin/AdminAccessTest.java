package tieout.admin;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;

import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.session.FindByIndexNameSessionRepository;
import org.springframework.session.Session;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import tieout.ApiTest;

@ApiTest
class AdminAccessTest {

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    @Autowired
    private FindByIndexNameSessionRepository<? extends Session> sessions;

    private AdminBrowser operator;

    @BeforeEach
    void appoint() {
        operator = AdminBrowser.of(mvc, AdminBrowser.operator(jdbc));
    }

    @Test
    void toEveryoneElseTheScreenLooksMissing() {
        AdminBrowser other = AdminBrowser.of(mvc, AdminBrowser.account(jdbc));
        for (String path : List.of("", "/log", "/nothing")) {
            assertThat(mvc.get().uri("/api/admin" + path)).hasStatus(404);
            assertThat(other.get(path)).hasStatus(404);
        }
        assertThat(mvc.post().uri("/api/admin/code").with(csrf())
                .contentType(MediaType.APPLICATION_JSON).content("{\"code\":\"" + now() + "\"}")).hasStatus(404);
        assertThat(other.enter(now())).hasStatus(404);
        assertThat(actions()).isEmpty();
    }

    @Test
    void anOperatorEntersACodeFirst() {
        assertThat(operator.get("")).bodyJson().isLenientlyEqualTo("{\"entered\": false}");
        assertThat(operator.get("/log")).hasStatus(403);
        assertThat(operator.enter(now())).hasStatus(204);
        assertThat(operator.get("")).bodyJson().isLenientlyEqualTo("{\"entered\": true}");
        assertThat(operator.get("/log")).hasStatus(200);
        assertThat(operator.get("/nothing")).hasStatus(404);
        // 다른 브라우저에서는 다시 넣어야 한다.
        assertThat(AdminBrowser.of(mvc, operator.account()).get("/log")).hasStatus(403);
    }

    @Test
    void aCodeWorksOnce() {
        String code = now();
        assertThat(operator.enter(code)).hasStatus(204);
        assertThat(AdminBrowser.of(mvc, operator.account()).enter(code)).hasStatus(400);
    }

    @Test
    void wrongCodesAreRecordedAndSoonRefused() {
        for (int i = 0; i < Operators.TRIES; i++) {
            assertThat(operator.enter("wrong")).hasStatus(400);
        }
        // 세션을 바꿔도 이어서 센다.
        assertThat(AdminBrowser.of(mvc, operator.account()).enter(now())).hasStatus(429);
        assertThat(actions()).hasSize(Operators.TRIES).containsOnly("CODE_FAILED");
        jdbc.sql("UPDATE operator_log SET at = now() - interval '11 minutes'").update();
        assertThat(operator.enter(now())).hasStatus(204);
    }

    @Test
    void losingTheAppointmentClosesTheScreenAtOnce() {
        operator.enter(now());
        jdbc.sql("DELETE FROM operator").update();
        assertThat(operator.get("/log")).hasStatus(404);
    }

    @Test
    void theCodeBelongsToTheAccountThatEnteredIt() {
        operator.enter(now());
        operator.become(AdminBrowser.operator(jdbc));
        assertThat(operator.get("/log")).hasStatus(403);
    }

    @Test
    void theCodeLastsSevenDays() {
        Instant now = Instant.now();
        UUID account = operator.account();
        Instant sevenDaysAgo = now.minus(Duration.ofDays(7));
        assertThat(new Operators.Entered(account, sevenDaysAgo.plusSeconds(60)).isFor(account)).isTrue();
        assertThat(new Operators.Entered(account, sevenDaysAgo).isFor(account)).isFalse();
        assertThat(new Operators.Entered(account, now).isFor(UUID.randomUUID())).isFalse();
    }

    @Test
    void aNewAppointmentAsksAgain() {
        operator.enter(now());
        jdbc.sql("DELETE FROM operator").update();
        jdbc.sql("INSERT INTO operator (account_id, granted_at) VALUES (:id, clock_timestamp())")
                .param("id", operator.account()).update();
        assertThat(operator.get("")).bodyJson().isLenientlyEqualTo("{\"entered\": false}");
        assertThat(operator.get("/log")).hasStatus(403);
    }

    @Test
    void loggingOutAsksAgain() {
        operator.enter(now());
        assertThat(operator.send(mvc.post().uri("/api/logout").with(csrf()))).hasStatus(204);
        assertThat(operator.get("/log")).hasStatus(403);
    }

    @Test
    void aCookieTakenBeforeTheCodeNeverOpensTheScreen() {
        AdminBrowser thief = AdminBrowser.of(mvc, operator.account());
        String before = started(sessions);
        operator.use(before);
        thief.use(before);
        assertThat(operator.enter(AdminBrowser.CODE.at(Instant.now()))).hasStatus(204);
        assertThat(operator.get("/log")).hasStatus(200);
        assertThat(thief.get("/log")).hasStatus(403);
    }

    @Test
    void requestsFromOtherSitesAreRefused() {
        operator.enter(now());
        assertThat(operator.send(mvc.post().uri("/api/admin/code")
                .contentType(MediaType.APPLICATION_JSON).content("{\"code\":\"000000\"}"))).hasStatus(403);
        assertThat(actions()).containsExactly("CODE_ENTERED");
    }

    @Test
    void theRecordShowsWhatWasDoneNewestFirst() {
        operator.enter("wrong");
        operator.enter(now());
        assertThat(operator.get("/log")).bodyJson().isLenientlyEqualTo("""
                {"total": 2, "items": [{"action": "CODE_ENTERED", "operator": "%s", "address": "127.0.0.1"},
                                       {"action": "CODE_FAILED"}]}
                """.formatted(operator.account().toString().substring(0, 8)));
        assertThat(operator.get("/log?page=1")).bodyJson().isLenientlyEqualTo("{\"total\": 2, \"items\": []}");
    }

    @Test
    void theSessionTellsWhetherToShowTheMenuAndTheAccountNumber() {
        assertThat(operator.send(mvc.get().uri("/api/session"))).bodyJson().isLenientlyEqualTo("""
                {"operator": true, "account": "%s"}
                """.formatted(operator.account().toString().substring(0, 8)));
        assertThat(AdminBrowser.of(mvc, AdminBrowser.account(jdbc)).send(mvc.get().uri("/api/session")))
                .bodyJson().extractingPath("$.operator").isEqualTo(false);
        assertThat(mvc.get().uri("/api/session")).bodyJson()
                .isLenientlyEqualTo("{\"operator\": false, \"account\": null}");
    }

    private static String now() {
        return AdminBrowser.CODE.at(Instant.now());
    }

    private List<String> actions() {
        return jdbc.sql("SELECT action FROM operator_log ORDER BY id").query(String.class).list();
    }

    private static <S extends Session> String started(FindByIndexNameSessionRepository<S> sessions) {
        S session = sessions.createSession();
        sessions.save(session);
        return session.getId();
    }
}
