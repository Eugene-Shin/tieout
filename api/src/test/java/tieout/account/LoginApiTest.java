package tieout.account;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;

import com.nimbusds.jose.jwk.RSAKey;
import com.nimbusds.jose.jwk.gen.RSAKeyGenerator;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.PlainJWT;
import jakarta.servlet.http.Cookie;
import java.net.URLDecoder;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.Base64;
import java.util.Date;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import javax.crypto.Cipher;
import javax.crypto.Mac;
import javax.crypto.spec.IvParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Primary;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.security.oauth2.client.registration.ClientRegistrationRepository;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.context.bean.override.mockito.MockitoSpyBean;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import org.springframework.test.web.servlet.assertj.MockMvcTester.MockMvcRequestBuilder;
import org.springframework.util.LinkedMultiValueMap;
import org.springframework.util.MultiValueMap;
import org.springframework.web.util.UriComponentsBuilder;
import tieout.ApiTest;
import tieout.connect.Connections;
import tieout.usage.AccountUsage;

/** 브라우저처럼 쿠키를 들고 로그인 서비스를 다녀온다. */
@ApiTest
class LoginApiTest {

    private static final FakeLoginServer SERVER = new FakeLoginServer();
    private static final Base64.Encoder BASE64 = Base64.getUrlEncoder().withoutPadding();

    @TestConfiguration
    static class Fake {

        @Bean
        @Primary
        ClientRegistrationRepository fakeClients(ClientRegistrationRepository loginClients) {
            return id -> loginClients.findByRegistrationId(id) == null ? null
                    : SERVER.redirect(loginClients.findByRegistrationId(id));
        }
    }

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    @Autowired
    private Secrets secrets;

    @Autowired
    private AccountUsage usage;

    @MockitoBean
    private Unlinker unlinker;

    @MockitoSpyBean
    private Connections connections;

    /** 지금 브라우저의 세션 쿠키. 이름과 속성은 진짜 서버에서만 설정대로 붙는다(ServerTest). */
    private Cookie session;

    /** 시험마다 다른 이용자를 쓴다. */
    private String user;

    @BeforeEach
    void newBrowser() {
        session = null;
        user = UUID.randomUUID().toString();
        when(unlinker.unlink(any())).thenReturn(List.of());
    }

    @Test
    void anUnknownLoginServiceIsNotFound() {
        assertThat(mvc.get().uri("/oauth2/authorization/unknown")).hasStatus(404);
    }

    @Test
    void aNewLoginChoosesBeforeAnAccountIsMade() throws Exception {
        assertThat(login("naver", user, "?next=/results/1")).isEqualTo("/login?next=%2Fresults%2F1");
        assertThat(count("account")).isZero();
        assertThat(send(mvc.get().uri("/api/session"))).satisfies(body ->
                assertThat(body.getContentAsString()).contains("\"pending\":\"NAVER\"", "\"logins\":null"));
        for (String terms : new String[] {"", "?terms=true", "?terms=2026-12-30"}) {
            assertThat(send(mvc.post().uri("/api/account" + terms).with(csrf())).getStatus()).isEqualTo(400);
        }
        assertThat(count("account")).isZero();
        String before = session.getValue();
        assertThat(send(mvc.post().uri("/api/account?terms=2026-12-30.3").with(csrf())).getStatus()).isEqualTo(204);
        assertThat(session.getValue()).isNotEqualTo(before);
        assertThat(sessionBody()).contains("\"logins\":[{\"provider\":\"NAVER\"", "\"pending\":null");
        assertThat(count("account")).isOne();
        assertThat(count("consent")).isOne();

        session = null;
        assertThat(login("naver", user, "?next=/results/1")).isEqualTo("/results/1");
        assertThat(count("account")).isOne();
    }

    @Test
    void onlyTheIdentifierIsAskedForAndKept() throws Exception {
        MockHttpServletResponse start = send(mvc.get().uri("/oauth2/authorization/naver"));
        MultiValueMap<String, String> asked = query(start);
        assertThat(asked.getFirst("scope")).isEqualTo("openid");
        assertThat(asked.getFirst("code_challenge_method")).isEqualTo("S256");
        assertThat(asked.getFirst("redirect_uri")).isEqualTo("http://localhost:3000/login/oauth2/code/naver");

        signUp("naver", user);
        assertThat(SERVER.asked().getFirst("code_verifier")).isNotBlank();
        byte[] kept = jdbc.sql("SELECT refresh_token FROM login").query(byte[].class).single();
        assertThat(new String(kept, StandardCharsets.ISO_8859_1)).doesNotContain("refresh-");
        assertThat(secrets.decrypt(kept)).startsWith("refresh-");
        // 접근 토큰, ID 토큰, 식별자는 세션 표에 남지 않는다.
        assertThat(jdbc.sql("""
                SELECT count(*) FROM spring_session_attributes
                WHERE position(:access IN attribute_bytes) > 0 OR position(:user IN attribute_bytes) > 0
                """)
                .param("access", "access-".getBytes(StandardCharsets.UTF_8))
                .param("user", user.getBytes(StandardCharsets.UTF_8))
                .query(Integer.class).single()).isZero();
    }

    @Test
    void aNewLoginCanBeConnectedToTheAccountUsedBefore() throws Exception {
        signUp("naver", user);
        session = null;
        login("kakao", user, "");
        assertThat(login("naver", user, "?connect&next=/account")).isEqualTo("/account");
        assertThat(count("account")).isOne();
        assertThat(sessionBody()).contains("\"provider\":\"NAVER\"", "\"provider\":\"KAKAO\"");
    }

    @Test
    void anUnfinishedLoginIsNotConnectedUnlessAsked() throws Exception {
        signUp("naver", user);
        session = null;
        login("kakao", user, "");
        login("naver", user, "");
        assertThat(sessionBody()).contains("\"provider\":\"NAVER\"").doesNotContain("\"provider\":\"KAKAO\"");
    }

    @Test
    void aLoginIsConnectedFromTheAccountScreen() throws Exception {
        signUp("naver", user);
        assertThat(login("kakao", user, "?connect&next=/account")).isEqualTo("/account");
        assertThat(sessionBody()).contains("\"provider\":\"NAVER\"", "\"provider\":\"KAKAO\"");
        assertThat(login("kakao", user + "-other", "?connect&next=/account")).isEqualTo("/account?error=duplicate");
    }

    @Test
    void aLoginOfAnotherAccountIsNotConnected() throws Exception {
        signUp("kakao", user);
        session = null;
        signUp("naver", user);
        assertThat(login("kakao", user, "?connect")).isEqualTo("/account?error=taken");
        assertThat(sessionBody()).contains("\"provider\":\"NAVER\"").doesNotContain("\"provider\":\"KAKAO\"");
        assertThat(count("account")).isEqualTo(2);
    }

    @Test
    void theLastLoginCannotBeDisconnected() throws Exception {
        signUp("naver", user);
        assertThat(send(mvc.delete().uri("/api/account/logins/NAVER").with(csrf())).getStatus()).isEqualTo(409);
        login("kakao", user, "?connect");
        assertThat(send(mvc.delete().uri("/api/account/logins/NAVER").with(csrf())).getStatus()).isEqualTo(200);
        assertThat(sessionBody()).contains("\"provider\":\"KAKAO\"").doesNotContain("\"provider\":\"NAVER\"");
    }

    @Test
    void disconnectingALoginSignsOutOtherBrowsers() throws Exception {
        signUp("naver", user);
        login("kakao", user, "?connect");
        Cookie mine = session;
        session = null;
        login("naver", user, "");
        Cookie other = session;
        session = mine;
        assertThat(send(mvc.delete().uri("/api/account/logins/NAVER").with(csrf())).getStatus()).isEqualTo(200);
        assertThat(sessionBody()).contains("KAKAO");
        verify(connections).removeAll(any());
        session = other;
        assertThat(sessionBody()).contains("\"logins\":null");
    }

    @Test
    void deletingAnAccountSignsOutEveryBrowser() throws Exception {
        signUp("naver", user);
        Cookie first = session;
        session = null;
        login("naver", user, "");
        assertThat(send(mvc.delete().uri("/api/account").with(csrf())).getStatus()).isEqualTo(200);
        assertThat(count("account")).isZero();
        session = first;
        assertThat(sessionBody()).contains("\"logins\":null");
    }

    @Test
    void deletingAndSigningUpAgainDoesNotRefillTheDailyLimit() throws Exception {
        signUp("naver", user);
        for (int i = 0; i < 3; i++) {
            assertThat(send(mvc.post().uri("/api/verifications").with(csrf()).contentType(MediaType.APPLICATION_JSON)
                    .content("{\"rceptNo\":\"20260399000001\",\"withModel\":true}")).getStatus()).isEqualTo(202);
        }
        assertThat(sessionBody()).contains("\"left\":47", "\"left\":7");
        // 공시를 찾지 못한 것은 빼 주지만, 지우고 다시 가입하면 빼 준 것까지 센다.
        jdbc.sql("UPDATE request SET state = 'FAILED', step = 'FETCH' WHERE id = (SELECT id FROM request LIMIT 1)")
                .update();
        assertThat(sessionBody()).contains("\"left\":48", "\"left\":8");
        send(mvc.delete().uri("/api/account").with(csrf()));
        session = null;
        signUp("naver", user);
        assertThat(sessionBody()).contains("\"left\":47", "\"left\":8");
    }

    @Test
    void aNoticeIsShownToEveryoneOrOnlyToItsAccount() throws Exception {
        signUp("naver", user);
        jdbc.sql("""
                INSERT INTO notice (account_id, title, body, link, shown_from, shown_until) VALUES
                    (NULL, '약관 변경', '바뀌는 내용', '/terms', now() - interval '1 day', now() + interval '1 day'),
                    ((SELECT id FROM account), '이용 제한', '이유', NULL, now() - interval '1 day', now() + interval '1 day'),
                    (NULL, '지난 알림', '', NULL, now() - interval '2 day', now() - interval '1 day'),
                    (NULL, '다음 알림', '', NULL, now() + interval '1 day', now() + interval '2 day')
                """).update();
        assertThat(sessionBody()).contains("약관 변경", "\"link\":\"/terms\"", "이용 제한")
                .doesNotContain("지난 알림", "다음 알림");
        session = null;
        assertThat(sessionBody()).contains("약관 변경").doesNotContain("이용 제한");
    }

    @Test
    void aSuspendedAccountCannotVerifyEvenAfterSigningUpAgain() throws Exception {
        signUp("naver", user);
        jdbc.sql("UPDATE account SET suspended_until = '2999-01-01T09:00+09'").update();
        assertThat(verifyOne()).satisfies(answer -> {
            assertThat(answer.getStatus()).isEqualTo(403);
            assertThat(answer.getContentAsString()).contains("2999년 1월 1일 9시 0분까지");
        });
        assertThat(send(mvc.get().uri("/api/verifications")).getStatus()).isEqualTo(200);

        send(mvc.delete().uri("/api/account").with(csrf()));
        jdbc.sql("UPDATE deleted_usage SET day = day - 3").update();
        usage.forgetDeleted();
        session = null;
        signUp("naver", user);
        assertThat(verifyOne().getStatus()).isEqualTo(403);

        jdbc.sql("UPDATE account SET suspended_until = now() - interval '1 minute'").update();
        assertThat(verifyOne().getStatus()).isEqualTo(202);
        jdbc.sql("UPDATE deleted_usage SET suspended_until = now() - interval '1 minute'").update();
        usage.forgetDeleted();
        assertThat(count("deleted_usage")).isZero();
    }

    @Test
    void aDisconnectedLoginDoesNotEscapeTheSuspensionOrTheLimit() throws Exception {
        signUp("naver", user);
        login("kakao", user, "?connect");
        assertThat(verifyOne().getStatus()).isEqualTo(202);
        jdbc.sql("UPDATE account SET suspended_until = now() + interval '1 day'").update();
        assertThat(send(mvc.delete().uri("/api/account/logins/NAVER").with(csrf())).getStatus()).isEqualTo(200);
        session = null;
        signUp("naver", user);
        assertThat(sessionBody()).contains("\"left\":49");
        assertThat(verifyOne().getStatus()).isEqualTo(403);

        // docs/service.md의 정지 풀기
        jdbc.sql("""
                WITH lifted AS (SELECT suspended_until AS until FROM account LIMIT 1),
                     kept AS (UPDATE deleted_usage SET suspended_until = NULL FROM lifted WHERE suspended_until = until)
                UPDATE account SET suspended_until = NULL FROM lifted WHERE suspended_until = until
                """).update();
        assertThat(verifyOne().getStatus()).isEqualTo(202);
        assertThat(jdbc.sql("SELECT count(suspended_until) FROM deleted_usage").query(Integer.class).single()).isZero();
    }

    @Test
    void aLaterAccountDoesNotEraseTheSuspensionOfALogin() throws Exception {
        signUp("naver", user);
        login("kakao", user, "?connect");
        jdbc.sql("UPDATE account SET suspended_until = now() + interval '1 day'").update();
        send(mvc.delete().uri("/api/account/logins/NAVER").with(csrf()));
        session = null;
        signUp("kakao", user + "-2");
        login("naver", user, "?connect");
        send(mvc.delete().uri("/api/account/logins/NAVER").with(csrf()));
        session = null;
        signUp("naver", user);
        assertThat(verifyOne().getStatus()).isEqualTo(403);
    }

    private MockHttpServletResponse verifyOne() throws Exception {
        return send(mvc.post().uri("/api/verifications").with(csrf()).contentType(MediaType.APPLICATION_JSON)
                .content("{\"rceptNo\":\"20260399000001\"}"));
    }

    @Test
    void loggingOutEndsTheSession() throws Exception {
        signUp("naver", user);
        Cookie used = session;
        assertThat(send(mvc.post().uri("/api/logout").with(csrf())).getStatus()).isEqualTo(204);
        session = used;
        assertThat(sessionBody()).contains("\"logins\":null");
    }

    @ParameterizedTest
    @CsvSource({"//evil.example", "/\\evil.example", "https://evil.example", "'/a\r\nSet-Cookie: x=1'"})
    void theReturnAddressIsAlwaysOurs(String next) throws Exception {
        signUp("naver", user);
        session = null;
        assertThat(finish("naver", user, start("naver", "?next={next}", next))).isEqualTo("/");
    }

    @ParameterizedTest
    @CsvSource({
        "https://evil.example, naver-id, true, true",
        "https://nid.naver.com, another-app, true, true",
        "https://nid.naver.com, naver-id, false, true",
        "https://nid.naver.com, naver-id, true, false",
    })
    void aForgedAnswerIsRefused(String issuer, String audience, boolean sameNonce, boolean sameState)
            throws Exception {
        MultiValueMap<String, String> start = start("naver", "");
        String code = UUID.randomUUID().toString();
        SERVER.willAnswer(code, issuer, audience, user, sameNonce ? start.getFirst("nonce") : "another");
        assertThat(send(mvc.get().uri("/login/oauth2/code/naver?code={code}&state={state}", code,
                sameState ? state(start) : "another")).getHeader("Location")).isEqualTo("/login?next=%2F&error=failed");
        assertThat(sessionBody()).contains("\"pending\":null");
    }

    @Test
    void cancellingAtTheProviderReturnsToTheLoginScreen() throws Exception {
        MultiValueMap<String, String> start = start("kakao", "");
        assertThat(send(mvc.get().uri("/login/oauth2/code/kakao?error=access_denied&state={state}", state(start)))
                .getHeader("Location")).isEqualTo("/login?next=%2F");
    }

    @Test
    void aFailedLoginKeepsWhereThePersonWasGoing() throws Exception {
        start("naver", "?next=/results/1");
        assertThat(send(mvc.get().uri("/login/oauth2/code/naver?code=a&state=another")).getHeader("Location"))
                .isEqualTo("/login?next=%2Fresults%2F1&error=failed");
        signUp("naver", user);
        start("kakao", "?connect");
        assertThat(send(mvc.get().uri("/login/oauth2/code/kakao?code=a&state=another")).getHeader("Location"))
                .isEqualTo("/account?error=failed");
    }

    @Test
    void anUnsetProviderIsNotOffered() throws Exception {
        assertThat(sessionBody()).contains("\"providers\":[\"NAVER\",\"KAKAO\"]");
        assertThat(send(mvc.get().uri("/oauth2/authorization/google")).getStatus()).isGreaterThanOrEqualTo(400);
    }

    @Test
    void anAccountNeedsALogin() throws Exception {
        assertThat(send(mvc.post().uri("/api/account?terms=2026-12-30.3").with(csrf())).getStatus()).isEqualTo(409);
        assertThat(send(mvc.delete().uri("/api/account").with(csrf())).getStatus()).isEqualTo(401);
        assertThat(send(mvc.get().uri("/api/verifications")).getStatus()).isEqualTo(401);
    }

    @Test
    void unlinkingAtKakaoDeletesAnAccountWithNoOtherLogin() throws Exception {
        signUp("kakao", user);
        assertThat(verifyOne().getStatus()).isEqualTo(202);
        String event = SERVER.event("secevent+jwt", unlinked(Instant.now().plusSeconds(1)));
        assertThat(kakao(event).getStatus()).isEqualTo(202);
        assertThat(count("account")).isZero();
        assertThat(sessionBody()).contains("\"logins\":null");
        verify(unlinker, never()).unlink(any());
        // 같은 알림이 다시 온다.
        assertThat(kakao(event).getStatus()).isEqualTo(202);
        session = null;
        signUp("kakao", user);
        assertThat(sessionBody()).contains("\"left\":49");
    }

    @Test
    void unlinkingAtKakaoKeepsAnAccountWithAnotherLogin() throws Exception {
        signUp("naver", user);
        login("kakao", user, "?connect");
        assertThat(kakao(SERVER.event("secevent+jwt", unlinked(Instant.now().plusSeconds(1)))).getStatus())
                .isEqualTo(202);
        assertThat(sessionBody()).contains("\"logins\":null");
        verify(connections).removeAll(any());
        login("naver", user, "");
        assertThat(sessionBody()).contains("\"provider\":\"NAVER\"").doesNotContain("\"provider\":\"KAKAO\"");
    }

    @Test
    void aLateUnlinkDoesNotTouchALoginMadeAfterIt() throws Exception {
        signUp("kakao", user);
        assertThat(kakao(SERVER.event("secevent+jwt", unlinked(Instant.now().minusSeconds(60)))).getStatus())
                .isEqualTo(202);
        assertThat(count("account")).isOne();

        // 끊은 뒤에 다시 로그인했는데, 처음에 받지 못한 알림이 다시 온다.
        jdbc.sql("UPDATE login SET created_at = now() - interval '1 day'").update();
        String event = SERVER.event("secevent+jwt", unlinked(Instant.now().minusSeconds(60)));
        session = null;
        login("kakao", user, "");
        assertThat(kakao(event).getStatus()).isEqualTo(202);
        assertThat(count("account")).isOne();
        assertThat(sessionBody()).contains("\"provider\":\"KAKAO\"");
    }

    @Test
    void anUnfinishedCleanupIsFinishedByTheNextNotice() throws Exception {
        signUp("naver", user);
        login("kakao", user, "?connect");
        String event = SERVER.event("secevent+jwt", unlinked(Instant.now().plusSeconds(1)));
        doThrow(new IllegalStateException()).doCallRealMethod().when(connections).removeAll(any());
        assertThat(mvc.post().uri("/api/webhooks/kakao").content(event)).hasFailed();
        assertThat(kakao(event).getStatus()).isEqualTo(202);
        assertThat(jdbc.sql("SELECT provider FROM login").query(String.class).list()).containsExactly("NAVER");
    }

    @Test
    void otherKakaoEventsAndUnknownUsersAreOnlyAccepted() throws Exception {
        signUp("naver", user);
        assertThat(kakao(SERVER.event("secevent+jwt", unlinked(Instant.now().plusSeconds(1)))).getStatus())
                .isEqualTo(202);
        login("kakao", user, "?connect");
        String linked = SERVER.event("secevent+jwt", event("https://kauth.kakao.com", "kakao-id", "user-linked",
                Instant.now().plusSeconds(1)));
        MockHttpServletResponse answer = kakao(linked);
        assertThat(answer.getStatus()).isEqualTo(202);
        assertThat(answer.getContentAsString()).isEmpty();
        assertThat(sessionBody()).contains("\"provider\":\"KAKAO\"");
    }

    @Test
    void aForgedKakaoEventIsRefused() throws Exception {
        signUp("kakao", user);
        Instant now = Instant.now().plusSeconds(1);
        RSAKey stranger = new RSAKeyGenerator(2048).keyID("k").generate();
        Map<String, String> forged = Map.of(
                "가", "invalid_request",
                "a".repeat(20_000), "invalid_request",
                SERVER.event("secevent+jwt", event("https://evil.example", "kakao-id", "user-unlinked", now)),
                "invalid_issuer",
                SERVER.event("secevent+jwt", event("https://kauth.kakao.com", "another-app", "user-unlinked", now)),
                "invalid_audience",
                // 같은 키로 서명한 로그인 토큰
                SERVER.event("JWT", unlinked(now)), "invalid_key",
                FakeLoginServer.signed(stranger, "secevent+jwt", unlinked(now)), "invalid_key",
                new PlainJWT(unlinked(now)).serialize(), "invalid_request");
        for (Map.Entry<String, String> one : forged.entrySet()) {
            MockHttpServletResponse answer = kakao(one.getKey());
            assertThat(answer.getStatus()).isEqualTo(400);
            assertThat(answer.getContentType()).startsWith("application/json");
            assertThat(answer.getContentAsString()).contains("\"err\":\"" + one.getValue() + "\"");
        }
        assertThat(mvc.get().uri("/api/webhooks/kakao")).hasStatus(404);
        assertThat(mvc.post().uri("/api/webhooks/other")).hasStatus(404);
        assertThat(count("account")).isOne();
    }

    @Test
    void unlinkingAtNaverCleansUpTheSameWay() throws Exception {
        signUp("naver", user);
        long now = Instant.now().getEpochSecond();
        assertThat(naver(user, now - 60, "naver-secret").getStatus()).isEqualTo(204);
        assertThat(naver(user, now + 1, "another-secret").getStatus()).isEqualTo(400);
        assertThat(count("account")).isOne();
        login("kakao", user, "?connect");
        assertThat(naver(user, now + 1, "naver-secret").getStatus()).isEqualTo(204);
        assertThat(sessionBody()).contains("\"logins\":null");
        login("kakao", user, "");
        assertThat(sessionBody()).contains("\"provider\":\"KAKAO\"").doesNotContain("\"provider\":\"NAVER\"");

        session = null;
        signUp("naver", user);
        assertThat(count("account")).isEqualTo(2);
        for (int i = 0; i < 2; i++) {
            assertThat(naver(user, now + 1, "naver-secret").getStatus()).isEqualTo(204);
            assertThat(count("account")).isOne();
        }
    }

    @Test
    void aBrokenNaverNoticeIsRefused() throws Exception {
        assertThat(mvc.post().uri("/api/webhooks/naver")).hasStatus(400);
        // 서명은 맞고 내용이 깨진 것
        for (String[] bad : new String[][] {{"가", "1"}, {"AAAA", "1"}, {"A".repeat(43), "1"}, {"AAAA", "x"}}) {
            assertThat(naver("naver-id", bad[0], bad[1], "naver-secret").getStatus()).isEqualTo(400);
        }
        assertThat(naver("another-app", "AAAA", "1", "naver-secret").getStatus()).isEqualTo(400);
    }

    /** 네이버 문서의 예제대로 암호를 걸고 서명한다. */
    private MockHttpServletResponse naver(String subject, long at, String secret) throws Exception {
        byte[] iv = new byte[16];
        new SecureRandom().nextBytes(iv);
        Cipher cipher = Cipher.getInstance("AES/CBC/PKCS5Padding");
        cipher.init(Cipher.ENCRYPT_MODE, new SecretKeySpec(md5(secret), "AES"), new IvParameterSpec(iv));
        byte[] hidden = cipher.doFinal(subject.getBytes(StandardCharsets.UTF_8));
        return naver("naver-id", BASE64.encodeToString(ByteBuffer.allocate(iv.length + hidden.length).put(iv)
                .put(hidden).array()), Long.toString(at), secret);
    }

    private MockHttpServletResponse naver(String client, String hidden, String at, String secret) throws Exception {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(md5(secret), "HmacSHA256"));
        String signature = BASE64.encodeToString(mac.doFinal(("clientId=" + client + "&encryptUniqueId=" + hidden
                + "&timestamp=" + at).getBytes(StandardCharsets.UTF_8)));
        return mvc.post().uri("/api/webhooks/naver").contentType(MediaType.APPLICATION_FORM_URLENCODED)
                .param("clientId", client).param("encryptUniqueId", hidden).param("timestamp", at)
                .param("signature", signature).exchange().getResponse();
    }

    private static byte[] md5(String secret) throws Exception {
        return MessageDigest.getInstance("MD5").digest(secret.getBytes(StandardCharsets.UTF_8));
    }

    private JWTClaimsSet unlinked(Instant at) {
        return event("https://kauth.kakao.com", "kakao-id", "user-unlinked", at);
    }

    private JWTClaimsSet event(String issuer, String audience, String type, Instant at) {
        return new JWTClaimsSet.Builder().issuer(issuer).audience(audience).subject(user).issueTime(Date.from(at))
                .claim("toe", at.getEpochSecond())
                .claim("events", Map.of("https://schemas.openid.net/secevent/oauth/event-type/" + type,
                        Map.of("subject", Map.of("subject_type", "iss-sub", "iss", issuer, "sub", user))))
                .build();
    }

    /** 카카오는 쿠키 없이 보낸다. */
    private MockHttpServletResponse kakao(String event) {
        return mvc.post().uri("/api/webhooks/kakao").contentType("application/secevent+jwt").content(event)
                .exchange().getResponse();
    }

    private void signUp(String provider, String subject) throws Exception {
        login(provider, subject, "");
        assertThat(send(mvc.post().uri("/api/account?terms=2026-12-30.3").with(csrf())).getStatus()).isEqualTo(204);
    }

    /** 다녀온 뒤 옮겨 가는 주소를 돌려준다. */
    private String login(String provider, String subject, String query) throws Exception {
        return finish(provider, subject, start(provider, query));
    }

    private MultiValueMap<String, String> start(String provider, String query, Object... values) throws Exception {
        return query(send(mvc.get().uri("/oauth2/authorization/" + provider + query, values)));
    }

    private String finish(String provider, String subject, MultiValueMap<String, String> start) throws Exception {
        String code = UUID.randomUUID().toString();
        String issuer = "naver".equals(provider) ? "https://nid.naver.com" : "https://kauth.kakao.com";
        SERVER.willAnswer(code, issuer, provider + "-id", subject, start.getFirst("nonce"));
        return send(mvc.get().uri("/login/oauth2/code/{provider}?code={code}&state={state}", provider, code,
                state(start))).getHeader("Location");
    }

    private static String state(MultiValueMap<String, String> start) {
        return URLDecoder.decode(start.getFirst("state"), StandardCharsets.UTF_8);
    }

    private static MultiValueMap<String, String> query(MockHttpServletResponse start) {
        MultiValueMap<String, String> query = new LinkedMultiValueMap<>(
                UriComponentsBuilder.fromUriString(start.getHeader("Location")).build().getQueryParams());
        query.replaceAll((name, values) -> values.stream()
                .map(value -> "state".equals(name) ? value
                        : URLDecoder.decode(value, StandardCharsets.UTF_8))
                .toList());
        return query;
    }

    private String sessionBody() throws Exception {
        return send(mvc.get().uri("/api/session")).getContentAsString();
    }

    private int count(String table) {
        return jdbc.sql("SELECT count(*) FROM " + table).query(Integer.class).single();
    }

    private MockHttpServletResponse send(MockMvcRequestBuilder request) {
        MockHttpServletResponse response = request.with((MockHttpServletRequest sent) -> {
            if (session != null) {
                sent.setCookies(session);
            }
            return sent;
        }).exchange().getMvcResult().getResponse();
        if (response.getCookie("SESSION") != null) {
            session = response.getCookie("SESSION").getMaxAge() == 0 ? null : response.getCookie("SESSION");
        }
        return response;
    }
}
