package tieout.upload;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;

import com.sun.net.httpserver.HttpServer;
import jakarta.servlet.http.Cookie;
import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import org.springframework.test.web.servlet.assertj.MockMvcTester.MockMultipartMvcRequestBuilder;
import tieout.ApiTest;
import tieout.account.AccountAuthentication;

@ApiTest
class UploadApiTest {

    private static HttpServer server;
    private static int status;
    private static String answer;
    private static String received;

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    @BeforeAll
    static void start() throws IOException {
        server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
        server.createContext("/verify", exchange -> {
            received = exchange.getRequestHeaders().getFirst("X-Sizes") + " "
                    + new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            byte[] bytes = answer.getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(status, bytes.length);
            exchange.getResponseBody().write(bytes);
            exchange.close();
        });
        server.start();
    }

    @AfterAll
    static void stop() {
        server.stop(0);
    }

    @DynamicPropertySource
    static void reader(DynamicPropertyRegistry registry) {
        registry.add("tieout.reader-url", () -> "http://127.0.0.1:" + server.getAddress().getPort());
    }

    @Test
    void theResultIsReturnedAndNothingIsStored() {
        willAnswer(200, "{\"result\":{\"schema\":1}}");
        assertThat(upload("abc", "de")).hasStatusOk().hasHeader("Cache-Control",
                "no-cache, no-store, max-age=0, must-revalidate").bodyJson().isEqualTo("{\"schema\":1}");
        assertThat(received).isEqualTo("3,2 abcde");
        assertThat(jdbc.sql("SELECT count(*) FROM request").query(Integer.class).single()).isZero();
    }

    @Test
    void theAnalysisIsClosedUnlessItIsTurnedOn() {
        assertThat(mvc.post().uri("/api/analyses").multipart().with(csrf())
                .file(new MockMultipartFile("file", "a.zip", null, new byte[] {1})).param("consent", "2026-12-29")
                .with(authentication(new AccountAuthentication(UUID.randomUUID())))).hasStatus(404);
    }

    @Test
    void aFailureIsExplained() {
        willAnswer(200, "{\"failure\":\"알고 있는 형식이 아닙니다.\"}");
        assertThat(upload("a")).hasStatus(422).bodyText().contains("알고 있는 형식이 아닙니다.");
        willAnswer(200, "{\"failure\":\"두 개입니다.\",\"refused\":true}");
        assertThat(upload("a")).hasStatus(400).bodyText().contains("두 개입니다.");
        willAnswer(503, "{}");
        assertThat(upload("a")).hasStatus(503).bodyText().contains("잠시 뒤");
    }

    @Test
    void tooManyOrEmptyFilesAreRefused() {
        assertThat(upload("a", "b", "c", "d", "e")).hasStatus(400);
        assertThat(upload("")).hasStatus(400);
    }

    @Test
    void uploadsCountTowardTheAccountsDailyLimit() {
        willAnswer(200, "{\"result\":{}}");
        UUID account = UUID.randomUUID();
        jdbc.sql("INSERT INTO account VALUES (:id, '2020-01-01', 99, 99)").param("id", account).update();
        for (int i = 0; i < 50; i++) {
            assertThat(upload("a").with(authentication(new AccountAuthentication(account)))).hasStatusOk();
        }
        assertThat(upload("a").with(authentication(new AccountAuthentication(account)))).hasStatus(429);
    }

    @Test
    void ourOwnFailuresAreNotCounted() {
        willAnswer(503, "{}");
        UUID account = UUID.randomUUID();
        jdbc.sql("INSERT INTO account VALUES (:id, '2020-01-01', 0, 0)").param("id", account).update();
        assertThat(upload("a").with(authentication(new AccountAuthentication(account)))).hasStatus(503);
        assertThat(jdbc.sql("SELECT carried FROM account WHERE id = :id").param("id", account)
                .query(Integer.class).single()).isZero();
        for (int i = 0; i < 25; i++) {
            assertThat(upload("a").cookie(new Cookie("tieout_visitor", "x"))).hasStatus(503);
        }
    }

    private static void willAnswer(int newStatus, String newAnswer) {
        status = newStatus;
        answer = newAnswer;
    }

    private MockMultipartMvcRequestBuilder upload(String... files) {
        MockMultipartMvcRequestBuilder request = mvc.post().uri("/api/uploads").multipart().with(csrf());
        for (String file : files) {
            request.file(new MockMultipartFile("file", "비밀.zip", null, file.getBytes(StandardCharsets.UTF_8)));
        }
        return request;
    }
}
