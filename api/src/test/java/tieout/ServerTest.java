package tieout;

import static org.assertj.core.api.Assertions.assertThat;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.SpringBootTest.WebEnvironment;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.context.ActiveProfiles;

/** 진짜 HTTP 서버로 띄워야만 보이는 것. */
@SpringBootTest(webEnvironment = WebEnvironment.RANDOM_PORT, properties = "tieout.address-daily=2")
@ActiveProfiles("test")
class ServerTest {

    @LocalServerPort
    private int port;

    @Autowired
    private JdbcClient jdbc;

    private final HttpClient http = HttpClient.newHttpClient();

    @AfterEach
    void clean() {
        jdbc.sql("DELETE FROM request").update();
    }

    @Test
    void theSessionCookieIsHiddenFromScripts() throws Exception {
        assertThat(get("/oauth2/authorization/naver").headers().allValues("Set-Cookie"))
                .anySatisfy(cookie -> assertThat(cookie).startsWith("tieout=")
                        .contains("HttpOnly", "Secure", "SameSite=Lax"));
    }

    /** 프록시(사설 주소)가 붙인 마지막 주소로 센다. 이용자가 앞에 적어 보낸 주소를 바꿔도 한도는 그대로다. */
    @Test
    void anAddressWrittenByTheUserIsNotTrusted() throws Exception {
        assertThat(verify("198.51.100.1, 203.0.113.9")).isEqualTo(202);
        assertThat(verify("198.51.100.2, 203.0.113.9")).isEqualTo(202);
        assertThat(verify("198.51.100.3, 203.0.113.9")).isEqualTo(429);
        assertThat(verify("203.0.113.10")).isEqualTo(202);
    }

    private int verify(String forwarded) throws Exception {
        String token = "4c5b8f0e-0000-4000-8000-000000000000";
        HttpRequest request = to("/api/verifications")
                .header("X-Forwarded-For", forwarded)
                .header("Cookie", "XSRF-TOKEN=" + token)
                .header("X-XSRF-TOKEN", token)
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString("{\"rceptNo\":\"20260399000001\"}"))
                .build();
        return http.send(request, HttpResponse.BodyHandlers.ofString()).statusCode();
    }

    private HttpResponse<String> get(String path) throws Exception {
        return http.send(to(path).build(), HttpResponse.BodyHandlers.ofString());
    }

    private HttpRequest.Builder to(String path) {
        return HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path));
    }
}
