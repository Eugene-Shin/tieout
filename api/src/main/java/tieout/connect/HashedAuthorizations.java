package tieout.connect;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.Principal;
import java.util.HexFormat;
import java.util.List;
import java.util.function.UnaryOperator;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.oauth2.core.OAuth2AccessToken;
import org.springframework.security.oauth2.core.OAuth2RefreshToken;
import org.springframework.security.oauth2.core.endpoint.OAuth2ParameterNames;
import org.springframework.security.oauth2.server.authorization.OAuth2Authorization;
import org.springframework.security.oauth2.server.authorization.OAuth2AuthorizationCode;
import org.springframework.security.oauth2.server.authorization.OAuth2AuthorizationService;
import org.springframework.security.oauth2.server.authorization.OAuth2TokenType;

/** 코드와 토큰을 해시만 저장한다. DB가 새어 나가도 그 값으로 계정을 쓸 수 없다. */
final class HashedAuthorizations implements OAuth2AuthorizationService {

    /** 발급하는 값에는 쌍점이 없어 이미 바꾼 것과 헷갈리지 않는다. */
    private static final String MARK = "sha256:";

    private static final Logger LOG = LoggerFactory.getLogger(HashedAuthorizations.class);

    private final OAuth2AuthorizationService stored;
    private final JdbcClient jdbc;

    HashedAuthorizations(OAuth2AuthorizationService stored, JdbcClient jdbc) {
        this.stored = stored;
        this.jdbc = jdbc;
    }

    @Override
    public void save(OAuth2Authorization authorization) {
        OAuth2Authorization hashed = replace(authorization, HashedAuthorizations::hash);
        OAuth2Authorization.Token<OAuth2RefreshToken> refresh = hashed.getRefreshToken();
        if (refresh != null) {
            jdbc.sql("""
                    INSERT INTO used_refresh_token (hash, authorization_id)
                    SELECT refresh_token_value, id FROM oauth2_authorization
                    WHERE id = :id AND refresh_token_value <> :now
                    """)
                    .param("id", hashed.getId())
                    .param("now", refresh.getToken().getTokenValue())
                    .update();
        }
        stored.save(hashed);
    }

    @Override
    public void remove(OAuth2Authorization authorization) {
        stored.remove(authorization);
    }

    @Override
    public OAuth2Authorization findById(String id) {
        return stored.findById(id);
    }

    @Override
    public OAuth2Authorization findByToken(String token, OAuth2TokenType type) {
        if (type != null && OAuth2ParameterNames.STATE.equals(type.getValue())) {
            return stored.findByToken(token, type);
        }
        if (token.startsWith(MARK)) {
            // 저장된 해시를 그대로 내밀어도 받지 않는다.
            return null;
        }
        String hashed = hash(token);
        // 같은 코드나 갱신 토큰을 동시에 내밀면 하나씩 본다. TokenTransaction이 끝날 때까지 잡고 있다.
        jdbc.sql("""
                SELECT id FROM oauth2_authorization
                WHERE authorization_code_value = :token OR refresh_token_value = :token FOR UPDATE
                """)
                .param("token", hashed)
                .query(String.class)
                .list();
        OAuth2Authorization found = stored.findByToken(hashed, type);
        if (found == null && OAuth2TokenType.REFRESH_TOKEN.equals(type)) {
            endIfUsed(hashed);
        }
        // 받은 토큰을 글자로 다시 찾는 곳이 있어 그것만 원래 값으로 돌려 둔다.
        return found == null ? null : replace(found, value -> value.equals(hashed) ? token : value);
    }

    /** 이미 바꿔 준 갱신 토큰이 다시 오면 앱과 훔친 쪽을 가릴 수 없으니 연결을 끊는다(OAuth 2.1 4.3.1). */
    private void endIfUsed(String hashed) {
        int ended = jdbc.sql("""
                DELETE FROM oauth2_authorization
                WHERE id = (SELECT authorization_id FROM used_refresh_token WHERE hash = :hash)
                """)
                .param("hash", hashed)
                .update();
        if (ended > 0) {
            LOG.warn("이미 쓴 갱신 토큰이 다시 와서 연결을 끊음");
        }
    }

    private static OAuth2Authorization replace(OAuth2Authorization from, UnaryOperator<String> change) {
        OAuth2Authorization.Builder to = OAuth2Authorization.from(from);
        // 세션의 인증 객체 대신 계정 번호만 둔다.
        to.attributes(attributes -> attributes.computeIfPresent(Principal.class.getName(), (key, value) ->
                UsernamePasswordAuthenticationToken.authenticated(from.getPrincipalName(), null, List.of())));
        OAuth2Authorization.Token<OAuth2AuthorizationCode> code = from.getToken(OAuth2AuthorizationCode.class);
        if (code != null) {
            OAuth2AuthorizationCode old = code.getToken();
            to.token(new OAuth2AuthorizationCode(change.apply(old.getTokenValue()), old.getIssuedAt(),
                    old.getExpiresAt()));
        }
        OAuth2Authorization.Token<OAuth2AccessToken> access = from.getAccessToken();
        if (access != null) {
            OAuth2AccessToken old = access.getToken();
            to.token(new OAuth2AccessToken(old.getTokenType(), change.apply(old.getTokenValue()), old.getIssuedAt(),
                    old.getExpiresAt(), old.getScopes()));
        }
        OAuth2Authorization.Token<OAuth2RefreshToken> refresh = from.getRefreshToken();
        if (refresh != null) {
            OAuth2RefreshToken old = refresh.getToken();
            to.token(new OAuth2RefreshToken(change.apply(old.getTokenValue()), old.getIssuedAt(),
                    old.getExpiresAt()));
        }
        return to.build();
    }

    static String hash(String value) {
        if (value.startsWith(MARK)) {
            return value;
        }
        try {
            // 발급하는 값이 768비트의 난수라 소금이나 느린 해시가 필요 없다.
            return MARK + HexFormat.of().formatHex(
                    MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}
