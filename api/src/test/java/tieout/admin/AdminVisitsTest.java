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
