package tieout.admin;

import static java.nio.charset.StandardCharsets.UTF_8;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.authentication;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;

import jakarta.servlet.http.Cookie;
import java.time.Instant;
import java.util.Base64;
import java.util.UUID;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.test.web.servlet.assertj.MockMvcTester;
import org.springframework.test.web.servlet.assertj.MockMvcTester.MockMvcRequestBuilder;
import org.springframework.test.web.servlet.assertj.MvcTestResult;
import tieout.account.AccountAuthentication;

/** 세션 쿠키를 들고 운영 화면을 쓰는 브라우저. */
public final class AdminBrowser {

    /** application-test.yaml의 열쇠. */
    static final OperatorCode CODE = new OperatorCode("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ");

    private final MockMvcTester mvc;
    private UUID account;
    private Cookie session;

    private AdminBrowser(MockMvcTester mvc, UUID account) {
        this.mvc = mvc;
        this.account = account;
    }

    public static UUID account(JdbcClient jdbc) {
        UUID id = UUID.randomUUID();
        jdbc.sql("INSERT INTO account VALUES (:id, '2020-01-01', 0, 0)").param("id", id).update();
        return id;
    }

    public static UUID operator(JdbcClient jdbc) {
        UUID id = account(jdbc);
        jdbc.sql("INSERT INTO operator (account_id) VALUES (:id)").param("id", id).update();
        return id;
    }

    public static AdminBrowser of(MockMvcTester mvc, UUID account) {
        return new AdminBrowser(mvc, account);
    }

    /** 인증번호까지 넣은 운영자. */
    public static AdminBrowser entered(MockMvcTester mvc, JdbcClient jdbc) {
        AdminBrowser browser = of(mvc, operator(jdbc));
        browser.enter(CODE.at(Instant.now()));
        return browser;
    }

    UUID account() {
        return account;
    }

    /** 이 세션의 쿠키를 들고 있게 한다. */
    void use(String sessionId) {
        session = new Cookie("SESSION", Base64.getEncoder().encodeToString(sessionId.getBytes(UTF_8)));
    }

    /** 같은 세션에서 다른 계정으로 로그인한다. */
    void become(UUID other) {
        account = other;
    }

    MvcTestResult enter(String code) {
        return post("/code", "{\"code\":\"" + code + "\"}");
    }

    public MvcTestResult get(String path) {
        return send(mvc.get().uri("/api/admin" + path));
    }

    public MvcTestResult post(String path, String json) {
        return send(mvc.post().uri("/api/admin" + path).with(csrf())
                .contentType(MediaType.APPLICATION_JSON).content(json));
    }

    public MvcTestResult send(MockMvcRequestBuilder request) {
        if (session != null) {
            request.cookie(session);
        }
        MvcTestResult result = request.with(authentication(new AccountAuthentication(account))).exchange();
        Cookie given = result.getResponse().getCookie("SESSION");
        session = given == null ? session : given;
        return result;
    }
}
