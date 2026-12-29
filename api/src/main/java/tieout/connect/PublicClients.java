package tieout.connect;

import jakarta.servlet.http.HttpServletRequest;
import java.util.HashMap;
import java.util.Map;
import org.springframework.security.authentication.AuthenticationProvider;
import org.springframework.security.core.Authentication;
import org.springframework.security.oauth2.core.AuthorizationGrantType;
import org.springframework.security.oauth2.core.ClientAuthenticationMethod;
import org.springframework.security.oauth2.core.OAuth2AuthenticationException;
import org.springframework.security.oauth2.core.OAuth2ErrorCodes;
import org.springframework.security.oauth2.core.endpoint.OAuth2ParameterNames;
import org.springframework.security.oauth2.server.authorization.authentication.OAuth2ClientAuthenticationToken;
import org.springframework.security.oauth2.server.authorization.client.RegisteredClient;
import org.springframework.security.oauth2.server.authorization.client.RegisteredClientRepository;
import org.springframework.security.web.authentication.AuthenticationConverter;

/**
 * 비밀 값이 없는 앱의 토큰 갱신과 해제를 받는다. Spring Authorization Server는 코드를 토큰으로 바꿀 때만
 * 이런 앱을 받는다. 갱신 토큰은 한 번 쓰면 바뀌고, 그 앱에 발급한 것인지는 뒤에서 확인한다.
 */
record PublicClients(RegisteredClientRepository apps) implements AuthenticationConverter, AuthenticationProvider {

    @Override
    public Authentication convert(HttpServletRequest request) {
        String client = request.getParameter(OAuth2ParameterNames.CLIENT_ID);
        boolean refreshing = AuthorizationGrantType.REFRESH_TOKEN.getValue()
                .equals(request.getParameter(OAuth2ParameterNames.GRANT_TYPE));
        if (client == null || !refreshing && !request.getRequestURI().endsWith(ConnectConfig.REVOKE)) {
            return null;
        }
        Map<String, Object> parameters = new HashMap<>();
        parameters.put(OAuth2ParameterNames.GRANT_TYPE, request.getParameter(OAuth2ParameterNames.GRANT_TYPE));
        return new OAuth2ClientAuthenticationToken(client, ClientAuthenticationMethod.NONE, null, parameters);
    }

    @Override
    public Authentication authenticate(Authentication authentication) {
        OAuth2ClientAuthenticationToken client = (OAuth2ClientAuthenticationToken) authentication;
        if (!ClientAuthenticationMethod.NONE.equals(client.getClientAuthenticationMethod())
                || AuthorizationGrantType.AUTHORIZATION_CODE.getValue()
                        .equals(client.getAdditionalParameters().get(OAuth2ParameterNames.GRANT_TYPE))) {
            // PKCE 확인은 원래 있는 것에 맡긴다.
            return null;
        }
        RegisteredClient app = apps.findByClientId(client.getName());
        if (app == null) {
            throw new OAuth2AuthenticationException(OAuth2ErrorCodes.INVALID_CLIENT);
        }
        return new OAuth2ClientAuthenticationToken(app, ClientAuthenticationMethod.NONE, null);
    }

    @Override
    public boolean supports(Class<?> authentication) {
        return OAuth2ClientAuthenticationToken.class.isAssignableFrom(authentication);
    }
}
