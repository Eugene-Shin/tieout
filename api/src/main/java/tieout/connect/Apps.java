package tieout.connect;

import java.io.IOException;
import java.net.URI;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;
import java.util.regex.Pattern;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.security.oauth2.core.AuthorizationGrantType;
import org.springframework.security.oauth2.core.ClientAuthenticationMethod;
import org.springframework.security.oauth2.server.authorization.client.RegisteredClient;
import org.springframework.security.oauth2.server.authorization.client.RegisteredClientRepository;
import org.springframework.security.oauth2.server.authorization.settings.ClientSettings;
import org.springframework.security.oauth2.server.authorization.settings.OAuth2TokenFormat;
import org.springframework.security.oauth2.server.authorization.settings.TokenSettings;
import org.springframework.stereotype.Repository;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/**
 * 연결할 수 있는 앱. 미리 등록받지 않고, client_id로 온 https 주소의 설명 문서를 읽는다.
 *
 * @see <a href="https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/client-registration">
 *     MCP Client Registration</a>
 */
@Repository
class Apps implements RegisteredClientRepository {

    /** 다시 읽지 않고 쓰는 기간. */
    private static final Duration KEPT = Duration.ofMinutes(10);

    /** [::1]은 뺀다. 연결 화면의 CSP(web/src/proxy.ts)에 적을 수 없어 허용해도 돌아가지 못한다. */
    private static final Set<String> LOOPBACK = Set.of("localhost", "127.0.0.1");

    /** 호스트에 포트와 이용자 정보가 없고, 경로가 있고, 물음표와 #이 없다. */
    private static final Pattern DOCUMENT = Pattern.compile("https://[a-z0-9.-]+\\.[a-z]{2,}/[\\w.~%/-]+");
    private static final Pattern DOTS = Pattern.compile("(?i)/(\\.|%2e){1,2}(/|$)");

    /** 제어 문자, 방향을 바꾸는 문자, 빈칸, 빈칸처럼 보이는 한글 채움 문자와 점자. */
    private static final String UNSEEN = "[\\p{C}\\p{Z}\\u115F\\u1160\\u2800\\u3164\\uFFA0]+";

    private static final int MAX_ADDRESS = 500;
    private static final int MAX_NAME = 80;
    private static final int MAX_REDIRECTS = 20;

    /** 한 계정이 한 시간에 읽게 할 수 있는 문서 수. 우리 서버로 남의 서버를 두드리지 못하게 한다. */
    private static final int MAX_FETCHES = 20;

    private final Map<UUID, Integer> fetches = new ConcurrentHashMap<>();
    private final JdbcClient jdbc;
    private final AppDocuments documents;
    private final JsonMapper json;

    Apps(JdbcClient jdbc, AppDocuments documents, JsonMapper json) {
        this.jdbc = jdbc;
        this.documents = documents;
        this.json = json;
    }

    record App(String id, String name, String[] redirectUris, Instant fetchedAt) {

        String host() {
            return URI.create(id).getHost();
        }
    }

    /** 문서를 읽을 수 없거나 내용이 맞지 않는 앱. */
    static final class UnknownApp extends Exception {

        private static final long serialVersionUID = 1L;

        UnknownApp(String message, Throwable cause) {
            super(message, cause);
        }
    }

    /** 연결을 시작할 때 부른다. 로그인한 사람만 부를 수 있어야 한다. 서버가 바깥 주소를 대신 열기 때문이다. */
    void load(UUID account, String id) throws UnknownApp {
        if (id == null || !isDocumentAddress(id)) {
            throw new UnknownApp("client_id가 설명 문서의 주소가 아님", null);
        }
        Optional<App> known = find(id);
        if (known.isPresent() && known.get().fetchedAt().isAfter(Instant.now().minus(KEPT))) {
            return;
        }
        if (fetches.merge(account, 1, Integer::sum) > MAX_FETCHES) {
            throw new UnknownApp("한 계정이 설명 문서를 너무 많이 읽음", null);
        }
        App app;
        try {
            app = read(id, documents.fetch(URI.create(id)));
        } catch (IOException | JacksonException e) {
            throw new UnknownApp("설명 문서를 읽지 못함", e);
        }
        jdbc.sql("""
                INSERT INTO connected_app (id, name, redirect_uris) VALUES (:id, :name, :redirects)
                ON CONFLICT (id) DO UPDATE
                    SET name = excluded.name, redirect_uris = excluded.redirect_uris, fetched_at = now()
                """)
                .param("id", id)
                .param("name", app.name())
                .param("redirects", app.redirectUris())
                .update();
    }

    @Scheduled(fixedRate = 1, timeUnit = TimeUnit.HOURS)
    void forgetFetches() {
        fetches.clear();
    }

    static boolean isDocumentAddress(String id) {
        return id.length() <= MAX_ADDRESS && DOCUMENT.matcher(id).matches() && !DOTS.matcher(id).find();
    }

    private App read(String id, byte[] content) throws UnknownApp {
        JsonNode document = json.readTree(content);
        // 글의 방향을 바꾸거나 보이지 않는 글자로 연결 화면의 다른 글처럼 보이게 하지 못한다.
        String name = document.path("client_name").asString("").replaceAll(UNSEEN, " ").strip();
        List<String> redirects = new ArrayList<>();
        document.path("redirect_uris").forEach(uri -> redirects.add(uri.asString("")));
        if (!id.equals(document.path("client_id").asString("")) || name.isEmpty() || redirects.isEmpty()
                || redirects.size() > MAX_REDIRECTS || document.has("client_secret")) {
            throw new UnknownApp("설명 문서의 내용이 맞지 않음", null);
        }
        if (!allowsNone(document)) {
            // 비밀 값이나 서명으로 확인하는 앱은 아직 받지 않는다. PKCE만 쓴다.
            throw new UnknownApp("지원하지 않는 클라이언트 인증", null);
        }
        // 쓸 수 있는 주소만 남긴다. 앱이 자기 스킴(app://)도 함께 적어 둘 수 있다.
        String[] usable = redirects.stream().filter(Apps::isRedirectAddress).toArray(String[]::new);
        if (usable.length == 0) {
            throw new UnknownApp("돌아갈 주소가 없음", null);
        }
        return new App(id, name.substring(0, Math.min(name.length(), MAX_NAME)), usable, Instant.now());
    }

    /** 여러 방법을 적은 앱(ChatGPT)은 그 목록에서, 아니면 하나만 적는 곳에서 본다. */
    private static boolean allowsNone(JsonNode document) {
        JsonNode methods = document.path("token_endpoint_auth_methods_supported");
        return methods.isArray()
                ? methods.valueStream().anyMatch(method -> "none".equals(method.asString("")))
                : "none".equals(document.path("token_endpoint_auth_method").asString("none"));
    }

    private static boolean isRedirectAddress(String text) {
        try {
            URI uri = URI.create(text);
            return uri.getHost() != null && uri.getFragment() == null && uri.getUserInfo() == null
                    && ("https".equals(uri.getScheme()) || "http".equals(uri.getScheme()) && isLoopback(uri));
        } catch (IllegalArgumentException e) {
            return false;
        }
    }

    /** 이용자의 컴퓨터에서 도는 앱이 돌아갈 주소. */
    static boolean isLoopback(URI uri) {
        return LOOPBACK.contains(uri.getHost());
    }

    /** 이용자의 컴퓨터에서 도는 앱은 그때그때 빈 포트를 쓰므로 포트는 견주지 않는다(RFC 8252 7.3). */
    static boolean allows(Set<String> registered, String requested) {
        if (registered.contains(requested)) {
            return true;
        }
        if (!isRedirectAddress(requested) || !isLoopback(URI.create(requested))) {
            return false;
        }
        String wanted = withoutPort(requested);
        return registered.stream()
                .filter(uri -> isLoopback(URI.create(uri)))
                .anyMatch(uri -> withoutPort(uri).equals(wanted));
    }

    private static String withoutPort(String text) {
        URI uri = URI.create(text);
        return uri.getScheme() + "://" + uri.getHost() + uri.getRawPath() + "?" + uri.getRawQuery();
    }

    Optional<App> find(String id) {
        return jdbc.sql("SELECT id, name, redirect_uris, fetched_at FROM connected_app WHERE id = :id")
                .param("id", id)
                .query((row, number) -> new App(row.getString("id"), row.getString("name"),
                        (String[]) row.getArray("redirect_uris").getArray(),
                        row.getTimestamp("fetched_at").toInstant()))
                .optional();
    }

    // ── Spring Authorization Server가 부르는 것 ─────────────────────────────

    @Override
    public RegisteredClient findByClientId(String clientId) {
        return find(clientId).map(Apps::registered).orElse(null);
    }

    @Override
    public RegisteredClient findById(String id) {
        return findByClientId(id);
    }

    @Override
    public void save(RegisteredClient registeredClient) {
        throw new UnsupportedOperationException();
    }

    private static RegisteredClient registered(App app) {
        return RegisteredClient.withId(app.id())
                .clientId(app.id())
                .clientName(app.name())
                .clientAuthenticationMethod(ClientAuthenticationMethod.NONE)
                .authorizationGrantType(AuthorizationGrantType.AUTHORIZATION_CODE)
                .authorizationGrantType(AuthorizationGrantType.REFRESH_TOKEN)
                .redirectUris(uris -> uris.addAll(List.of(app.redirectUris())))
                .scopes(scopes -> scopes.addAll(ConnectConfig.SCOPES))
                .clientSettings(ClientSettings.builder().requireProofKey(true).build())
                .tokenSettings(TokenSettings.builder()
                        // 우리만 확인하는 토큰이라 뜻 없는 값으로 충분하고, 해제하면 바로 끊긴다.
                        .accessTokenFormat(OAuth2TokenFormat.REFERENCE)
                        .accessTokenTimeToLive(Duration.ofMinutes(15))
                        .refreshTokenTimeToLive(Duration.ofDays(30))
                        .reuseRefreshTokens(false)
                        .authorizationCodeTimeToLive(Duration.ofMinutes(1))
                        .build())
                .build();
    }
}
