package tieout.account;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.content;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withServerError;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;

import java.util.Base64;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestClient;
import tieout.account.Accounts.Removed;
import tieout.account.LoginSettings.Client;

class UnlinkerTest {

    private final LoginSettings settings = new LoginSettings("http://localhost", key(), Map.of(
            Provider.NAVER, new Client("n", "ns"), Provider.KAKAO, new Client("k", "ks"),
            Provider.GOOGLE, new Client("g", "gs")));
    private final Secrets secrets = new Secrets(settings);
    private final RestClient.Builder http = RestClient.builder();
    private final MockRestServiceServer server = MockRestServiceServer.bindTo(http).build();
    private final Unlinker unlinker = new Unlinker(settings, secrets, http);

    @Test
    void eachProviderIsToldInItsOwnWay() {
        server.expect(requestTo("https://nid.naver.com/oauth2/revoke"))
                .andExpect(content().formDataContains(Map.of("client_id", "n", "token", "t")))
                .andRespond(withSuccess());
        server.expect(requestTo("https://kauth.kakao.com/oauth/token"))
                .andExpect(content().formDataContains(Map.of("grant_type", "refresh_token", "refresh_token", "t")))
                .andRespond(withSuccess("{\"access_token\":\"a\"}", MediaType.APPLICATION_JSON));
        server.expect(requestTo("https://kapi.kakao.com/v1/user/unlink"))
                .andExpect(header("Authorization", "Bearer a"))
                .andRespond(withSuccess("{\"id\":1}", MediaType.APPLICATION_JSON));
        server.expect(requestTo("https://oauth2.googleapis.com/revoke"))
                .andExpect(content().formDataContains(Map.of("token", "t")))
                .andRespond(withSuccess("{}", MediaType.APPLICATION_JSON));
        assertThat(unlinker.unlink(List.of(removed(Provider.NAVER), removed(Provider.KAKAO),
                removed(Provider.GOOGLE)))).isEmpty();
        server.verify();
    }

    @Test
    void whatCouldNotBeToldIsReturned() {
        server.expect(requestTo("https://nid.naver.com/oauth2/revoke")).andRespond(withServerError());
        assertThat(unlinker.unlink(List.of(removed(Provider.NAVER), new Removed(Provider.GOOGLE, null))))
                .containsExactly(Provider.NAVER, Provider.GOOGLE);
    }

    private Removed removed(Provider provider) {
        return new Removed(provider, secrets.encrypt("t"));
    }

    private static String key() {
        return Base64.getEncoder().encodeToString(new byte[32]);
    }
}
