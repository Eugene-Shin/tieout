package tieout.account;

import com.nimbusds.jose.JOSEException;
import com.nimbusds.jose.JOSEObjectType;
import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.RSASSASigner;
import com.nimbusds.jose.jwk.JWKSet;
import com.nimbusds.jose.jwk.RSAKey;
import com.nimbusds.jose.jwk.gen.RSAKeyGenerator;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.Date;
import java.util.LinkedHashMap;
import java.util.Map;
import org.springframework.security.oauth2.client.registration.ClientRegistration;
import org.springframework.util.MultiValueMap;
import org.springframework.web.util.UriComponentsBuilder;
import tools.jackson.databind.json.JsonMapper;

/** 토큰과 공개키를 주는 가짜 로그인 서비스. 서명한 ID 토큰을 진짜처럼 돌려준다. */
final class FakeLoginServer {

    private final HttpServer server;
    private final RSAKey key;
    private final Map<String, String> answers = new LinkedHashMap<>();
    private MultiValueMap<String, String> asked;

    FakeLoginServer() {
        try {
            key = new RSAKeyGenerator(2048).keyID("k").generate();
            server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        } catch (JOSEException e) {
            throw new IllegalStateException(e);
        }
        server.createContext("/token", exchange -> {
            String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            asked = UriComponentsBuilder.fromUriString("/?" + body).build().getQueryParams();
            answer(exchange, answers.get(asked.getFirst("code")));
        });
        server.createContext("/keys", exchange -> answer(exchange, new JWKSet(key).toString()));
        server.start();
    }

    ClientRegistration redirect(ClientRegistration registration) {
        String base = "http://127.0.0.1:" + server.getAddress().getPort();
        return ClientRegistration.withClientRegistration(registration)
                .tokenUri(base + "/token")
                .jwkSetUri(base + "/keys")
                .build();
    }

    /** 이 코드로 토큰을 물으면 이 이용자라고 답한다. */
    void willAnswer(String code, String issuer, String audience, String subject, String nonce) throws Exception {
        SignedJWT token = new SignedJWT(new JWSHeader.Builder(JWSAlgorithm.RS256).keyID("k").build(),
                new JWTClaimsSet.Builder().issuer(issuer).audience(audience).subject(subject).claim("nonce", nonce)
                        .issueTime(new Date()).expirationTime(Date.from(Instant.now().plusSeconds(600))).build());
        token.sign(new RSASSASigner(key));
        answers.put(code, new JsonMapper().writeValueAsString(Map.of(
                "access_token", "access-" + code, "token_type", "bearer", "expires_in", 3600,
                "refresh_token", "refresh-" + code, "id_token", token.serialize())));
    }

    /** 카카오의 계정 상태 변경 알림. type은 보통 secevent+jwt이다. */
    String event(String type, JWTClaimsSet claims) throws JOSEException {
        return signed(key, type, claims);
    }

    static String signed(RSAKey key, String type, JWTClaimsSet claims) throws JOSEException {
        SignedJWT token = new SignedJWT(new JWSHeader.Builder(JWSAlgorithm.RS256).keyID(key.getKeyID())
                .type(new JOSEObjectType(type)).build(), claims);
        token.sign(new RSASSASigner(key));
        return token.serialize();
    }

    /** 마지막 토큰 요청에 담겨 온 값. */
    MultiValueMap<String, String> asked() {
        return asked;
    }

    private static void answer(HttpExchange exchange, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().add("Content-Type", "application/json");
        exchange.sendResponseHeaders(200, bytes.length);
        try (exchange) {
            exchange.getResponseBody().write(bytes);
        }
    }
}
