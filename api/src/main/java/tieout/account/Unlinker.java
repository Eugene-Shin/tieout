package tieout.account;

import java.util.List;
import java.util.Map;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.util.LinkedMultiValueMap;
import org.springframework.util.MultiValueMap;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import tieout.account.Accounts.Removed;
import tieout.account.LoginSettings.Client;

/** 해제한 로그인을 로그인 서비스에도 알려, 그쪽에 남은 동의를 거둔다. */
@Component
class Unlinker {

    private static final Logger LOG = LoggerFactory.getLogger(Unlinker.class);

    private final LoginSettings settings;
    private final Secrets secrets;
    private final RestClient http;

    Unlinker(LoginSettings settings, Secrets secrets, RestClient.Builder http) {
        this.settings = settings;
        this.secrets = secrets;
        this.http = http.build();
    }

    /** 알리지 못한 서비스를 돌려준다. 그 서비스에서는 이용자가 직접 연결을 끊어야 한다. */
    List<Provider> unlink(List<Removed> logins) {
        return logins.stream().filter(login -> !unlink(login)).map(Removed::provider).toList();
    }

    private boolean unlink(Removed login) {
        Client client = settings.clients().get(login.provider());
        if (client == null || login.refreshToken() == null) {
            return false;
        }
        try {
            String token = secrets.decrypt(login.refreshToken());
            switch (login.provider()) {
                case NAVER -> post("https://nid.naver.com/oauth2/revoke", Map.of(
                        "client_id", client.clientId(), "client_secret", client.clientSecret(),
                        "token", token, "token_type_hint", "refresh_token"));
                case GOOGLE -> post("https://oauth2.googleapis.com/revoke", Map.of("token", token));
                case KAKAO -> unlinkKakao(client, token);
                default -> throw new IllegalStateException();
            }
            return true;
        } catch (RestClientException | IllegalStateException | IllegalArgumentException e) {
            // 예외의 글에는 요청이나 응답의 내용이 섞일 수 있어 종류만 남긴다.
            LOG.warn("{} 연결 해제를 알리지 못함: {}", login.provider(), e.getClass().getSimpleName());
            return false;
        }
    }

    /** 카카오는 접근 토큰으로만 연결을 끊는다. */
    private void unlinkKakao(Client client, String refreshToken) {
        Map<?, ?> tokens = post("https://kauth.kakao.com/oauth/token", Map.of(
                "grant_type", "refresh_token", "refresh_token", refreshToken,
                "client_id", client.clientId(), "client_secret", client.clientSecret()));
        if (tokens == null || !(tokens.get("access_token") instanceof String accessToken)) {
            throw new IllegalStateException();
        }
        http.post().uri("https://kapi.kakao.com/v1/user/unlink")
                .headers(headers -> headers.setBearerAuth(accessToken))
                .retrieve()
                .toBodilessEntity();
    }

    private Map<?, ?> post(String uri, Map<String, String> form) {
        MultiValueMap<String, String> body = new LinkedMultiValueMap<>();
        form.forEach(body::add);
        return http.post().uri(uri)
                .contentType(MediaType.APPLICATION_FORM_URLENCODED)
                .body(body)
                .retrieve()
                .body(Map.class);
    }
}
