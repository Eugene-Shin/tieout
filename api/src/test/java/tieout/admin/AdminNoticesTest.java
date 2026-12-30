package tieout.admin;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.LocalDate;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import org.springframework.test.web.servlet.assertj.MvcTestResult;
import tieout.ApiTest;

@ApiTest
class AdminNoticesTest {

    private static final LocalDate TODAY = LocalDate.now(ZoneId.of("Asia/Seoul"));

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    private AdminBrowser operator;
    private AdminBrowser member;

    @BeforeEach
    void enter() {
        // 배포와 함께 올라가는 공지는 빼고 본다.
        jdbc.sql("DELETE FROM notice").update();
        operator = AdminBrowser.entered(mvc, jdbc);
        member = AdminBrowser.of(mvc, AdminBrowser.account(jdbc));
    }

    @Test
    void aNoticeIsSeenByEveryoneUntilItIsTakenDown() {
        assertThat(post("GENERAL", null, "/rules", TODAY, TODAY)).hasStatus(204);
        assertThat(mvc.get().uri("/api/session")).bodyJson().isLenientlyEqualTo("""
                {"notices": [{"title": "점검 안내", "body": "첫 줄\\n둘째 줄", "link": "/rules", "closable": true}]}
                """);
        long id = jdbc.sql("SELECT id FROM notice").query(Long.class).single();
        assertThat(operator.post("/notices/" + id + "/withdrawn", "{\"withdrawn\": true}")).hasStatus(204);
        assertThat(titles(null)).isEmpty();
        assertThat(mvc.get().uri("/api/notices")).bodyJson().extractingPath("$").asArray().isEmpty();
        assertThat(operator.get("/notices")).bodyJson().isLenientlyEqualTo("""
                {"total": 1, "items": [{"title": "점검 안내", "account": null, "withdrawn": true}]}
                """);
        assertThat(operator.post("/notices/" + id + "/withdrawn", "{\"withdrawn\": false}")).hasStatus(204);
        assertThat(titles(null)).containsExactly("점검 안내");
        assertThat(operator.post("/notices/999999/withdrawn", "{\"withdrawn\": true}")).hasStatus(404);
        assertThat(actions()).containsExactly("NOTICE_POSTED", "NOTICE_WITHDRAWN", "NOTICE_RESTORED");
    }

    @Test
    void aNoticeWithoutABannerIsOnlyOnTheList() {
        assertThat(post("GENERAL", null, null, TODAY, TODAY)).hasStatus(204);
        long id = jdbc.sql("SELECT id FROM notice").query(Long.class).single();
        assertThat(operator.post("/notices/" + id + "/banner", "{\"banner\": false}")).hasStatus(204);
        assertThat(titles(null)).isEmpty();
        assertThat(mvc.get().uri("/api/notices")).bodyJson().extractingPath("$.length()").isEqualTo(1);
        assertThat(operator.get("/notices")).bodyJson().extractingPath("$.items[0].banner").isEqualTo(false);
        assertThat(operator.post("/notices/" + id + "/banner", "{\"banner\": true}")).hasStatus(204);
        assertThat(titles(null)).containsExactly("점검 안내");
        assertThat(operator.post("/notices/999999/banner", "{\"banner\": true}")).hasStatus(404);
        assertThat(operator.post("/notices/" + id + "/banner", "{}")).hasStatus(400);
        assertThat(member.post("/notices/" + id + "/banner", "{\"banner\": false}")).hasStatus(404);
        assertThat(operator.post("/notices", """
                {"kind": "GENERAL", "title": "조용히", "body": "내용", "from": "%s", "until": "%s", "banner": false}
                """.formatted(TODAY, TODAY))).hasStatus(204);
        assertThat(titles(null)).containsExactly("점검 안내");
        assertThat(actions()).containsExactly("NOTICE_POSTED", "BANNER_OFF", "BANNER_ON", "NOTICE_POSTED");
        jdbc.sql("UPDATE notice SET shown_until = now() - interval '1 minute'").update();
        assertThat(operator.post("/notices/" + id + "/banner", "{\"banner\": false}")).hasStatus(404);
    }

    @Test
    void aNoticeWaitsForItsDayAndStaysOnTheListAfterwards() {
        assertThat(post("TERMS", null, "/terms", TODAY.plusDays(3), TODAY.plusDays(40))).hasStatus(204);
        assertThat(titles(null)).isEmpty();
        assertThat(mvc.get().uri("/api/notices")).bodyJson().extractingPath("$").asArray().isEmpty();
        jdbc.sql("""
                UPDATE notice SET shown_from = shown_from - interval '60 days',
                    shown_until = shown_until - interval '60 days'
                """).update();
        assertThat(titles(null)).isEmpty();
        assertThat(mvc.get().uri("/api/notices")).bodyJson()
                .isLenientlyEqualTo("[{\"title\": \"점검 안내\", \"kind\": \"TERMS\"}]");
    }

    @Test
    void aNoticeForOneAccountIsNeverSeenByOthers() {
        String number = Operators.number(member.account());
        assertThat(post("RESTRICTION", number, null, TODAY, TODAY)).hasStatus(204);
        assertThat(titles(member)).containsExactly("점검 안내");
        assertThat(member.send(mvc.get().uri("/api/session"))).bodyJson()
                .extractingPath("$.notices[0].closable").isEqualTo(false);
        assertThat(member.send(mvc.get().uri("/api/notices"))).bodyJson().extractingPath("$.length()").isEqualTo(1);
        for (AdminBrowser other : new AdminBrowser[] {null, operator}) {
            assertThat(titles(other)).isEmpty();
            var list = other == null ? mvc.get().uri("/api/notices").exchange()
                    : other.send(mvc.get().uri("/api/notices"));
            assertThat(list).bodyJson().extractingPath("$").asArray().isEmpty();
        }
        assertThat(post("GENERAL", "00000000", null, TODAY, TODAY)).hasStatus(404);
    }

    @ParameterizedTest
    @CsvSource({"https://example.com", "//example.com", "/\\\\example.com", "javascript:alert(1)", "terms", "/terms?a=//b"})
    void aLinkLeadsOnlyToOurScreens(String link) {
        assertThat(post("GENERAL", null, link, TODAY, TODAY)).hasStatus(400);
    }

    @Test
    void theDaysMustMakeSense() {
        assertThat(post("GENERAL", null, null, TODAY.plusDays(2), TODAY.plusDays(1))).hasStatus(400);
        assertThat(post("GENERAL", null, null, TODAY.minusDays(3), TODAY.minusDays(1))).hasStatus(400);
        assertThat(post("GENERAL", null, null, TODAY, TODAY.plusDays(400))).hasStatus(400);
        assertThat(jdbc.sql("SELECT count(*) FROM notice").query(Integer.class).single()).isZero();
    }

    @Test
    void aSuspensionTellsWhyAndUntilWhen() {
        UUID account = member.account();
        assertThat(suspend(account, 7, "자동화 도구로 한도를 피함")).hasStatus(204);
        assertThat(member.send(mvc.get().uri("/api/session"))).bodyJson().extractingPath("$.notices[0].body")
                .asString().contains("자동화 도구로 한도를 피함", "까지", "문의");
        assertThat(operator.get("/accounts?number=" + Operators.number(account))).bodyJson()
                .extractingPath("$.items[0].suspendedUntil").isNotNull();
        // 기간을 바꾸면 앞의 알림은 내린다.
        assertThat(suspend(account, 30, "반복")).hasStatus(204);
        assertThat(titles(member)).hasSize(1);
        assertThat(actions()).containsExactly("SUSPENDED", "SUSPENDED");
    }

    @Test
    void liftingASuspensionAlsoFreesTheLoginsThatLeft() {
        UUID account = member.account();
        suspend(account, 7, "이유");
        jdbc.sql("""
                INSERT INTO deleted_usage SELECT 'mine'::bytea, date '2026-01-01', 0, 0, suspended_until
                FROM account WHERE id = :id
                UNION ALL SELECT 'other'::bytea, date '2026-01-01', 0, 0, now() + interval '3 days'
                """).param("id", account).update();
        assertThat(operator.post("/accounts/" + account + "/unsuspend", "{}")).hasStatus(204);
        assertThat(jdbc.sql("SELECT count(suspended_until) FROM account").query(Integer.class).single()).isZero();
        assertThat(jdbc.sql("""
                SELECT convert_from(login_hash, 'UTF8') FROM deleted_usage WHERE suspended_until IS NOT NULL
                """).query(String.class).list()).containsExactly("other");
        assertThat(titles(member)).isEmpty();
        assertThat(operator.post("/accounts/" + account + "/unsuspend", "{}")).hasStatus(409);
        assertThat(actions()).containsExactly("SUSPENDED", "UNSUSPENDED");
    }

    @Test
    void changingTheLengthAlsoMovesTheLoginsThatLeft() {
        suspend(member.account(), 7, "이유");
        jdbc.sql("DELETE FROM deleted_usage").update();
        jdbc.sql("INSERT INTO deleted_usage SELECT 'mine'::bytea, date '2026-01-01', 0, 0, suspended_until"
                + " FROM account WHERE id = :id").param("id", member.account()).update();
        assertThat(suspend(member.account(), 30, "반복")).hasStatus(204);
        assertThat(jdbc.sql("SELECT u.suspended_until = a.suspended_until FROM deleted_usage u, account a"
                + " WHERE a.id = :id").param("id", member.account()).query(Boolean.class).single()).isTrue();
    }

    @Test
    void aRestrictionIsNeverPostedToEveryone() {
        assertThat(post("RESTRICTION", null, null, TODAY, TODAY)).hasStatus(400);
    }

    @Test
    void anOperatorCannotBeSuspended() {
        assertThat(suspend(operator.account(), 7, "실수")).hasStatus(409);
        assertThat(suspend(UUID.randomUUID(), 7, "없음")).hasStatus(404);
        assertThat(suspend(member.account(), 0, "짧음")).hasStatus(400);
        assertThat(suspend(member.account(), 7, " ")).hasStatus(400);
        assertThat(actions()).isEmpty();
    }

    private MvcTestResult suspend(UUID account, int days, String reason) {
        return operator.post("/accounts/" + account + "/suspend",
                "{\"days\": %d, \"reason\": \"%s\"}".formatted(days, reason));
    }

    private MvcTestResult post(String kind, String number, String link, LocalDate from, LocalDate until) {
        return operator.post("/notices", """
                {"kind": "%s", "number": %s, "title": "점검 안내", "body": "첫 줄\\n둘째 줄", "link": %s,
                 "from": "%s", "until": "%s", "banner": true}
                """.formatted(kind, quoted(number), quoted(link), from, until));
    }

    private static String quoted(String text) {
        return text == null ? null : "\"" + text + "\"";
    }

    private List<Object> titles(AdminBrowser browser) {
        MvcTestResult session = browser == null ? mvc.get().uri("/api/session").exchange()
                : browser.send(mvc.get().uri("/api/session"));
        List<Object> titles = new ArrayList<>();
        assertThat(session).bodyJson().extractingPath("$.notices[*].title").asArray().satisfies(found ->
                titles.addAll(List.of(found)));
        return titles;
    }

    private List<String> actions() {
        return jdbc.sql("SELECT action FROM operator_log WHERE action NOT LIKE 'CODE%' AND action <> 'ACCOUNTS_SEEN'"
                + " ORDER BY id").query(String.class).list();
    }
}
