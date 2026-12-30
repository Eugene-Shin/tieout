package tieout.connect;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;

import java.io.IOException;
import java.net.URI;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.Base64;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import org.springframework.test.web.servlet.assertj.MvcTestResult;
import org.springframework.web.util.UriComponentsBuilder;
import tieout.ApiTest;
import tieout.account.AccountAuthentication;
import tieout.connect.Connections.Access;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/** 앱이 이용자의 허락을 받아 토큰을 얻고, 갱신하고, 끊기는 과정. */
@ApiTest
class ConnectTest {

    private static final String APP = "https://app.example.com/oauth/client.json";
    private static final String HOSTED = "https://app.example.com/callback";
    private static final String LOCAL = "http://localhost:3118/callback";
    private static final String VERIFIER = "v".repeat(43);

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    @Autowired
    private Connections connections;

    @Autowired
    private JsonMapper json;

    @MockitoBean
    private AppDocuments documents;

    private UUID me;

    @BeforeEach
    void accountAndApp() throws IOException {
        me = account();
        describe(APP, "\"token_endpoint_auth_method\": \"none\"");
    }

    @Test
    void theServerDescribesItself() throws Exception {
        JsonNode server = json.readTree(mvc.get().uri("/.well-known/oauth-authorization-server").exchange()
                .getResponse().getContentAsString());
        assertThat(server.path("issuer").asString()).isEqualTo("http://localhost:3000");
        assertThat(server.path("client_id_metadata_document_supported").asBoolean()).isTrue();
        assertThat(server.path("authorization_response_iss_parameter_supported").asBoolean()).isTrue();
        assertThat(server.path("token_endpoint_auth_methods_supported").toString()).isEqualTo("[\"none\"]");
        assertThat(server.path("code_challenge_methods_supported").toString()).isEqualTo("[\"S256\"]");
        assertThat(server.path("grant_types_supported").toString())
                .isEqualTo("[\"authorization_code\",\"refresh_token\"]");
        assertThat(server.propertyNames())
                .noneMatch(name -> name.startsWith("introspection") || "jwks_uri".equals(name));
        assertThat(mvc.get().uri("/.well-known/oauth-protected-resource/mcp")).hasStatusOk().bodyJson()
                .extractingPath("$.resource").isEqualTo("http://localhost:3000/mcp");
    }

    @Test
    void anAppIsConnectedRefreshedAndRemoved() throws Exception {
        JsonNode first = tokens(code(allow(me, state(me, LOCAL)), LOCAL), LOCAL);
        String access = first.path("access_token").asString();
        assertThat(connections.access(access)).contains(new Access(me, APP, "예시 앱", Set.of("read", "verify")));
        assertThat(first.path("expires_in").asInt()).isLessThanOrEqualTo(900);
        assertThat(as(me, "/api/account/apps")).hasStatusOk().bodyText()
                .contains("\"name\":\"예시 앱\"", "\"host\":\"app.example.com\"").doesNotContain("token");

        JsonNode second = json.readTree(refresh(first).getResponse().getContentAsString());
        assertThat(account(access)).isEmpty();
        assertThat(account(second.path("access_token").asString())).contains(me);

        assertThat(mvc.delete().uri("/api/account/apps?id={id}", APP).with(csrf())
                .with(authentication(new AccountAuthentication(me)))).hasStatus(204);
        assertThat(account(second.path("access_token").asString())).isEmpty();
        assertThat(refresh(second)).hasStatus(400).bodyText().contains("invalid_grant");
        assertThat(connections.of(me)).isEmpty();
    }

    @Test
    void theOwnerCanAllowLessThanAsked() throws Exception {
        String state = state(me, HOSTED);
        assertThat(as(me, "/api/connect?state=" + state)).bodyText().contains("\"scopes\":[\"read\",\"verify\"]");
        JsonNode tokens = tokens(code(location(consent(me, state, "read")), HOSTED), HOSTED);
        assertThat(tokens.path("scope").asString()).isEqualTo("read");
        assertThat(connections.access(tokens.path("access_token").asString()))
                .contains(new Access(me, APP, "예시 앱", Set.of("read")));
        // 허락받지 않은 권한은 갱신할 때도 늘릴 수 없다.
        assertThat(post("grant_type", "refresh_token", "client_id", APP, "scope", "read verify",
                "refresh_token", tokens.path("refresh_token").asString())).hasStatus(400);
    }

    @Test
    void aRefreshTokenUsedTwiceEndsTheConnection() throws Exception {
        JsonNode first = tokens(code(allow(me, state(me, HOSTED)), HOSTED), HOSTED);
        JsonNode second = json.readTree(refresh(first).getResponse().getContentAsString());
        JsonNode third = json.readTree(refresh(second).getResponse().getContentAsString());
        assertThat(account(third.path("access_token").asString())).contains(me);
        assertThat(refresh(first)).hasStatus(400).bodyText().contains("invalid_grant");
        assertThat(account(third.path("access_token").asString())).isEmpty();
        assertThat(refresh(third)).hasStatus(400);
        assertThat(connections.of(me)).isEmpty();
    }

    @Test
    void aTokenOpensNothingButMcp() throws Exception {
        String access = tokens(code(allow(me, state(me, HOSTED)), HOSTED), HOSTED).path("access_token").asString();
        for (String uri : List.of("/api/account/apps", "/api/verifications", "/api/connect?state=x")) {
            assertThat(mvc.get().uri(uri).header("Authorization", "Bearer " + access)).hasStatus(401);
        }
        assertThat(mvc.delete().uri("/api/account").with(csrf()).header("Authorization", "Bearer " + access))
                .hasStatus(401);
    }

    @Test
    void oneAccountCannotMakeUsFetchEndlessly() throws Exception {
        for (int i = 0; i < 25; i++) {
            ask(me, request("https://app.example.com/" + i, HOSTED));
        }
        verify(documents, times(20)).fetch(any());
        assertThat(location(ask(account(), request(APP, HOSTED)))).contains("/connect?scope");
    }

    @Test
    void anAppCanEndItsOwnConnection() throws Exception {
        JsonNode tokens = tokens(code(allow(me, state(me, HOSTED)), HOSTED), HOSTED);
        assertThat(mvc.post().uri("/oauth2/revoke").param("client_id", APP)
                .param("token", tokens.path("refresh_token").asString())).hasStatusOk();
        assertThat(account(tokens.path("access_token").asString())).isEmpty();
        assertThat(connections.of(me)).isEmpty();
    }

    @Test
    void anAppNameCannotChangeTheScreenAroundIt() throws Exception {
        String id = "https://app.example.com/name";
        when(documents.fetch(any())).thenReturn("""
                {"client_id": "%s", "client_name": "\\u202eedualC\\u0000\\n\
                <b>'; DROP TABLE account; --</b>\\u200b\\u3164",
                 "redirect_uris": ["%s"]}
                """.formatted(id, HOSTED).getBytes(StandardCharsets.UTF_8));
        assertThat(location(ask(me, request(id, HOSTED)))).contains("/connect?scope");
        assertThat(jdbc.sql("SELECT name FROM connected_app WHERE id = :id").param("id", id).query(String.class)
                .single()).isEqualTo("edualC <b>'; DROP TABLE account; --</b>");
    }

    @Test
    void whatIsStoredCannotBeUsed() throws Exception {
        JsonNode tokens = tokens(code(allow(me, state(me, HOSTED)), HOSTED), HOSTED);
        String row = jdbc.sql("SELECT oauth2_authorization::text FROM oauth2_authorization")
                .query(String.class)
                .single();
        assertThat(row).doesNotContain(tokens.path("access_token").asString(), tokens.path("refresh_token").asString());
        String stored = jdbc.sql("SELECT refresh_token_value FROM oauth2_authorization").query(String.class).single();
        assertThat(post("grant_type", "refresh_token", "client_id", APP, "refresh_token", stored)).hasStatus(400);
    }

    @Test
    void theOwnerDecidesEveryTime() throws Exception {
        for (int i = 0; i < 2; i++) {
            String state = state(me, HOSTED);
            assertThat(as(me, "/api/connect?state=" + state)).hasStatusOk().bodyText()
                    .contains("\"appHost\":\"app.example.com\"", "\"redirectHost\":\"app.example.com\"",
                            "\"local\":false");
            allow(me, state);
        }
        MvcTestResult denied = consent(me, state(me, HOSTED));
        assertThat(location(denied)).startsWith(HOSTED).contains("error=access_denied", "state=s1", "iss=http");
    }

    @Test
    void anotherPersonCannotAnswer() throws Exception {
        String state = state(me, HOSTED);
        UUID other = account();
        assertThat(as(other, "/api/connect?state=" + state)).hasStatus(404);
        assertThat(location(consent(other, state, "verify"))).isEqualTo("/connect?error=request");
    }

    @Test
    void theOwnerSignsInFirstAndNothingIsFetchedBefore() throws Exception {
        MvcTestResult result = mvc.get().uri(request(APP, HOSTED).build().encode().toUri()).exchange();
        assertThat(location(result)).startsWith("/login?next=%2Foauth2%2Fauthorize%3F");
        post("grant_type", "refresh_token", "client_id", "https://other.example.com/a", "refresh_token", "x");
        verify(documents, never()).fetch(any());
    }

    @Test
    void theDescriptionIsKeptForAWhile() throws Exception {
        state(me, HOSTED);
        state(me, HOSTED);
        verify(documents, times(1)).fetch(any());
        jdbc.sql("UPDATE connected_app SET fetched_at = now() - interval '11 minutes'").update();
        state(me, HOSTED);
        verify(documents, times(2)).fetch(any());
    }

    @ParameterizedTest
    @ValueSource(strings = {
        "https://evil.example.com/callback", "http://app.example.com/callback", "https://app.example.com/callback/x",
        "http://localhost:3118/other", "http://localhost.evil.com:3118/callback",
        "http://localhost:3118@evil.com/callback", "https://app.example.com/callback#x"})
    void anUnknownWayBackIsNotUsed(String redirect) {
        assertThat(location(ask(me, request(APP, redirect)))).isEqualTo("/connect?error=request");
    }

    @ParameterizedTest
    @CsvSource({"scope,other,invalid_scope", "scope,read admin,invalid_scope", "resource,https://other.example.com/mcp,invalid_target",
        "code_challenge_method,plain,invalid_request", "code_challenge,,invalid_request"})
    void anAppIsToldWhatIsWrong(String name, String value, String error) {
        UriComponentsBuilder request = request(APP, HOSTED).replaceQueryParam(name);
        if (value != null) {
            request.queryParam(name, value);
        }
        // 허락을 묻기 전에는 앱의 사이트로 보내지 않는다.
        assertThat(location(ask(me, request))).isEqualTo("/connect?error=request");
        request.replaceQueryParam("redirect_uri", LOCAL);
        assertThat(location(ask(me, request))).startsWith(LOCAL).contains("error=" + error, "iss=http");
    }

    @Test
    void aStoredHashIsNotAToken() throws Exception {
        String token = tokens(code(allow(me, state(me, HOSTED)), HOSTED), HOSTED).path("access_token").asString();
        assertThat(account(token)).contains(me);
        String stored = jdbc.sql("SELECT access_token_value FROM oauth2_authorization").query(String.class).single();
        assertThat(stored).startsWith("sha256:");
        assertThat(account(stored)).isEmpty();
    }

    @Test
    void aCodeWorksOnceAndOnlyWithItsVerifier() throws Exception {
        String code = code(allow(me, state(me, HOSTED)), HOSTED);
        assertThat(exchange(code, HOSTED, "w".repeat(43))).hasStatus(400);
        JsonNode tokens = tokens(code, HOSTED);
        assertThat(exchange(code, HOSTED, VERIFIER)).hasStatus(400);
        // 코드를 두 번 쓰면 누군가 가로챈 것이라 준 토큰도 끊는다.
        assertThat(account(tokens.path("access_token").asString())).isEmpty();
    }

    /** ChatGPT는 서명을 더 원한다고 적고, 비밀 값 없이도 된다고 함께 적는다. */
    @Test
    void anAppThatPrefersSigningButAllowsNoneIsConnected() throws Exception {
        describe(APP, "\"token_endpoint_auth_method\": \"private_key_jwt\", "
                + "\"token_endpoint_auth_methods_supported\": [\"none\", \"private_key_jwt\"]");
        assertThat(account(tokens(code(allow(me, state(me, HOSTED)), HOSTED), HOSTED).path("access_token").asString()))
                .contains(me);
    }

    @ParameterizedTest
    @ValueSource(strings = {
        "\"client_id\": \"https://other.example.com/x\"", "\"client_name\": \"\"", "\"redirect_uris\": []",
        "\"redirect_uris\": [\"app://callback\"]", "\"token_endpoint_auth_method\": \"private_key_jwt\"",
        "\"token_endpoint_auth_methods_supported\": [\"private_key_jwt\"]", "\"client_secret\": \"x\""})
    void aWrongDescriptionIsRefused(String wrong) throws Exception {
        describe(APP, wrong);
        assertThat(location(ask(me, request(APP, HOSTED)))).isEqualTo("/connect?error=app");
    }

    @Test
    void deletingTheAccountEndsItsConnections() throws Exception {
        JsonNode tokens = tokens(code(allow(me, state(me, HOSTED)), HOSTED), HOSTED);
        assertThat(mvc.delete().uri("/api/account").with(csrf())
                .with(authentication(new AccountAuthentication(me)))).hasStatusOk();
        assertThat(account(tokens.path("access_token").asString())).isEmpty();
        assertThat(refresh(tokens)).hasStatus(400);
    }

    @Test
    void endedConnectionsAreForgotten() throws Exception {
        state(me, HOSTED);
        tokens(code(allow(me, state(me, HOSTED)), HOSTED), HOSTED);
        connections.forgetEnded();
        assertThat(count("oauth2_authorization")).isEqualTo(2);
        jdbc.sql("UPDATE oauth2_authorization SET created_at = now() - interval '2 hours'").update();
        connections.forgetEnded();
        assertThat(count("oauth2_authorization")).isEqualTo(1);
        jdbc.sql("UPDATE oauth2_authorization SET refresh_token_expires_at = now() - interval '1 hour'").update();
        jdbc.sql("UPDATE connected_app SET fetched_at = now() - interval '2 days'").update();
        connections.forgetEnded();
        assertThat(count("oauth2_authorization") + count("connected_app")).isZero();
    }

    // ── 앱과 이용자가 하는 일 ─────────────────────────────

    private static UriComponentsBuilder request(String client, String redirect) {
        return UriComponentsBuilder.fromPath("/oauth2/authorize")
                .queryParam("response_type", "code").queryParam("client_id", client)
                .queryParam("redirect_uri", redirect).queryParam("scope", "read verify").queryParam("state", "s1")
                .queryParam("resource", "http://localhost:3000/mcp")
                .queryParam("code_challenge", challenge()).queryParam("code_challenge_method", "S256");
    }

    private MvcTestResult ask(UUID account, UriComponentsBuilder request) {
        return mvc.get().uri(request.build().encode().toUri())
                .with(authentication(new AccountAuthentication(account))).exchange();
    }

    /** 연결을 시작해 묻는 화면까지 간다. */
    private String state(UUID account, String redirect) {
        String page = location(ask(account, request(APP, redirect)));
        assertThat(page).contains("/connect?");
        return UriComponentsBuilder.fromUriString(page).build().getQueryParams().getFirst("state");
    }

    private String allow(UUID account, String state) {
        return location(consent(account, state, "read", "verify"));
    }

    private MvcTestResult consent(UUID account, String state, String... scopes) {
        var form = mvc.post().uri("/oauth2/authorize").with(authentication(new AccountAuthentication(account)))
                .param("client_id", APP)
                .param("state", URLDecoder.decode(state, StandardCharsets.UTF_8));
        return (scopes.length == 0 ? form : form.param("scope", scopes)).exchange();
    }

    private static String code(String location, String redirect) {
        assertThat(location).startsWith(redirect).contains("state=s1", "iss=http%3A%2F%2Flocalhost%3A3000");
        return UriComponentsBuilder.fromUriString(location).build().getQueryParams().getFirst("code");
    }

    private JsonNode tokens(String code, String redirect) throws Exception {
        MvcTestResult result = exchange(code, redirect, VERIFIER);
        assertThat(result).hasStatusOk();
        return json.readTree(result.getResponse().getContentAsString());
    }

    private MvcTestResult exchange(String code, String redirect, String verifier) {
        return post("grant_type", "authorization_code", "client_id", APP, "code", code, "redirect_uri", redirect,
                "code_verifier", verifier, "resource", "http://localhost:3000/mcp");
    }

    private MvcTestResult refresh(JsonNode tokens) {
        return post("grant_type", "refresh_token", "client_id", APP, "refresh_token",
                tokens.path("refresh_token").asString());
    }

    private MvcTestResult post(String... form) {
        var request = mvc.post().uri("/oauth2/token");
        for (int i = 0; i < form.length; i += 2) {
            request = request.param(form[i], form[i + 1]);
        }
        return request.exchange();
    }

    private MvcTestResult as(UUID account, String uri) {
        return mvc.get().uri(URI.create(uri)).with(authentication(new AccountAuthentication(account)))
                .exchange();
    }

    private static String location(MvcTestResult result) {
        return result.getResponse().getHeader("Location");
    }

    /** last는 앞에 적은 같은 이름의 값을 덮는다. */
    private void describe(String client, String last) throws IOException {
        String document = """
                {"client_id": "%s", "client_name": "예시 앱",
                 "redirect_uris": ["%s", "http://localhost/callback", "app://callback"], %s}
                """.formatted(client, HOSTED, last);
        // 같은 이름을 두 번 적으면 뒤의 것이 남는다.
        JsonNode fields = json.readTree(document);
        when(documents.fetch(any())).thenReturn(json.writeValueAsBytes(fields));
    }

    private static String challenge() {
        try {
            return Base64.getUrlEncoder().withoutPadding().encodeToString(
                    MessageDigest.getInstance("SHA-256").digest(VERIFIER.getBytes(StandardCharsets.US_ASCII)));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    private Optional<UUID> account(String accessToken) {
        return connections.access(accessToken).map(Access::account);
    }

    private UUID account() {
        UUID id = UUID.randomUUID();
        jdbc.sql("INSERT INTO account VALUES (:id, current_date, 0, 0)").param("id", id).update();
        return id;
    }

    private int count(String table) {
        return jdbc.sql("SELECT count(*) FROM " + table).query(Integer.class).single();
    }
}
