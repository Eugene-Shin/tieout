package tieout.connect;

import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.List;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.annotation.Order;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.oauth2.server.authorization.OAuth2AuthorizationServerConfigurer;
import org.springframework.security.crypto.keygen.Base64StringKeyGenerator;
import org.springframework.security.oauth2.core.OAuth2Error;
import org.springframework.security.oauth2.core.OAuth2ErrorCodes;
import org.springframework.security.oauth2.core.OAuth2RefreshToken;
import org.springframework.security.oauth2.server.authorization.JdbcOAuth2AuthorizationService;
import org.springframework.security.oauth2.server.authorization.OAuth2AuthorizationConsent;
import org.springframework.security.oauth2.server.authorization.OAuth2AuthorizationConsentService;
import org.springframework.security.oauth2.server.authorization.OAuth2AuthorizationServerMetadata;
import org.springframework.security.oauth2.server.authorization.OAuth2AuthorizationService;
import org.springframework.security.oauth2.server.authorization.OAuth2TokenType;
import org.springframework.security.oauth2.server.authorization.authentication.OAuth2AuthorizationCodeRequestAuthenticationContext;
import org.springframework.security.oauth2.server.authorization.authentication.OAuth2AuthorizationCodeRequestAuthenticationException;
import org.springframework.security.oauth2.server.authorization.authentication.OAuth2AuthorizationCodeRequestAuthenticationProvider;
import org.springframework.security.oauth2.server.authorization.authentication.OAuth2AuthorizationCodeRequestAuthenticationToken;
import org.springframework.security.oauth2.server.authorization.settings.AuthorizationServerSettings;
import org.springframework.security.oauth2.server.authorization.token.DelegatingOAuth2TokenGenerator;
import org.springframework.security.oauth2.server.authorization.token.OAuth2AccessTokenGenerator;
import org.springframework.security.oauth2.server.authorization.token.OAuth2TokenContext;
import org.springframework.security.oauth2.server.authorization.token.OAuth2TokenGenerator;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.csrf.CsrfFilter;
import org.springframework.transaction.PlatformTransactionManager;

/**
 * 다른 앱이 이용자의 허락을 받아 검증을 요청하게 하는 OAuth 2.1 인가 서버. 로그인은 웹과 같은 로그인을 쓰고,
 * 네이버·카카오·Google이 준 토큰은 앱에 넘기지 않는다.
 */
@Configuration
class ConnectConfig {

    /** 내 검증 목록과 결과를 볼 권한. */
    static final String READ = "read";
    /** 내 이용량으로 검증과 AI 분석을 요청할 권한. 계정을 바꾸거나 지우는 권한은 만들지 않는다. */
    static final String VERIFY = "verify";
    /** 공시 전 파일을 올릴 링크를 만들고 그 결과를 볼 권한. 미공개 정보라 따로 둔다. */
    static final String DRAFT = "draft";
    static final List<String> SCOPES = List.of(READ, VERIFY, DRAFT);

    static final String AUTHORIZE = "/oauth2/authorize";
    static final String TOKEN = "/oauth2/token";
    static final String REVOKE = "/oauth2/revoke";

    private static final Base64StringKeyGenerator REFRESH_TOKENS =
            new Base64StringKeyGenerator(Base64.getUrlEncoder().withoutPadding(), 96);

    @Bean
    @Order(1)
    SecurityFilterChain connect(HttpSecurity http, Apps apps, OAuth2AuthorizationService authorizations,
            ConnectSettings settings, PlatformTransactionManager transactions) throws Exception {
        PublicClients clients = new PublicClients(apps);
        ConnectReplies replies = new ConnectReplies(settings.issuer());
        OAuth2AuthorizationServerConfigurer server = new OAuth2AuthorizationServerConfigurer();
        return http
                .securityMatcher(AUTHORIZE, TOKEN, REVOKE, "/.well-known/oauth-authorization-server")
                .with(server, configurer -> configurer
                        .registeredClientRepository(apps)
                        .authorizationService(authorizations)
                        .authorizationConsentService(new AlwaysAsk())
                        .authorizationServerSettings(AuthorizationServerSettings.builder()
                                .issuer(settings.issuer()).build())
                        .tokenGenerator(tokens())
                        .clientAuthentication(client -> client
                                .authenticationConverter(clients)
                                .authenticationProvider(clients))
                        .authorizationEndpoint(endpoint -> endpoint
                                .consentPage(settings.issuer() + "/connect")
                                .authorizationResponseHandler(replies)
                                .errorResponseHandler(replies)
                                .authorizationCodeRequestAuthenticationValidator(context -> check(context, settings))
                                .authenticationProviders(providers -> providers.forEach(provider -> {
                                    if (provider instanceof OAuth2AuthorizationCodeRequestAuthenticationProvider ask) {
                                        ask.setAuthorizationConsentRequired(context -> true);
                                    }
                                })))
                        .authorizationServerMetadataEndpoint(endpoint -> endpoint
                                .authorizationServerMetadataCustomizer(ConnectConfig::describe)))
                .addFilterAfter(new ConnectEntry(apps), CsrfFilter.class)
                .addFilterAfter(new TokenTransaction(transactions), CsrfFilter.class)
                .authorizeHttpRequests(requests -> requests.anyRequest().permitAll())
                .build();
    }

    @Bean
    OAuth2AuthorizationService authorizations(JdbcTemplate jdbc, JdbcClient client, Apps apps) {
        return new HashedAuthorizations(new JdbcOAuth2AuthorizationService(jdbc, apps), client);
    }

    /** 비밀 값이 없는 앱에도 갱신 토큰을 준다. 원래 있는 것은 주지 않는다. */
    private static OAuth2TokenGenerator<?> tokens() {
        OAuth2TokenGenerator<OAuth2RefreshToken> refresh = context -> {
            if (!OAuth2TokenType.REFRESH_TOKEN.equals(context.getTokenType())) {
                return null;
            }
            Instant now = Instant.now();
            return new OAuth2RefreshToken(REFRESH_TOKENS.generateKey(), now, now.plus(lifetime(context)));
        };
        return new DelegatingOAuth2TokenGenerator(new OAuth2AccessTokenGenerator(), refresh);
    }

    private static Duration lifetime(OAuth2TokenContext context) {
        return context.getRegisteredClient().getTokenSettings().getRefreshTokenTimeToLive();
    }

    private static void check(OAuth2AuthorizationCodeRequestAuthenticationContext context, ConnectSettings settings) {
        OAuth2AuthorizationCodeRequestAuthenticationToken request = context.getAuthentication();
        if (request.getRedirectUri() == null
                || !Apps.allows(context.getRegisteredClient().getRedirectUris(), request.getRedirectUri())) {
            // 돌려보낼 주소를 믿을 수 없으니 앱으로 보내지 않는다.
            throw new OAuth2AuthorizationCodeRequestAuthenticationException(
                    new OAuth2Error(OAuth2ErrorCodes.INVALID_REQUEST), null);
        }
        if (request.getScopes().isEmpty() || !SCOPES.containsAll(request.getScopes())) {
            throw refuse(OAuth2ErrorCodes.INVALID_SCOPE, request);
        }
        Object resource = request.getAdditionalParameters().get("resource");
        if (resource != null && !settings.resource().equals(resource)) {
            throw refuse("invalid_target", request);
        }
    }

    private static OAuth2AuthorizationCodeRequestAuthenticationException refuse(String code,
            OAuth2AuthorizationCodeRequestAuthenticationToken request) {
        return new OAuth2AuthorizationCodeRequestAuthenticationException(new OAuth2Error(code), request);
    }

    private static void describe(OAuth2AuthorizationServerMetadata.Builder metadata) {
        metadata.scopes(scopes -> scopes.addAll(SCOPES))
                .tokenEndpointAuthenticationMethods(methods -> {
                    methods.clear();
                    methods.add("none");
                })
                .tokenRevocationEndpointAuthenticationMethods(methods -> {
                    methods.clear();
                    methods.add("none");
                })
                .grantTypes(types -> {
                    types.clear();
                    types.add("authorization_code");
                    types.add("refresh_token");
                })
                .claims(claims -> {
                    claims.keySet().removeIf(name -> name.startsWith("introspection_") || name.startsWith("tls_")
                            || name.startsWith("dpop_") || "jwks_uri".equals(name));
                    claims.put("client_id_metadata_document_supported", true);
                    claims.put("authorization_response_iss_parameter_supported", true);
                });
    }

    /** 허락한 것을 기억하지 않고 연결할 때마다 묻는다. 이용자의 컴퓨터에서 도는 앱은 다른 프로그램이 흉내 낼 수 있다. */
    private static final class AlwaysAsk implements OAuth2AuthorizationConsentService {

        @Override
        public void save(OAuth2AuthorizationConsent consent) {
            // 기억하지 않는다.
        }

        @Override
        public void remove(OAuth2AuthorizationConsent consent) {
            // 기억한 것이 없다.
        }

        @Override
        public OAuth2AuthorizationConsent findById(String client, String account) {
            return null;
        }
    }
}
