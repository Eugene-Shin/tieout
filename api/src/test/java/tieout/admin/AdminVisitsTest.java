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
class AdminVisitsTest {

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    private AdminBrowser operator;

    @BeforeEach
    void visits() {
        operator = AdminBrowser.entered(mvc, jdbc);
        // 한 주소의 브라우저 둘, 다른 주소 하나. 사흘 전과 열흘 전의 방문.
        jdbc.sql("""
                INSERT INTO visit (at, address, browser, screen, referrer, source, medium, campaign, is_phone, country)
                VALUES
                    (now(), '203.0.113.1', 'a', '/', 'search.naver.com', NULL, NULL, NULL, false, 'KR'),
                    (now() + interval '1 second', '203.0.113.1', 'a', '/rules', NULL, NULL, NULL, NULL, false, 'KR'),
                    (now(), '203.0.113.1', 'b', '/', NULL, 'blog', NULL, 'open', true, 'KR'),
                    (now(), '2001:db8::1', 'a', '/', 'search.naver.com', NULL, 'post', NULL, false, NULL),
                    (now() - interval '3 days', '203.0.113.1', 'a', '/list', NULL, NULL, NULL, NULL, false, 'KR'),
                    (now() - interval '10 days', '203.0.113.9', 'a', '/', 'www.google.com', NULL, NULL, NULL, false,
                     'US')
                """).update();
    }

    @Test
    void aVisitorIsAnAddressAndABrowser() {
        assertThat(operator.get("/visits?days=1")).bodyJson().isLenientlyEqualTo("""
                {"visitors": 3, "views": 4,
                 "screens": [{"name": "/", "count": 3}, {"name": "/rules", "count": 1}],
                 "landings": [{"name": "/", "count": 3}],
                 "referrers": [{"name": "search.naver.com", "count": 2}],
                 "promotions": [{"name": "blog / open", "count": 1}, {"name": "이름 없음 / post", "count": 1}],
                 "devices": [{"name": "PC", "count": 2}, {"name": "휴대폰", "count": 1}],
                 "countries": [{"name": "KR", "count": 2}]}
                """);
        assertThat(operator.get("/visits?days=1")).bodyJson().extractingPath("$.days.length()").isEqualTo(1);
    }

    @Test
    void everyAccountOfABrowserIsAVisitor() {
        UUID one = AdminBrowser.account(jdbc);
        UUID other = AdminBrowser.account(jdbc);
        // 로그인하기 전에 연 화면은 먼저 로그인한 사람의 것으로 본다.
        jdbc.sql("UPDATE visit SET account_id = :id, signed_in = true WHERE address = '203.0.113.1' AND browser = 'a'"
                + " AND screen = '/rules'").param("id", one).update();
        assertThat(operator.get("/visits?days=1")).bodyJson().extractingPath("$.visitors").isEqualTo(3);
        jdbc.sql("""
                INSERT INTO visit (at, address, browser, screen, is_phone, country, signed_in, account_id)
                VALUES (now() + interval '2 seconds', '203.0.113.1', 'a', '/list', false, 'KR', true, :id)
                """).param("id", other).update();
        assertThat(operator.get("/visits?days=1")).bodyJson().isLenientlyEqualTo("""
                {"visitors": 4, "views": 5, "days": [{"visitors": 4}],
                 "landings": [{"name": "/", "count": 3}, {"name": "/list", "count": 1}],
                 "referrers": [{"name": "search.naver.com", "count": 2}],
                 "devices": [{"name": "PC", "count": 3}, {"name": "휴대폰", "count": 1}],
                 "countries": [{"name": "KR", "count": 3}]}
                """);
        // 계정을 지우면 구분하던 번호도 지워져 남은 사람과 한 명으로 센다.
        jdbc.sql("DELETE FROM account WHERE id = :id").param("id", other).update();
        assertThat(operator.get("/visits?days=1")).bodyJson().extractingPath("$.visitors").isEqualTo(3);
    }

    @Test
    void anAccountOnTwoDevicesIsTwoVisitors() {
        // PC와 휴대폰에서 같은 계정으로 로그인했다.
        jdbc.sql("UPDATE visit SET account_id = :id, signed_in = true WHERE address = '203.0.113.1' AND screen <> '/'")
                .param("id", AdminBrowser.account(jdbc)).update();
        jdbc.sql("UPDATE visit SET account_id = (SELECT account_id FROM visit WHERE screen = '/rules'),"
                + " signed_in = true WHERE browser = 'b'").update();
        assertThat(operator.get("/visits?days=1")).bodyJson().isLenientlyEqualTo("""
                {"visitors": 3, "views": 4, "days": [{"visitors": 3}],
                 "landings": [{"name": "/", "count": 3}],
                 "devices": [{"name": "PC", "count": 2}, {"name": "휴대폰", "count": 1}]}
                """);
    }

    @Test
    void aDayWithoutLoggingInIsStillOneVisitor() {
        // 사흘 전에는 로그인하지 않았고, 오늘 같은 브라우저에서 두 사람이 로그인했다.
        for (UUID id : new UUID[] {AdminBrowser.account(jdbc), AdminBrowser.account(jdbc)}) {
            jdbc.sql("""
                    INSERT INTO visit (at, address, browser, screen, is_phone, signed_in, account_id) VALUES
                        (now(), '203.0.113.1', 'a', '/list', false, true, :id)
                    """).param("id", id).update();
        }
        var shown = assertThat(operator.get("/visits?days=7")).bodyJson();
        shown.extractingPath("$.days[*].visitors").asArray().containsExactly(0, 0, 0, 1, 0, 0, 4);
        shown.extractingPath("$.visitors").isEqualTo(4);
    }

    @Test
    void aVisitorWhoComesAgainIsCountedOnceInTheWholePeriod() {
        assertThat(operator.get("/visits?days=7")).bodyJson().isLenientlyEqualTo("""
                {"visitors": 3, "views": 5,
                 "landings": [{"name": "/", "count": 2}, {"name": "/list", "count": 1}]}
                """);
        assertThat(operator.get("/visits?days=30")).bodyJson().isLenientlyEqualTo("{\"visitors\": 4, \"views\": 6}");
    }

    @Test
    void daysWithoutVisitsAreShownToo() {
        var shown = assertThat(operator.get("/visits?days=7")).bodyJson();
        shown.extractingPath("$.days[*].views").asArray().containsExactly(0, 0, 0, 1, 0, 0, 4);
        shown.extractingPath("$.days[*].visitors").asArray().containsExactly(0, 0, 0, 1, 0, 0, 3);
        assertThat(operator.get("/visits?days=400")).hasStatus(400);
        assertThat(operator.get("/visits?days=0")).hasStatus(400);
    }

    @Test
    void lookingAtAddressesIsRecorded() {
        UUID account = AdminBrowser.account(jdbc);
        jdbc.sql("UPDATE visit SET account_id = :id WHERE address = '203.0.113.1' AND browser = 'a'")
                .param("id", account).update();
        assertThat(operator.get("/addresses?days=7")).bodyJson().isLenientlyEqualTo("""
                {"total": 2, "items": [{"address": "203.0.113.1", "views": 4, "browsers": 2, "accounts": "%s"},
                                       {"address": "2001:db8::1", "views": 1, "browsers": 1, "accounts": null}]}
                """.formatted(account.toString().substring(0, 8)));
        assertThat(jdbc.sql("SELECT detail FROM operator_log WHERE action = 'ADDRESSES_SEEN'")
                .query(String.class).list()).containsExactly("최근 7일, 1쪽");
    }
}
