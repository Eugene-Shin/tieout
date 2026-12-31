package tieout.visit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;

import java.util.List;
import java.util.UUID;
import java.util.stream.Collectors;
import java.util.stream.IntStream;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import org.springframework.test.web.servlet.assertj.MockMvcTester.MockMvcRequestBuilder;
import tieout.ApiTest;
import tieout.account.AccountAuthentication;

@ApiTest
class UsesTest {

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    private UUID account;

    record Count(String name, int count) {
    }

    @BeforeEach
    void signUp() {
        // 한꺼번에 묻는 테스트는 되돌리지 않아 센 수가 남아 있을 수 있다.
        jdbc.sql("DELETE FROM daily_count").update();
        account = UUID.randomUUID();
        jdbc.sql("INSERT INTO account VALUES (:id, '2020-01-01', 0, 0)").param("id", account).update();
    }

    @Test
    void requestsAreCountedByDayButNotTwiceForTheAccount() {
        assertThat(post("/api/verifications", "{\"rceptNo\": \"20260310000001\"}")).hasStatus(202);
        assertThat(mine("/api/verifications", "{\"rceptNo\": \"20260310000001\", \"withModel\": true}")).hasStatus(202);
        assertThat(mine("/api/verifications/batch", batch(3))).hasStatus(202);
        assertThat(daily()).containsExactlyInAnyOrder(
                new Count("VERIFY", 2), new Count("AI", 1), new Count("BATCH", 3));
        assertThat(own()).isEmpty();
        assertThat(jdbc.sql("SELECT step FROM visit_step").query(String.class).list())
                .containsExactlyInAnyOrder("VERIFY", "VERIFY", "VERIFY", "AI");
        assertThat(jdbc.sql("SELECT count(*) FROM visit_step WHERE account_id = :id").param("id", account)
                .query(Integer.class).single()).isEqualTo(3);
    }

    @Test
    void whatHappensInTheBrowserIsToldByTheScreen() {
        assertThat(post("/api/uses", "{\"use\": \"EXCEL\"}")).hasStatus(204);
        assertThat(mine("/api/uses", "{\"use\": \"EXCEL\"}")).hasStatus(204);
        assertThat(daily()).containsExactly(new Count("EXCEL", 2));
        assertThat(own()).containsExactly(new Count("EXCEL", 1));
        for (String use : List.of("SIGN_UP", "LIMIT", "VERIFY_DONE", "없는 것")) {
            assertThat(post("/api/uses", "{\"use\": \"" + use + "\"}")).hasStatus(400);
        }
        assertThat(daily()).hasSize(1);
    }

    @Test
    void refusalsAtTheDailyLimitAreCounted() {
        assertThat(mine("/api/verifications/batch", batch(50))).hasStatus(202);
        assertThat(mine("/api/verifications", "{\"rceptNo\": \"20260310000001\"}")).hasStatus(429);
        assertThat(own()).containsExactly(new Count("LIMIT", 1));
        assertThat(daily()).contains(new Count("LIMIT", 1), new Count("BATCH", 50)).hasSize(2);
    }

    @Test
    void theModelLimitIsCountedThoughTheVerificationIsAccepted() {
        jdbc.sql("""
                UPDATE account SET carried_on = (now() AT TIME ZONE 'Asia/Seoul')::date, carried_model = 10
                """).update();
        assertThat(mine("/api/verifications", "{\"rceptNo\": \"20260310000001\", \"withModel\": true}")).hasStatus(202);
        assertThat(own()).containsExactly(new Count("LIMIT", 1));
    }

    @Test
    void whatTheOperatorDoesIsLeftOutOfTheDailyCounts() {
        jdbc.sql("INSERT INTO operator (account_id) VALUES (:id)").param("id", account).update();
        assertThat(mine("/api/verifications", "{\"rceptNo\": \"20260310000001\", \"withModel\": true}")).hasStatus(202);
        assertThat(mine("/api/uses", "{\"use\": \"EXCEL\"}")).hasStatus(204);
        assertThat(daily()).isEmpty();
        assertThat(jdbc.sql("SELECT step FROM visit_step").query(String.class).list()).isEmpty();
        // 계정 화면의 수는 그대로 센다.
        assertThat(own()).containsExactly(new Count("EXCEL", 1));
    }

    @Test
    void deletingTheAccountLeavesOnlyTheDailyCounts() {
        mine("/api/uses", "{\"use\": \"MATRIX\"}").exchange();
        assertThat(mvc.delete().uri("/api/account").with(csrf())
                .with(authentication(new AccountAuthentication(account)))).hasStatus(200);
        assertThat(own()).isEmpty();
        assertThat(daily()).containsExactly(new Count("MATRIX", 1));
    }

    private static String batch(int size) {
        return IntStream.range(0, size).mapToObj("{\"rceptNo\":\"20260399%06d\"}"::formatted)
                .collect(Collectors.joining(",", "{\"targets\":[", "]}"));
    }

    private MockMvcRequestBuilder mine(String path, String json) {
        return post(path, json).with(authentication(new AccountAuthentication(account)));
    }

    private MockMvcRequestBuilder post(String path, String json) {
        return mvc.post().uri(path).with(csrf()).header("User-Agent", "Mozilla/5.0 Chrome/140.0")
                .contentType(MediaType.APPLICATION_JSON).content(json);
    }

    private List<Count> daily() {
        return jdbc.sql("SELECT name, count FROM daily_count").query(Count.class).list();
    }

    private List<Count> own() {
        return jdbc.sql("SELECT name, count FROM account_use").query(Count.class).list();
    }
}
