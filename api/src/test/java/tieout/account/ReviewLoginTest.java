package tieout.account;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;

import jakarta.servlet.http.Cookie;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import org.springframework.test.web.servlet.assertj.MockMvcTester.MockMvcRequestBuilder;
import tieout.ApiTest;

/** 커넥터 심사자가 비밀번호로 들어오는 길. */
@ApiTest
class ReviewLoginTest {

    /** application-test.yaml에 이 비밀번호의 해시가 있다. */
    private static final String PASSWORD = "correct horse battery staple";

    private static MockMvcRequestBuilder enter(MockMvcTester mvc, String password, String address) {
        return mvc.post().uri("/api/review").with(csrf()).contentType(MediaType.APPLICATION_JSON)
                .content("{\"password\": \"" + password + "\"}")
                .with(request -> {
                    request.setRemoteAddr(address);
                    return request;
                });
    }

    @Autowired
    private MockMvcTester mvc;

    @Autowired
    private JdbcClient jdbc;

    private Cookie session;

    @BeforeEach
    void newBrowser() {
        session = null;
    }

    private MockHttpServletResponse send(MockMvcRequestBuilder request) {
        MockHttpServletResponse response =
                (session == null ? request : request.cookie(session)).exchange().getResponse();
        Cookie given = response.getCookie("SESSION");
        session = given == null ? session : given;
        return response;
    }

    private int accounts() {
        return jdbc.sql("SELECT count(*) FROM account WHERE id = :id").param("id", ReviewLogin.ACCOUNT)
                .query(Integer.class).single();
    }

    @Test
    void thePasswordOpensOneOrdinaryAccount() throws Exception {
        assertThat(mvc.get().uri("/api/review")).hasStatus(204);
        assertThat(send(enter(mvc, PASSWORD, "192.0.2.1")).getStatus()).isEqualTo(204);
        assertThat(send(mvc.get().uri("/api/session")).getContentAsString())
                .contains("\"account\":\"" + ReviewLogin.ACCOUNT.toString().substring(0, 8) + "\"",
                        "\"operator\":false", "\"logins\":[]");
        assertThat(send(mvc.get().uri("/api/admin")).getStatus()).isEqualTo(404);
        session = null;
        assertThat(send(enter(mvc, PASSWORD, "192.0.2.1")).getStatus()).isEqualTo(204);
        assertThat(accounts()).isOne();
    }

    @Test
    void aWrongPasswordIsRefusedAndTriesAreLimited() {
        for (int i = 0; i < ReviewLogin.TRIES; i++) {
            assertThat(enter(mvc, "wrong", "192.0.2.2")).hasStatus(401);
        }
        assertThat(enter(mvc, PASSWORD, "192.0.2.2")).hasStatus(429);
        assertThat(mvc.post().uri("/api/review").with(csrf()).contentType(MediaType.APPLICATION_JSON)
                .content("{}")).hasStatus(401);
    }

    @Test
    void theAccountCannotBeDeletedOrGivenAnotherLogin() {
        send(enter(mvc, PASSWORD, "192.0.2.3"));
        assertThat(send(mvc.delete().uri("/api/account").with(csrf())).getStatus()).isEqualTo(403);
        assertThat(accounts()).isOne();
        assertThat(send(mvc.get().uri("/oauth2/authorization/google?connect")).getStatus()).isEqualTo(404);
    }
}
