package tieout.verification;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;

import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.UUID;
import java.util.zip.GZIPOutputStream;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import org.springframework.test.web.servlet.assertj.MvcTestResult;
import tieout.ApiTest;
import tools.jackson.databind.json.JsonMapper;

@ApiTest
class VerificationApiTest {

    private static final String RCEPT_NO = "20260399000001";
    private static final String BY_NUMBER = "{\"rceptNo\":\"" + RCEPT_NO + "\"}";

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    @Autowired
    private Requests requests;

    @BeforeEach
    void companies() {
        jdbc.sql("""
                INSERT INTO company VALUES ('00000001', '예시전자', '000001'), ('00000002', '예시전자우주', '000002'),
                    ('00000003', '같은이름', '000003'), ('00000004', '같은이름', '000004')
                """).update();
    }

    @Test
    void aFilingNumberIsQueuedForTheCodeStage() {
        UUID id = created(BY_NUMBER);
        assertThat(mvc.get().uri("/api/verifications/{id}", id)).hasStatusOk().bodyJson().isLenientlyEqualTo("""
                {"rceptNo": "20260399000001", "stage": "CODE", "state": "QUEUED", "withModel": false}
                """);
    }

    @Test
    void aCompanyNameIsResolvedToItsCode() {
        UUID id = created("{\"company\":\" 예시전자 \",\"year\":2025,\"report\":\"ANNUAL\"}");
        assertThat(jdbc.sql("SELECT corp_code FROM request WHERE id = :id").param("id", id)
                .query(String.class).single()).isEqualTo("00000001");
    }

    @Test
    void aChosenCompanyIsUsedEvenWhenNamesRepeat() {
        String json = "{\"company\":\"같은이름\",%s\"year\":2025,\"report\":\"ANNUAL\"}";
        assertThat(post(json.formatted(""))).hasStatus(422).bodyText().contains("같은이름(000003), 같은이름(000004)");
        created(json.formatted("\"corpCode\":\"00000004\","));
    }

    @Test
    void aReportNotYetOpenedIsRefused() {
        assertThat(post("{\"company\":\"예시전자\",\"year\":2025,\"report\":\"Q1\"}"))
                .hasStatus(422).bodyText().contains("지금은 사업보고서, 반기보고서만");
        assertThat(mvc.get().uri("/api/session")).bodyJson().extractingPath("$.reports").asArray()
                .containsExactlyInAnyOrder("ANNUAL", "HALF");
    }

    @Test
    void anUnknownCompanyIsExplained() {
        assertThat(post("{\"company\":\"없는회사\",\"year\":2025,\"report\":\"ANNUAL\"}"))
                .hasStatus(422).bodyText().contains("회사를 찾을 수 없습니다");
    }

    @ParameterizedTest
    @ValueSource(strings = {
        "{}",
        "{\"rceptNo\":\"2026\"}",
        "{\"company\":\"예시전자\",\"year\":2025}",
        "{\"company\":\"예시전자\",\"year\":1999,\"report\":\"ANNUAL\"}",
        "{\"company\":\"예시전자\",\"year\":2025,\"report\":\"MONTHLY\"}",
    })
    void anIncompleteRequestIsRejected(String json) {
        assertThat(post(json)).hasStatus(400);
    }

    @ParameterizedTest
    @ValueSource(strings = {
        "' OR '1'='1",
        "예시전자'; DROP TABLE request; --",
        "예시전자' UNION SELECT corp_code, name, stock_code FROM company --",
        "\\'; SELECT pg_sleep(5); --",
    })
    void sqlInAnInputIsOnlyText(String text) {
        String quoted = new JsonMapper().writeValueAsString(text);
        assertThat(post("{\"company\":" + quoted + ",\"year\":2025,\"report\":\"ANNUAL\"}")).hasStatus(422);
        assertThat(post("{\"company\":\"예시전자\",\"corpCode\":" + quoted + ",\"year\":2025,\"report\":\"ANNUAL\"}"))
                .hasStatus(400);
        assertThat(post("{\"rceptNo\":" + quoted + "}")).hasStatus(400);
        assertThat(mvc.get().uri("/api/companies?q={q}", text)).hasStatusOk().bodyJson().isEqualTo("[]");
        assertThat(mvc.get().uri("/api/verifications/{id}", text)).hasStatus4xxClientError();
        assertThat(jdbc.sql("SELECT count(*) FROM request").query(Integer.class).single()).isZero();
        assertThat(jdbc.sql("SELECT count(*) FROM company").query(Integer.class).single()).isEqualTo(4);
    }

    @Test
    void aRequestWithoutTheCsrfTokenIsRejected() {
        assertThat(mvc.post().uri("/api/verifications").contentType(MediaType.APPLICATION_JSON).content(BY_NUMBER))
                .hasStatus(403);
    }

    @Test
    void theResultIsServedAsStored() {
        UUID id = created(BY_NUMBER);
        assertThat(mvc.get().uri("/api/verifications/{id}/result", id)).hasStatus(404);
        finish(id);
        assertThat(mvc.get().uri("/api/verifications/{id}", id)).bodyJson().isLenientlyEqualTo("""
                {"company": "예시전자", "title": "사업보고서 (2025.12)", "state": "DONE", "issues": 2, "errors": 1,
                 "newYear": 2026}
                """);
        assertThat(mvc.get().uri("/api/verifications/{id}/result", id)).hasStatusOk().bodyJson()
                .extractingPath("$.schema").isEqualTo(1);
    }

    @Test
    void theNewestSavedResultOfAFilingIsOpenToEveryone() {
        assertThat(mvc.get().uri("/api/filings/" + RCEPT_NO)).hasStatus(404);
        finish(created(BY_NUMBER));
        jdbc.sql("""
                INSERT INTO verification (id, rcept_no, engine, model, issues, errors, unverifiable, result, created_at)
                VALUES
                    (gen_random_uuid(), :no, 'e', 'm', 3, 1, 2, '{"model":"m"}', now() - interval '1 hour'),
                    (gen_random_uuid(), :no, '옛것', 'm', 9, 9, 9, '{}', now() - interval '1 day')
                """).param("no", RCEPT_NO).update();
        assertThat(mvc.get().uri("/api/filings/" + RCEPT_NO)).bodyJson().isLenientlyEqualTo("""
                {"company": "예시전자", "issues": 3, "model": "m"}
                """);
        assertThat(mvc.get().uri("/api/filings/" + RCEPT_NO + "/result")).bodyJson()
                .extractingPath("$.model").isEqualTo("m");
    }

    @Test
    void oldRequestsAreDeletedButTheirResultsStay() {
        UUID old = created(BY_NUMBER);
        UUID recent = created(BY_NUMBER);
        finish(old);
        jdbc.sql("UPDATE request SET created_at = now() - interval '8 days' WHERE id = :id").param("id", old).update();
        requests.deleteOldAnonymous();
        assertThat(requests.find(old)).isEmpty();
        assertThat(requests.find(recent)).isPresent();
        assertThat(jdbc.sql("SELECT count(*) FROM verification").query(Integer.class).single()).isOne();
    }

    @Test
    void anAddressThatIsNotListedIsClosed() {
        assertThat(mvc.get().uri("/api/nothing")).hasStatus(401);
        assertThat(mvc.get().uri("/actuator/env")).hasStatus(401);
    }

    @Test
    void rulesAreEmptyUntilTheWorkerUploadsThem() {
        assertThat(mvc.get().uri("/api/rules")).hasStatusOk().bodyJson().isEqualTo("[]");
        jdbc.sql("INSERT INTO rule_catalog (rules) VALUES ('[{\"id\":\"a\"}]')").update();
        assertThat(mvc.get().uri("/api/rules")).bodyJson().extractingPath("$[0].id").isEqualTo("a");
    }

    @Test
    void theListOfComparisonsIsSentAsItWasPacked() throws Exception {
        UUID id = created("{\"rceptNo\":\"" + RCEPT_NO + "\"}");
        finish(id);
        String mine = "/api/verifications/" + id + "/details";
        String filing = "/api/filings/" + RCEPT_NO + "/details";
        // 전에 저장한 결과에는 목록이 없다.
        assertThat(mvc.get().uri(mine)).hasStatus(404);
        assertThat(mvc.get().uri(filing)).hasStatus(404);
        ByteArrayOutputStream packed = new ByteArrayOutputStream();
        try (GZIPOutputStream gzip = new GZIPOutputStream(packed)) {
            gzip.write("{\"items\":[]}".getBytes(StandardCharsets.UTF_8));
        }
        jdbc.sql("UPDATE verification SET details = :details").param("details", packed.toByteArray()).update();
        for (String address : List.of(mine, filing)) {
            MvcTestResult result = mvc.get().uri(address).exchange();
            assertThat(result).hasStatusOk().hasHeader("Content-Encoding", "gzip")
                    .hasContentTypeCompatibleWith(MediaType.APPLICATION_JSON);
            assertThat(result.getMvcResult().getResponse().getContentAsByteArray()).isEqualTo(packed.toByteArray());
        }
    }

    private void finish(UUID id) {
        UUID verification = UUID.randomUUID();
        jdbc.sql("INSERT INTO filing VALUES (:no, '예시전자', '사업보고서 (2025.12)')").param("no", RCEPT_NO).update();
        jdbc.sql("""
                INSERT INTO verification (id, rcept_no, engine, issues, errors, unverifiable, result)
                VALUES (:id, :no, 'e', 2, 1, 3, '{"schema":1,"newYear":2026}')
                """).param("id", verification).param("no", RCEPT_NO).update();
        jdbc.sql("UPDATE request SET state = 'DONE', verification_id = :v WHERE id = :id")
                .param("v", verification).param("id", id).update();
    }

    private UUID created(String json) {
        MvcTestResult result = post(json);
        assertThat(result).hasStatus(202);
        byte[] body = result.getMvcResult().getResponse().getContentAsByteArray();
        return UUID.fromString(new JsonMapper().readTree(body).get("id").asString());
    }

    private MvcTestResult post(String json) {
        return mvc.post().uri("/api/verifications").with(csrf())
                .contentType(MediaType.APPLICATION_JSON).content(json).exchange();
    }
}
