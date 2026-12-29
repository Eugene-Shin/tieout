package tieout.upload;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import org.springframework.test.web.servlet.assertj.MockMvcTester.MockMultipartMvcRequestBuilder;
import org.springframework.test.web.servlet.request.RequestPostProcessor;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;
import tieout.ApiTest;
import tieout.account.AccountAuthentication;

/** 공시 전 파일의 AI 분석. 읽는 서버와 묻는 서버는 가짜다. */
@ApiTest
class AnalysisApiTest {

    private static final UUID JOB = UUID.randomUUID();
    private static final String QUESTIONS = "{\"questions\":[{\"key\":\"k\",\"messages\":[]}]}";

    private static HttpServer server;
    private static final List<String> SENT = new ArrayList<>();
    private static String read;
    private static Runnable whileReading;
    private static int askStatus;
    /** 이미 맡긴 분석. 없으면 {}. */
    private static String current;

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    private UUID me;

    @BeforeAll
    static void start() throws IOException {
        server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
        server.createContext("/analyze", exchange -> {
            whileReading.run();
            reply(exchange, 200, read);
        });
        server.createContext("/drafts", exchange -> {
            if (exchange.getRequestURI().getPath().endsWith("/answers")) {
                reply(exchange, 200, "{\"k\":{\"content\":\"답\"}}");
            } else if (exchange.getRequestHeaders().containsKey("Transfer-Encoding")) {
                // draft.py는 크기를 적지 않은 본문을 읽지 못한다.
                reply(exchange, 400, "{}");
            } else if ("POST".equals(exchange.getRequestMethod())) {
                reply(exchange, askStatus, "{\"id\":\"" + JOB + "\"}");
            } else if ("/drafts".equals(exchange.getRequestURI().getPath())) {
                reply(exchange, 200, current);
            } else {
                reply(exchange, 200, "{\"state\":\"RUNNING\"}");
            }
        });
        server.start();
    }

    private static void reply(HttpExchange exchange, int status, String answer) throws IOException {
        SENT.add(exchange.getRequestMethod() + " " + exchange.getRequestURI() + " "
                + new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
        byte[] bytes = answer.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().add("Content-Type", "application/json");
        exchange.sendResponseHeaders(status, bytes.length);
        exchange.getResponseBody().write(bytes);
        exchange.close();
    }

    @AfterAll
    static void stop() {
        server.stop(0);
    }

    @DynamicPropertySource
    static void servers(DynamicPropertyRegistry registry) {
        registry.add("tieout.reader-url", () -> "http://127.0.0.1:" + server.getAddress().getPort());
        registry.add("tieout.asker-url", () -> "http://127.0.0.1:" + server.getAddress().getPort());
        registry.add("tieout.draft-analysis", () -> "true");
    }

    @BeforeEach
    void account() {
        SENT.clear();
        read = QUESTIONS;
        whileReading = () -> { };
        askStatus = 200;
        current = "{}";
        me = UUID.randomUUID();
        jdbc.sql("INSERT INTO account VALUES (:id, '2020-01-01', 0, 0)").param("id", me).update();
    }

    @Test
    void nothingIsReadWithoutConsentOrALogin() {
        assertThat(post("/api/analyses").with(mine())).hasStatus(400).bodyText().contains("동의");
        assertThat(post("/api/analyses").param("consent", "true").with(mine())).hasStatus(400);
        assertThat(post("/api/analyses").param("consent", "2020-01-01").with(mine())).hasStatus(400);
        assertThat(post("/api/analyses").param("consent", "2026-12-29")).hasStatus(401);
        assertThat(mvc.get().uri("/api/analyses/" + JOB)).hasStatus(401);
        assertThat(SENT).isEmpty();
    }

    @Test
    void questionsAreAskedAndThenTheFileIsReadAgainWithTheAnswers() {
        assertThat(analyze()).hasStatusOk().bodyJson().isEqualTo("{\"id\":\"" + JOB + "\"}");
        assertThat(SENT).hasSize(3).contains("GET /drafts?owner=" + me + " ", "POST /analyze 파일{}");
        assertThat(SENT.getLast()).startsWith("POST /drafts?owner=" + me).contains("\"key\":\"k\"");
        // 화면이 구한 값(web/src/lib/useFileAnalysis.test.ts)과 같아야 이어진다.
        String file = "3a3372d414b5c53565da1f0d9a30c5234d20bfd615709850c520606f5133e163";
        assertThat(SENT.getLast()).contains(file);
        assertThat(used()).isEqualTo(1);
        assertThat(agreed()).isEqualTo(1);
        assertThat(mvc.get().uri("/api/analyses/" + JOB).with(mine())).hasStatusOk().bodyText().contains("RUNNING");

        // 화면을 닫았다가 같은 파일을 다시 보내면 새로 읽거나 세지 않는다.
        SENT.clear();
        current = "{\"id\":\"" + JOB + "\",\"file\":\"" + file + "\",\"state\":\"RUNNING\"}";
        assertThat(analyze()).hasStatusOk().bodyJson().isEqualTo("{\"id\":\"" + JOB + "\"}");
        assertThat(mvc.get().uri("/api/analyses").with(mine())).bodyText().contains(file);
        assertThat(SENT).noneMatch(sent -> sent.startsWith("POST"));

        SENT.clear();
        current = current.replace("RUNNING", "ANSWERED");
        read = "{\"result\":{\"schema\":1}}";
        assertThat(analyze()).hasStatusOk().bodyJson().isEqualTo(read);
        assertThat(SENT).containsExactly("GET /drafts?owner=" + me + " ",
                "GET /drafts/" + JOB + "/answers?owner=" + me + " ", "POST /analyze 파일{\"k\":{\"content\":\"답\"}}");
        assertThat(used()).isEqualTo(1);
        assertThat(jdbc.sql("SELECT count(*) FROM request").query(Integer.class).single()).isZero();
    }

    @Test
    void aDifferentFileIsNotReadWhileOneIsAnalyzed() {
        current = "{\"id\":\"" + JOB + "\",\"file\":\"다른 파일\",\"state\":\"ANSWERED\"}";
        assertThat(analyze()).hasStatus(409);
        assertThat(SENT).noneMatch(sent -> sent.contains("/analyze"));
        assertThat(used()).isZero();
    }

    @Test
    void aFileWithNothingToAskCountsAsACodeCheck() {
        read = "{\"result\":{\"schema\":1}}";
        assertThat(analyze()).hasStatusOk().bodyJson().isEqualTo(read);
        assertThat(used()).isZero();
        assertThat(jdbc.sql("SELECT carried FROM account WHERE id = :id").param("id", me)
                .query(Integer.class).single()).isEqualTo(1);
    }

    @Test
    void deletingTheAccountStopsItsAnalysis() {
        assertThat(mvc.delete().uri("/api/account").with(csrf()).with(mine())).hasStatusOk();
        assertThat(SENT).containsExactly("DELETE /drafts?owner=" + me + " ");
    }

    @Test
    void anAnalysisThatCouldNotStartIsNotCounted() {
        askStatus = 503;
        assertThat(analyze()).hasStatus(503);
        assertThat(used()).isZero();
        // 이미 분석하는 동안 또 보낸 것은 센다.
        askStatus = 409;
        assertThat(analyze()).hasStatus(409);
        assertThat(used()).isEqualTo(1);
    }

    @Test
    void theDailyLimitsHold() {
        for (int i = 0; i < 10; i++) {
            assertThat(analyze()).hasStatusOk();
        }
        assertThat(analyze()).hasStatus(429);
        // 서비스 전체의 하루 상한(20건)에도 센다.
        jdbc.sql("INSERT INTO account VALUES (gen_random_uuid(), (now() AT TIME ZONE 'Asia/Seoul')::date, 0, 10)")
                .update();
        me = UUID.randomUUID();
        jdbc.sql("INSERT INTO account VALUES (:id, '2020-01-01', 0, 0)").param("id", me).update();
        assertThat(analyze()).hasStatus(503);
    }

    @Test
    void leavingAndTryingAgainArePassedOn() {
        assertThat(mvc.post().uri("/api/analyses/" + JOB + "/again").with(csrf()).with(mine())).hasStatus(204);
        assertThat(mvc.delete().uri("/api/analyses/" + JOB).with(csrf()).with(mine())).hasStatus(204);
        assertThat(SENT).containsExactly("POST /drafts/" + JOB + "/again?owner=" + me + " ",
                "DELETE /drafts/" + JOB + "?owner=" + me + " ");
    }

    @Test
    void aSuspendedAccountIsRefusedBeforeTheFileIsRead() {
        jdbc.sql("UPDATE account SET suspended_until = now() + interval '1 day' WHERE id = :id")
                .param("id", me).update();
        assertThat(analyze()).hasStatus(403);
        assertThat(SENT).noneMatch(sent -> sent.startsWith("POST"));
    }

    @Test
    void loggingOutStopsTheAnalysis() {
        assertThat(mvc.post().uri("/api/logout").with(csrf()).with(mine())).hasStatus(204);
        assertThat(mvc.post().uri("/api/logout").with(csrf())).hasStatus(204);
        assertThat(SENT).containsExactly("DELETE /drafts?owner=" + me + " ");
    }

    /** 가짜 서버의 스레드도 계정을 볼 수 있게 트랜잭션 없이 한다. */
    @Test
    @Transactional(propagation = Propagation.NOT_SUPPORTED)
    void anAccountDeletedWhileReadingLeavesNoAnalysis() {
        whileReading = () -> jdbc.sql("DELETE FROM account WHERE id = :id").param("id", me).update();
        assertThat(analyze()).hasStatusOk();
        assertThat(SENT).last().asString().startsWith("DELETE /drafts/" + JOB);
    }

    private int agreed() {
        return jdbc.sql("SELECT count(*) FROM consent WHERE account_id = :id AND kind = 'FILE_ANALYSIS'")
                .param("id", me).query(Integer.class).single();
    }

    private int used() {
        return jdbc.sql("SELECT carried_model FROM account WHERE id = :id").param("id", me)
                .query(Integer.class).single();
    }

    private RequestPostProcessor mine() {
        return authentication(new AccountAuthentication(me));
    }

    private MockMultipartMvcRequestBuilder analyze() {
        return post("/api/analyses").param("consent", "2026-12-29").with(mine());
    }

    private MockMultipartMvcRequestBuilder post(String path) {
        return mvc.post().uri(path).multipart().with(csrf())
                .file(new MockMultipartFile("file", "비밀.zip", null, "파일".getBytes(StandardCharsets.UTF_8)));
    }
}
