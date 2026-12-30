package tieout.connect;

import java.net.URI;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.core.endpoint.OAuth2AuthorizationRequest;
import org.springframework.security.oauth2.server.authorization.OAuth2Authorization;
import org.springframework.security.oauth2.server.authorization.OAuth2AuthorizationService;
import org.springframework.security.oauth2.server.authorization.OAuth2TokenType;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tieout.Problem;
import tieout.connect.Apps.App;
import tieout.connect.Connections.Connection;
import tieout.upload.Drafts;

@RestController
class ConnectController {

    private static final OAuth2TokenType STATE = new OAuth2TokenType("state");

    private final Connections connections;
    private final Apps apps;
    private final OAuth2AuthorizationService authorizations;
    private final ConnectSettings settings;
    private final Drafts drafts;

    ConnectController(Connections connections, Apps apps, OAuth2AuthorizationService authorizations,
            ConnectSettings settings, Drafts drafts) {
        this.connections = connections;
        this.apps = apps;
        this.authorizations = authorizations;
        this.settings = settings;
        this.drafts = drafts;
    }

    /**
     * 연결을 허락할지 묻는 화면에 보일 것.
     *
     * @param appHost 앱의 설명 문서가 있는 곳
     * @param redirectHost 허락하면 돌아갈 곳
     * @param local 이용자의 컴퓨터에서 도는 앱인지. 다른 프로그램이 그 앱인 척할 수 있다.
     * @param scopes 앱이 달라고 한 권한
     */
    record Asking(String clientId, String name, String appHost, String redirectHost, boolean local,
            List<String> scopes) {
    }

    /** state는 로그인한 이 사람에게 방금 준 값이어야 한다. */
    @GetMapping("/api/connect")
    Asking asking(@AuthenticationPrincipal UUID account, @RequestParam String state) {
        OAuth2Authorization found = authorizations.findByToken(state, STATE);
        if (found == null || !found.getPrincipalName().equals(account.toString())) {
            throw new Problem(HttpStatus.NOT_FOUND, "연결 요청이 끝났습니다. 외부 AI 서비스에서 다시 연결해 주세요.");
        }
        App app = apps.find(found.getRegisteredClientId()).orElseThrow();
        OAuth2AuthorizationRequest request =
                Objects.requireNonNull(found.getAttribute(OAuth2AuthorizationRequest.class.getName()));
        URI redirect = URI.create(request.getRedirectUri());
        return new Asking(app.id(), app.name(), app.host(), redirect.getHost(), Apps.isLoopback(redirect),
                ConnectConfig.SCOPES.stream().filter(request.getScopes()::contains).toList());
    }

    @GetMapping("/api/account/apps")
    List<Connection> list(@AuthenticationPrincipal UUID account) {
        return connections.of(account);
    }

    @DeleteMapping("/api/account/apps")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void remove(@AuthenticationPrincipal UUID account, @RequestParam String id) {
        connections.remove(account, id);
        drafts.remove(account, id);
    }

    /** 어디서 연결을 허락받는지 앱에 알린다(RFC 9728). */
    @GetMapping({"/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"})
    Map<String, Object> resource() {
        return Map.of(
                "resource", settings.resource(),
                "resource_name", "Tieout",
                "authorization_servers", List.of(settings.issuer()),
                "scopes_supported", ConnectConfig.SCOPES,
                "bearer_methods_supported", List.of("header"));
    }
}
