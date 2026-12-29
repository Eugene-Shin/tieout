package tieout.connect;

import static org.assertj.core.api.Assertions.assertThat;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.security.Principal;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.stream.Stream;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.SpringBootTest.WebEnvironment;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.oauth2.core.AuthorizationGrantType;
import org.springframework.security.oauth2.core.OAuth2AccessToken;
import org.springframework.security.oauth2.core.OAuth2RefreshToken;
import org.springframework.security.oauth2.server.authorization.OAuth2Authorization;
import org.springframework.security.oauth2.server.authorization.OAuth2AuthorizationService;
import org.springframework.test.context.ActiveProfiles;
import tieout.AtOnce;

/** 같은 갱신 토큰이 동시에 와도 하나만 새 토큰을 받는다. 진짜 트랜잭션이라 되돌리지 않고 지운다. */
@SpringBootTest(webEnvironment = WebEnvironment.RANDOM_PORT)
@ActiveProfiles("test")
class SameTokenTwiceTest {

    private static final String APP = "https://app.example.com/same-token.json";

    @LocalServerPort
    private int port;

    @Autowired
    private JdbcClient jdbc;

    @Autowired
    private OAuth2AuthorizationService authorizations;

    @Autowired
    private Apps apps;

    @AfterEach
    void clean() {
        jdbc.sql("DELETE FROM oauth2_authorization").update();
        jdbc.sql("DELETE FROM connected_app").update();
    }

    @Test
    void onlyOneGetsANewToken() {
        jdbc.sql("INSERT INTO connected_app VALUES (:id, 'x', ARRAY['https://app.example.com/callback'])")
                .param("id", APP).update();
        Instant now = Instant.now();
        authorizations.save(OAuth2Authorization.withRegisteredClient(apps.findByClientId(APP))
                .principalName(UUID.randomUUID().toString())
                .authorizationGrantType(AuthorizationGrantType.AUTHORIZATION_CODE)
                .authorizedScopes(Set.of("read"))
                .attribute(Principal.class.getName(),
                        UsernamePasswordAuthenticationToken.authenticated("x", null, List.of()))
                .accessToken(new OAuth2AccessToken(OAuth2AccessToken.TokenType.BEARER, "access", now,
                        now.plusSeconds(600), Set.of("read")))
                .refreshToken(new OAuth2RefreshToken("same", now, now.plusSeconds(600)))
                .build());
        HttpRequest request = HttpRequest.newBuilder(URI.create("http://localhost:" + port + "/oauth2/token"))
                .header("Content-Type", "application/x-www-form-urlencoded")
                .POST(HttpRequest.BodyPublishers.ofString(
                        "grant_type=refresh_token&refresh_token=same&client_id=" + APP))
                .build();
        HttpClient http = HttpClient.newHttpClient();
        List<CompletableFuture<String>> answers = Stream.generate(() ->
                http.sendAsync(request, HttpResponse.BodyHandlers.ofString()).thenApply(HttpResponse::body))
                .limit(8).toList();
        assertThat(answers.stream().map(CompletableFuture::join).toList())
                .filteredOn(body -> body.contains("access_token")).hasSize(1);
        assertThat(jdbc.sql("SELECT count(*) FROM oauth2_authorization").query(Integer.class).single()).isZero();
    }

    /** 세션 표는 다른 트랜잭션으로 읽는다. 토큰 트랜잭션이 DB 연결을 모두 쥔 채 그 연결을 기다리면 안 된다. */
    @Test
    void sessionCookiesDoNotUseUpTheConnections() throws InterruptedException {
        String cookie = "tieout=" + Base64.getEncoder().encodeToString(UUID.randomUUID().toString().getBytes(
                StandardCharsets.UTF_8));
        HttpRequest request = HttpRequest.newBuilder(URI.create("http://localhost:" + port + "/oauth2/token"))
                .header("Content-Type", "application/x-www-form-urlencoded")
                .header("Cookie", cookie)
                .timeout(Duration.ofSeconds(10))
                .POST(HttpRequest.BodyPublishers.ofString(
                        "grant_type=refresh_token&refresh_token=none&client_id=" + APP))
                .build();
        HttpClient http = HttpClient.newHttpClient();
        assertThat(AtOnce.run(40, () -> http.send(request, HttpResponse.BodyHandlers.ofString()).statusCode()))
                .containsOnly(401);
    }
}
