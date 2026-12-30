package tieout.account;

import jakarta.servlet.http.HttpServletRequest;
import java.util.HashMap;
import java.util.Map;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.security.oauth2.client.registration.ClientRegistration;
import org.springframework.security.oauth2.client.registration.ClientRegistrationRepository;
import org.springframework.security.oauth2.client.web.DefaultOAuth2AuthorizationRequestResolver;
import org.springframework.security.oauth2.client.web.OAuth2AuthorizationRequestCustomizers;
import org.springframework.security.oauth2.client.web.OAuth2AuthorizationRequestResolver;
import org.springframework.security.oauth2.core.endpoint.OAuth2AuthorizationRequest;

@Configuration
class LoginConfig {

    /** 키를 넣지 않은 로그인 서비스는 없는 것으로 본다. */
    @Bean
    ClientRegistrationRepository loginClients(LoginSettings settings) {
        Map<String, ClientRegistration> registrations = new HashMap<>();
        settings.clients().forEach((provider, client) -> {
            ClientRegistration registration = provider.registration(client, settings.baseUrl());
            registrations.put(registration.getRegistrationId(), registration);
        });
        return registrations::get;
    }

    /** /oauth2/authorization/{로그인 서비스}?next=돌아갈 화면&amp;connect */
    @Bean
    OAuth2AuthorizationRequestResolver loginStart(ClientRegistrationRepository clients) {
        DefaultOAuth2AuthorizationRequestResolver standard =
                new DefaultOAuth2AuthorizationRequestResolver(clients, "/oauth2/authorization");
        standard.setAuthorizationRequestCustomizer(OAuth2AuthorizationRequestCustomizers.withPkce()
                .andThen(LoginConfig::askGoogleForRefreshToken));
        return new OAuth2AuthorizationRequestResolver() {
            @Override
            public OAuth2AuthorizationRequest resolve(HttpServletRequest request) {
                try {
                    return started(request, standard.resolve(request));
                } catch (IllegalArgumentException e) {
                    // 없거나 키를 넣지 않은 로그인 서비스다. 그대로 두면 500으로 답한다.
                    return null;
                }
            }

            @Override
            public OAuth2AuthorizationRequest resolve(HttpServletRequest request, String registrationId) {
                return started(request, standard.resolve(request, registrationId));
            }
        };
    }

    private static OAuth2AuthorizationRequest started(HttpServletRequest http, OAuth2AuthorizationRequest request) {
        // 심사용 계정에 다른 로그인을 연결하면 심사가 끝난 뒤에도 들어올 수 있다. 시작하지 않는다.
        if (LoginAttempt.isReviewer()) {
            return null;
        }
        if (request != null) {
            LoginAttempt.start(http);
        }
        return request;
    }

    /** Google은 이 값이 있어야 연결을 해제할 때 쓸 토큰을 준다. */
    private static void askGoogleForRefreshToken(OAuth2AuthorizationRequest.Builder request) {
        request.attributes(attributes -> {
            if ("google".equals(attributes.get("registration_id"))) {
                request.additionalParameters(parameters -> parameters.put("access_type", "offline"));
            }
        });
    }
}
