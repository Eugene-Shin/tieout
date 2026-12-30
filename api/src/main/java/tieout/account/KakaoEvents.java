package tieout.account;

import com.nimbusds.jose.JOSEException;
import com.nimbusds.jose.JOSEObjectType;
import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.jwk.source.JWKSource;
import com.nimbusds.jose.jwk.source.JWKSourceBuilder;
import com.nimbusds.jose.proc.BadJOSEException;
import com.nimbusds.jose.proc.DefaultJOSEObjectTypeVerifier;
import com.nimbusds.jose.proc.JWSVerificationKeySelector;
import com.nimbusds.jose.proc.SecurityContext;
import com.nimbusds.jose.util.DefaultResourceRetriever;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import com.nimbusds.jwt.proc.DefaultJWTProcessor;
import java.net.MalformedURLException;
import java.net.URI;
import java.text.ParseException;
import java.time.Duration;
import java.time.Instant;
import java.util.Map;
import java.util.Optional;
import org.springframework.http.HttpStatus;
import org.springframework.security.oauth2.client.registration.ClientRegistration;
import org.springframework.security.oauth2.client.registration.ClientRegistrationRepository;
import org.springframework.stereotype.Component;
import tieout.Problem;
import tieout.account.Accounts.Unlink;

/**
 * 카카오의 계정 상태 변경 웹훅이 보낸 토큰을 확인한다.
 * developers.kakao.com/docs/latest/ko/kakaologin/callback의 "SET 검증".
 */
@Component
final class KakaoEvents {

    private static final String ISSUER = "https://kauth.kakao.com";
    private static final String UNLINKED = "https://schemas.openid.net/secevent/oauth/event-type/user-unlinked";
    private static final int LONGEST = 16_384;
    /** 카카오는 3초 안에 답을 받아야 한다. */
    private static final int KEYS_TIMEOUT = 1_000;
    private static final int KEYS_BYTES = 51_200;

    private final ClientRegistration client;
    private final DefaultJWTProcessor<SecurityContext> processor;

    KakaoEvents(ClientRegistrationRepository clients) {
        client = clients.findByRegistrationId("kakao");
        processor = client == null ? null : processor(client.getProviderDetails().getJwkSetUri());
    }

    /** 카카오가 정한 거절 이유. 글에는 받은 내용을 넣지 않는다. */
    static final class Refused extends Exception {

        private static final long serialVersionUID = 1L;

        Refused(String code) {
            super(code);
        }
    }

    /** 연결을 끊은 이용자. 연결을 끊은 알림이 아니면 비어 있다. */
    Optional<Unlink> read(String token) throws Refused {
        if (client == null) {
            throw new Problem(HttpStatus.NOT_FOUND, "카카오 로그인을 쓰지 않습니다.");
        }
        SignedJWT signed = parse(token);
        try {
            // 누구나 부를 수 있는 주소다. 우리 앱에 온 것이 아니면 공개키를 찾으러 가지 않는다.
            JWTClaimsSet said = signed.getJWTClaimsSet();
            if (said == null) {
                throw new Refused("invalid_request");
            }
            if (!ISSUER.equals(said.getIssuer())) {
                throw new Refused("invalid_issuer");
            }
            if (!said.getAudience().contains(client.getClientId())) {
                throw new Refused("invalid_audience");
            }
            JWTClaimsSet claims = processor.process(signed, null);
            Map<String, Object> events = claims.getJSONObjectClaim("events");
            if (events == null || !events.containsKey(UNLINKED)) {
                return Optional.empty();
            }
            Long happened = claims.getLongClaim("toe");
            if (claims.getSubject() == null || happened == null && claims.getIssueTime() == null) {
                throw new Refused("invalid_request");
            }
            return Optional.of(new Unlink(Provider.KAKAO, claims.getSubject(),
                    happened == null ? claims.getIssueTime().toInstant() : Instant.ofEpochSecond(happened)));
        } catch (ParseException e) {
            throw new Refused("invalid_request");
        } catch (BadJOSEException e) {
            throw new Refused("invalid_key");
        } catch (JOSEException e) {
            // 공개키를 받지 못했다. 거절이 아니므로 카카오가 다시 보내게 한다.
            throw new Problem(HttpStatus.SERVICE_UNAVAILABLE, "잠시 뒤 다시 보내 주세요.");
        }
    }

    private static SignedJWT parse(String token) throws Refused {
        if (token == null || token.length() > LONGEST) {
            throw new Refused("invalid_request");
        }
        try {
            return SignedJWT.parse(token.strip());
        } catch (ParseException e) {
            throw new Refused("invalid_request");
        }
    }

    private static DefaultJWTProcessor<SecurityContext> processor(String keysUri) {
        DefaultJWTProcessor<SecurityContext> processor = new DefaultJWTProcessor<>();
        // 같은 키로 서명한 로그인 토큰을 알림으로 받지 않는다.
        processor.setJWSTypeVerifier(new DefaultJOSEObjectTypeVerifier<>(new JOSEObjectType("secevent+jwt")));
        processor.setJWSKeySelector(new JWSVerificationKeySelector<>(JWSAlgorithm.RS256, keys(keysUri)));
        return processor;
    }

    /** 모르는 키가 적힌 토큰이 몰려와도 카카오에는 30초에 두 번까지만 묻는다. */
    private static JWKSource<SecurityContext> keys(String uri) {
        try {
            return JWKSourceBuilder.<SecurityContext>create(URI.create(uri).toURL(),
                            new DefaultResourceRetriever(KEYS_TIMEOUT, KEYS_TIMEOUT, KEYS_BYTES))
                    .cache(Duration.ofHours(1).toMillis(), Duration.ofSeconds(2).toMillis())
                    .rateLimited(Duration.ofSeconds(30).toMillis())
                    .build();
        } catch (MalformedURLException e) {
            throw new IllegalStateException(e);
        }
    }
}
