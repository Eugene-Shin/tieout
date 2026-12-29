package tieout.account;

import java.util.Locale;
import org.springframework.security.oauth2.client.registration.ClientRegistration;
import org.springframework.security.oauth2.core.AuthorizationGrantType;
import org.springframework.security.oauth2.core.ClientAuthenticationMethod;

/**
 * 로그인 서비스. 주소는 각 서비스의 공식 문서에 있는 OpenID Connect 주소다.
 * 네이버 developers.naver.com/docs/login/devguide 3.5, 카카오 developers.kakao.com/docs/latest/ko/kakaologin/rest-api,
 * Google accounts.google.com/.well-known/openid-configuration.
 */
public enum Provider {
    NAVER("https://nid.naver.com", "https://nid.naver.com/oauth2/authorize",
            "https://nid.naver.com/oauth2/token", "https://nid.naver.com/oauth2/jwks"),
    KAKAO("https://kauth.kakao.com", "https://kauth.kakao.com/oauth/authorize",
            "https://kauth.kakao.com/oauth/token", "https://kauth.kakao.com/.well-known/jwks.json"),
    GOOGLE("https://accounts.google.com", "https://accounts.google.com/o/oauth2/v2/auth",
            "https://oauth2.googleapis.com/token", "https://www.googleapis.com/oauth2/v3/certs");

    private final String issuer;
    private final String authorizationUri;
    private final String tokenUri;
    private final String keysUri;

    Provider(String issuer, String authorizationUri, String tokenUri, String keysUri) {
        this.issuer = issuer;
        this.authorizationUri = authorizationUri;
        this.tokenUri = tokenUri;
        this.keysUri = keysUri;
    }

    /** 이용자 식별자만 있으면 되므로 openid 말고는 아무것도 요청하지 않는다. */
    ClientRegistration registration(LoginSettings.Client client, String baseUrl) {
        return ClientRegistration.withRegistrationId(name().toLowerCase(Locale.ROOT))
                .clientId(client.clientId())
                .clientSecret(client.clientSecret())
                .clientAuthenticationMethod(ClientAuthenticationMethod.CLIENT_SECRET_POST)
                .authorizationGrantType(AuthorizationGrantType.AUTHORIZATION_CODE)
                .redirectUri(baseUrl + "/login/oauth2/code/{registrationId}")
                .scope("openid")
                .issuerUri(issuer)
                .authorizationUri(authorizationUri)
                .tokenUri(tokenUri)
                .jwkSetUri(keysUri)
                .userNameAttributeName("sub")
                .build();
    }

    static Provider of(ClientRegistration registration) {
        return valueOf(registration.getRegistrationId().toUpperCase(Locale.ROOT));
    }
}
