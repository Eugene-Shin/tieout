package tieout.verification;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;

import java.util.UUID;
import java.util.stream.Collectors;
import java.util.stream.IntStream;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import org.springframework.test.web.servlet.assertj.MvcTestResult;
import tieout.ApiTest;
import tieout.Limits;
import tieout.account.AccountAuthentication;

/** 로그인한 사람의 요청, 목록, 한도. */
@ApiTest
class AccountVerificationTest {

    private static final String WITH_MODEL = "{\"rceptNo\":\"20260399000001\",\"withModel\":true}";

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    @Autowired
    private Requests requests;

    @Autowired
    private Limits limits;

    private UUID me;

    @BeforeEach
    void accounts() {
        me = account();
        jdbc.sql("INSERT INTO company VALUES ('00000001', '예시전자', '000001')").update();
    }

    @Test
    void theModelNeedsALogin() {
        assertThat(mvc.post().uri("/api/verifications").with(csrf()).contentType(MediaType.APPLICATION_JSON)
                .content(WITH_MODEL)).hasStatus(401).bodyText().contains("로그인하면");
        assertThat(post(me, WITH_MODEL)).hasStatus(202);
        assertThat(jdbc.sql("SELECT with_model FROM request").query(Boolean.class).single()).isTrue();
    }

    @Test
    void overTheModelLimitOnlyTheCodeRuns() {
        for (int i = 0; i < 11; i++) {
            assertThat(post(me, WITH_MODEL)).hasStatus(202);
        }
        assertThat(jdbc.sql("SELECT count(*) FROM request WHERE with_model").query(Integer.class).single())
                .isEqualTo(10);
        assertThat(jdbc.sql("SELECT model_failure FROM request WHERE NOT with_model").query(String.class).single())
                .contains("AI 분석 10건을 모두 썼습니다");
    }

    @Test
    void savedAndFailedModelRunsAreNotCounted() {
        for (int i = 0; i < 10; i++) {
            post(me, WITH_MODEL);
        }
        jdbc.sql("UPDATE request SET state = 'DONE', model_used = false").update();
        assertThat(post(me, WITH_MODEL)).hasStatus(202);
        jdbc.sql("UPDATE request SET state = 'DONE', model_used = true, model_failure = '실패'").update();
        assertThat(post(me, WITH_MODEL)).hasStatus(202);
        assertThat(jdbc.sql("SELECT count(*) FROM request WHERE with_model").query(Integer.class).single())
                .isEqualTo(12);
    }

    @Test
    void theModelStopsWhenTheMonthIsSpent() {
        jdbc.sql("INSERT INTO model_usage VALUES ((now() AT TIME ZONE 'Asia/Seoul')::date, 3600 * 9)").update();
        assertThat(post(me, WITH_MODEL)).hasStatus(202);
        assertThat(jdbc.sql("SELECT with_model FROM request").query(Boolean.class).single()).isFalse();
    }

    @Test
    void theModelStopsWhenTheWholeServiceUsedTheDay() {
        // application-test.yaml의 하루 상한은 20건이다.
        jdbc.sql("""
                INSERT INTO request (id, rcept_no, with_model, stage, state, model_used, turn)
                SELECT gen_random_uuid(), '20260310000001', true, 'MODEL', 'DONE', n <= :used, 0
                FROM generate_series(1, 30) n
                """).param("used", 19).update();
        assertThat(post(me, WITH_MODEL)).hasStatus(202);
        assertThat(post(account(), WITH_MODEL)).hasStatus(202);
        assertThat(jdbc.sql("SELECT count(*) FROM request WHERE account_id IS NOT NULL AND with_model")
                .query(Integer.class).single()).isEqualTo(1);
    }

    @Test
    void aWaitingAnalysisTellsHowManyAreAhead() {
        UUID first = UUID.randomUUID();
        UUID second = UUID.randomUUID();
        // 앞의 것은 90초 남았고, 그다음 것은 아직 몰라 설정한 어림을 쓴다.
        jdbc.sql("""
                INSERT INTO request (id, rcept_no, with_model, stage, state, created_at, model_questions,
                                     model_asked, model_seconds_left)
                VALUES (:running, '20260310000001', true, 'MODEL', 'RUNNING', now() - interval '3 minutes', 40, 10, 90),
                       (gen_random_uuid(), '20260310000002', true, 'MODEL', 'QUEUED', now() - interval '2 minutes',
                        NULL, NULL, NULL),
                       (:waiting, '20260310000003', true, 'MODEL', 'QUEUED', now(), NULL, NULL, NULL)
                """).param("running", first).param("waiting", second).update();
        int expected = limits.model().expectedSeconds();
        assertThat(mvc.get().uri("/api/verifications/" + second)).bodyJson().isLenientlyEqualTo("""
                {"ahead": 2, "secondsLeft": %d}
                """.formatted(90 + expected));
        assertThat(mvc.get().uri("/api/verifications/" + first)).bodyJson().isLenientlyEqualTo("""
                {"modelQuestions": 40, "modelAsked": 10, "ahead": null, "secondsLeft": 90}
                """);
    }

    @Test
    void theDailyLimitCountsABatchAsAWhole() {
        assertThat(batch(me, 48)).hasStatus(202);
        assertThat(batch(me, 3)).hasStatus(429).bodyText().contains("2건까지");
        assertThat(batch(me, 2)).hasStatus(202);
        assertThat(post(me, WITH_MODEL)).hasStatus(429);
        assertThat(post(account(), WITH_MODEL)).hasStatus(202);
        assertThat(batch(me, 51)).hasStatus(400);
        assertThat(batch(me, 0)).hasStatus(400);
    }

    @Test
    void aBatchKeepsTheLinesThatCouldNotBeFound() {
        assertThat(post(me, "/batch", """
                {"targets": [{"company": "없는회사", "year": 2025, "report": "ANNUAL"},
                             {"company": "예시전자", "year": 2025, "report": "ANNUAL"}]}
                """)).hasStatus(202);
        assertThat(list(me, "?status=FAILED")).bodyJson().isLenientlyEqualTo("""
                {"total": 1, "items": [{"company": "없는회사", "state": "FAILED"}]}
                """);
        assertThat(list(me, "?status=RUNNING")).bodyJson().isLenientlyEqualTo("""
                {"total": 1, "items": [{"company": "예시전자", "state": "QUEUED"}]}
                """);
    }

    @Test
    void aBatchKeepsTheOrderItWasWrittenIn() {
        jdbc.sql("INSERT INTO company VALUES ('00000002', '나무', '000002'), ('00000003', '가지', '000003')").update();
        assertThat(post(me, "/batch", """
                {"targets": [{"company": "나무", "year": 2025, "report": "ANNUAL"},
                             {"company": "없는회사", "year": 2025, "report": "ANNUAL"},
                             {"company": "예시전자", "year": 2025, "report": "ANNUAL"},
                             {"company": "가지", "year": 2025, "report": "ANNUAL"}]}
                """)).hasStatus(202);
        assertThat(list(me, "")).bodyJson().extractingPath("$.items[*].company").asArray()
                .containsExactly("나무", "없는회사", "예시전자", "가지");
    }

    @Test
    void linesThatMeanTheSameFilingAreAddedOnce() {
        assertThat(post(me, "/batch", """
                {"targets": [{"company": "예시전자", "year": 2025, "report": "ANNUAL"},
                             {"company": "(주) 예시 전자", "year": 2025, "report": "ANNUAL"},
                             {"company": "000001", "year": 2025, "report": "ANNUAL"},
                             {"company": "예시전자", "year": 2024, "report": "ANNUAL"},
                             {"rceptNo": "20260399000001"}, {"rceptNo": "20260399000001"}]}
                """)).hasStatus(202);
        assertThat(list(me, "")).bodyJson().extractingPath("$.total").isEqualTo(3);
    }

    @Test
    void failuresBeforeTheVerificationAreForgivenUpToTheDailyLimit() {
        batch(me, 50);
        assertThat(post(me, WITH_MODEL)).hasStatus(429);
        // 없는 접수번호이거나 그 연도의 보고서가 없었다.
        jdbc.sql("UPDATE request SET state = 'FAILED', step = 'FETCH', attempts = 1").update();
        assertThat(batch(me, 49)).hasStatus(202);
        jdbc.sql("UPDATE request SET state = 'FAILED', step = 'FETCH', attempts = 1").update();
        // 50건까지만 봐준다. 99건 가운데 49건은 센다.
        assertThat(batch(me, 2)).hasStatus(429).bodyText().contains("1건까지");
    }

    @Test
    void aFailureDuringTheVerificationIsCounted() {
        batch(me, 50);
        jdbc.sql("UPDATE request SET state = 'FAILED', step = 'VERIFY', attempts = 1").update();
        assertThat(post(me, WITH_MODEL)).hasStatus(429);
    }

    @Test
    void theListShowsOnlyMyRequests() {
        post(me, "{\"company\":\"예시전자\",\"year\":2025,\"report\":\"ANNUAL\"}");
        assertThat(list(me, "?q=예시")).bodyJson().extractingPath("$.total").isEqualTo(1);
        assertThat(list(me, "?q=' OR 1=1 --")).bodyJson().extractingPath("$.total").isEqualTo(0);
        assertThat(list(account(), "")).bodyJson().extractingPath("$.total").isEqualTo(0);
    }

    @Test
    void laterRequestsOfOnePersonWaitForOthers() {
        batch(me, 3);
        assertThat(jdbc.sql("SELECT turn FROM request ORDER BY turn").query(Integer.class).list())
                .containsExactly(0, 1, 2);
    }

    @Test
    void anAccountKeepsItsOldRequests() {
        post(me, WITH_MODEL);
        jdbc.sql("UPDATE request SET created_at = now() - interval '90 days'").update();
        requests.deleteOldAnonymous();
        assertThat(jdbc.sql("SELECT count(*) FROM request").query(Integer.class).single()).isOne();
    }

    private UUID account() {
        UUID id = UUID.randomUUID();
        jdbc.sql("INSERT INTO account VALUES (:id, '2020-01-01', 99, 99)").param("id", id).update();
        return id;
    }

    private MvcTestResult batch(UUID account, int size) {
        return post(account, "/batch", IntStream.range(0, size)
                .mapToObj(i -> "{\"rceptNo\":\"20260399%06d\"}".formatted(i))
                .collect(Collectors.joining(",", "{\"targets\":[", "]}")));
    }

    private MvcTestResult post(UUID account, String json) {
        return post(account, "", json);
    }

    private MvcTestResult post(UUID account, String path, String json) {
        return mvc.post().uri("/api/verifications" + path).with(csrf())
                .with(authentication(new AccountAuthentication(account)))
                .contentType(MediaType.APPLICATION_JSON).content(json).exchange();
    }

    private MvcTestResult list(UUID account, String query) {
        return mvc.get().uri("/api/verifications" + query)
                .with(authentication(new AccountAuthentication(account))).exchange();
    }
}
