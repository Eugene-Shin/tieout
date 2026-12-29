package tieout.connect;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;

import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import tieout.ApiTest;
import tieout.account.AccountAuthentication;

/** 앱 연결을 열지 않은 배포. */
@ApiTest
@TestPropertySource(properties = "tieout.apps=false")
class ClosedAppsTest {

    @Autowired
    private MockMvcTester mvc;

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
}
