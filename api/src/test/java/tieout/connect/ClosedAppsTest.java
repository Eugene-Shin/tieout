package tieout.connect;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;

import java.time.Duration;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.http.MediaType;
import org.springframework.session.FindByIndexNameSessionRepository;
import org.springframework.session.Session;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import tieout.ApiTest;
import tieout.account.AccountAuthentication;

/** 앱 연결과 심사용 로그인을 열지 않은 배포. */
@ApiTest
@TestPropertySource(properties = {"tieout.apps=false", "tieout.review-hash="})
class ClosedAppsTest {

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private FindByIndexNameSessionRepository<? extends Session> sessions;

    @Autowired
    private ConfigurableApplicationContext context;

    @ParameterizedTest
    @ValueSource(strings = {"/mcp", "/oauth2/authorize?client_id=https://app.example.com/a.json&response_type=code",
        "/oauth2/token", "/oauth2/revoke", "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp", "/api/connect",
        "/api/drafts/00000000-0000-4000-8000-000000000000"})
    void addressesForAppsLookMissing(String path) {
        var account = authentication(new AccountAuthentication(UUID.randomUUID()));
        assertThat(mvc.get().uri(path).with(account)).hasStatus(404);
        assertThat(mvc.post().uri(path).with(account)).hasStatus(404);
        assertThat(mvc.post().uri(path)).hasStatus(404);
    }

    @Test
    void theScreenIsToldAndTheRestStillWorks() {
        assertThat(mvc.get().uri("/api/session")).bodyJson().extractingPath("$.appsOpen").isEqualTo(false);
        assertThat(mvc.get().uri("/oauth2/authorization/naver")).hasStatus3xxRedirection();
        assertThat(mvc.get().uri("/api/account/apps")).hasStatus(401);
    }

    @Test
    void theReviewLoginLooksMissing() {
        assertThat(mvc.get().uri("/api/review")).hasStatus(404);
        for (String password : new String[] {"", "correct horse battery staple"}) {
            assertThat(mvc.post().uri("/api/review").with(csrf()).contentType(MediaType.APPLICATION_JSON)
                    .content("{\"password\": \"" + password + "\"}")).hasStatus(404);
        }
    }

    /** 심사할 때 열어 둔 브라우저는 닫은 배포가 켜질 때 끊는다. */
    @Test
    void whoEnteredForTheReviewIsSignedOut() {
        UUID reviewer = UUID.fromString("5e71e700-0000-4000-8000-000000000001");
        open(sessions, reviewer);
        assertThat(sessions.findByPrincipalName(reviewer.toString())).isNotEmpty();
        context.publishEvent(new ApplicationReadyEvent(new SpringApplication(), new String[0], context, Duration.ZERO));
        assertThat(sessions.findByPrincipalName(reviewer.toString())).isEmpty();
    }

    private static <S extends Session> void open(FindByIndexNameSessionRepository<S> sessions, UUID account) {
        S session = sessions.createSession();
        session.setAttribute(FindByIndexNameSessionRepository.PRINCIPAL_NAME_INDEX_NAME, account.toString());
        sessions.save(session);
    }
}
