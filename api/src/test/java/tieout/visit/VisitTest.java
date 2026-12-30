package tieout.visit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;

import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import org.springframework.test.web.servlet.assertj.MockMvcTester.MockMvcRequestBuilder;
import tieout.ApiTest;
import tieout.account.AccountAuthentication;

@ApiTest
class VisitTest {

    private static final String BROWSER = "Mozilla/5.0 (Windows NT 10.0) Chrome/140.0";

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    @Autowired
    private Visits visits;

    record Kept(String address, String screen, String referrer) {
    }

    @ParameterizedTest
    @CsvSource({"/, /", "/list, /list", "/filings/20260310002820, /filings", "/results/abc?tab=matrix, /results",
        "/admin/log, 그 밖", "/%EB%82%B4%20%EC%9D%B4%EB%A6%84, 그 밖", "없는주소, 그 밖"})
    void onlyTheKindOfScreenIsKept(String path, String screen) {
        assertThat(visit("203.0.113.7", path, null)).hasStatus(204);
        assertThat(kept()).containsExactly(new Kept("203.0.113.7", screen, null));
    }

    @ParameterizedTest
    @CsvSource(nullValues = "null", value = {
        "https://Search.Naver.com/search?query=%EC%98%88, search.naver.com",
        "http://localhost:3000/list, null", "javascript:alert(1), null", "그냥 글자, null",
        "https:///nohost, null", "android-app://com.google.android.gm/, null"})
    void onlyTheNameOfTheOtherSiteIsKept(String referrer, String host) {
        assertThat(visit("203.0.113.7", "/", referrer)).hasStatus(204);
        assertThat(kept()).containsExactly(new Kept("203.0.113.7", "/", host));
    }

    @ParameterizedTest
    @ValueSource(strings = {"Mozilla/5.0 (compatible; Googlebot/2.1)", "Yeti/1.1 (Naver spider)", "curl/8.5",
        "Mozilla/5.0 HeadlessChrome/140.0", ""})
    void programsAreNotVisitors(String browser) {
        assertThat(request("203.0.113.7", "/", null, browser)).hasStatus(204);
        assertThat(kept()).isEmpty();
    }

    @Test
    void theOperatorIsNotAVisitor() {
        UUID account = UUID.randomUUID();
        jdbc.sql("INSERT INTO account VALUES (:id, '2020-01-01', 0, 0)").param("id", account).update();
        var signedIn = authentication(new AccountAuthentication(account));
        assertThat(visit("203.0.113.7", "/", null).with(signedIn)).hasStatus(204);
        assertThat(kept()).hasSize(1);
        jdbc.sql("INSERT INTO operator (account_id) VALUES (:id)").param("id", account).update();
        assertThat(visit("203.0.113.7", "/", null).with(signedIn)).hasStatus(204);
        assertThat(kept()).hasSize(1);
    }

    @Test
    void aVisitKeepsTheAccountUntilTheAccountIsDeleted() {
        UUID account = UUID.randomUUID();
        jdbc.sql("INSERT INTO account VALUES (:id, '2020-01-01', 0, 0)").param("id", account).update();
        assertThat(visit("203.0.113.7", "/", null).with(authentication(new AccountAuthentication(account))))
                .hasStatus(204);
        assertThat(visit("203.0.113.8", "/", null)).hasStatus(204);
        assertThat(jdbc.sql("SELECT host(address) FROM visit WHERE signed_in AND account_id = :id")
                .param("id", account).query(String.class).list()).containsExactly("203.0.113.7");
        jdbc.sql("DELETE FROM account WHERE id = :id").param("id", account).update();
        assertThat(jdbc.sql("SELECT count(*) FROM visit WHERE account_id IS NULL").query(Integer.class).single())
                .isEqualTo(2);
    }

    @Test
    void oneAddressCannotFillTheTable() {
        for (int i = 0; i < Visits.A_MINUTE + 5; i++) {
            assertThat(visit("203.0.113.99", "/", null)).hasStatus(204);
        }
        assertThat(kept()).hasSize(Visits.A_MINUTE);
        assertThat(visit("203.0.113.98", "/", null)).hasStatus(204);
        assertThat(kept()).hasSize(Visits.A_MINUTE + 1);
    }

    @Test
    void visitsAreForgottenAfterThreeMonths() {
        jdbc.sql("""
                INSERT INTO visit (at, address, browser, screen, is_phone) VALUES
                    (now() - interval '3 months 1 day', '203.0.113.1', '', '/', false),
                    (now() - interval '3 months' + interval '1 day', '203.0.113.2', '', '/', false)
                """).update();
        visits.forgetOld();
        assertThat(kept()).extracting(Kept::address).containsExactly("203.0.113.2");
    }

    record Source(String source, String medium, String campaign) {
    }

    @Test
    void theNamesOnAPromotionLinkAreKeptUnlessTheyLookPersonal() {
        assertThat(send("203.0.113.7", BROWSER, """
                {"path": "/", "source": "Naver_Blog", "medium": "post", "campaign": "2027-봄"}
                """)).hasStatus(204);
        assertThat(send("203.0.113.7", BROWSER, """
                {"path": "/", "source": "someone@example.com", "medium": "010-1234-5678", "campaign": "<b>"}
                """)).hasStatus(204);
        assertThat(jdbc.sql("SELECT source, medium, campaign FROM visit").query(Source.class).list())
                .containsExactly(new Source("naver_blog", "post", "2027-봄"), new Source(null, null, null));
    }

    @ParameterizedTest
    @CsvSource({"Mozilla/5.0 (Windows NT 10.0) Chrome/140.0, false",
        "Mozilla/5.0 (iPhone; CPU iPhone OS 19) Mobile, true",
        "Mozilla/5.0 (Linux; Android 16) Chrome/140.0, true"})
    void phonesAreToldApart(String browser, boolean phone) {
        assertThat(request("203.0.113.7", "/", null, browser)).hasStatus(204);
        assertThat(jdbc.sql("SELECT is_phone FROM visit").query(Boolean.class).single()).isEqualTo(phone);
    }

    private MockMvcRequestBuilder visit(String address, String path, String referrer) {
        return request(address, path, referrer, BROWSER);
    }

    private MockMvcRequestBuilder request(String address, String path, String referrer, String browser) {
        return send(address, browser, referrer == null
                ? "{\"path\":\"%s\"}".formatted(path)
                : "{\"path\":\"%s\",\"referrer\":\"%s\"}".formatted(path, referrer));
    }

    private MockMvcRequestBuilder send(String address, String browser, String json) {
        return mvc.post().uri("/api/visits").with(csrf()).with(request -> {
            request.setRemoteAddr(address);
            return request;
        }).header("User-Agent", browser).contentType(MediaType.APPLICATION_JSON).content(json);
    }

    private List<Kept> kept() {
        return jdbc.sql("SELECT host(address) AS address, screen, referrer FROM visit").query(Kept.class).list();
    }
}
