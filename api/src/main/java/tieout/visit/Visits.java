package tieout.visit;

import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Repository;
import tieout.usage.AddressLimit;

/** 어느 화면을 누가(IP 주소) 언제 열었는지. 쿠키를 쓰지 않는다. */
@Repository
class Visits {

    static final int A_MINUTE = 60;

    private static final String OTHER = "그 밖";
    private static final Set<String> SCREENS = Set.of("/", "/example", "/list", "/results", "/filings", "/file",
            "/rules", "/external-ai", "/notices", "/login", "/account", "/connect", "/terms", "/privacy");
    private static final Pattern PROGRAM = Pattern.compile("bot|crawl|spider|headless|lighthouse",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern PHONE = Pattern.compile("Mobi|Android|iPhone|iPad");
    private static final Pattern LABEL = Pattern.compile("(?=.*[a-zA-Z가-힣])[a-zA-Z0-9가-힣_.-]{1,40}");
    private static final Pattern HOST = Pattern.compile("[a-z0-9.-]{1,100}");

    private final JdbcClient jdbc;
    private final Countries countries;
    private final String own;
    private final AddressLimit limit = new AddressLimit(A_MINUTE, Duration.ofMinutes(1));

    Visits(JdbcClient jdbc, Countries countries, @Value("${tieout.login.base-url}") String baseUrl) {
        this.jdbc = jdbc;
        this.countries = countries;
        this.own = URI.create(baseUrl).getHost();
    }

    /** 검색 로봇이나 한 주소에서 너무 많이 보낸 것은 적지 않는다. */
    void add(String address, String browser, UUID account, VisitController.Visit visit) {
        if (!isPerson(browser) || !limit.take(address)) {
            return;
        }
        jdbc.sql("""
                INSERT INTO visit (address, browser, screen, referrer, source, medium, campaign, is_phone, country,
                                   signed_in, account_id)
                VALUES (CAST(:address AS inet), :browser, :screen, :referrer, :source, :medium, :campaign, :phone,
                        :country, CAST(:account AS uuid) IS NOT NULL, CAST(:account AS uuid))
                """)
                .param("address", address)
                .param("browser", hash(browser))
                .param("screen", screen(visit.path()))
                .param("referrer", site(visit.referrer()))
                .param("source", label(visit.source()))
                .param("medium", label(visit.medium()))
                .param("campaign", label(visit.campaign()))
                .param("phone", PHONE.matcher(browser).find())
                .param("country", countries.of(address))
                .param("account", account)
                .update();
    }

    /** 방문이 이어진 일. 비율만 세므로 시각 없이 날까지만 적는다. */
    void addStep(String address, String browser, UUID account, String step) {
        if (isPerson(browser)) {
            jdbc.sql("""
                    INSERT INTO visit_step (at, address, browser, step, account_id)
                    VALUES (date_trunc('day', now(), 'Asia/Seoul'), CAST(:address AS inet), :browser, :step,
                            CAST(:account AS uuid))
                    """)
                    .param("address", address)
                    .param("browser", hash(browser))
                    .param("step", step)
                    .param("account", account)
                    .update();
        }
    }

    private static boolean isPerson(String browser) {
        return browser != null && browser.startsWith("Mozilla/") && !PROGRAM.matcher(browser).find();
    }

    /** 공개된 화면의 이름만 남긴다. 접수번호나 검색어가 섞이지 않는다. */
    private static String screen(String path) {
        String first = "/" + path.replaceFirst("^/", "").split("[/?#]", 2)[0];
        return path.startsWith("/") && SCREENS.contains(first) ? first : OTHER;
    }

    private String site(String referrer) {
        if (referrer == null || !referrer.matches("(?i)https?://.*")) {
            return null;
        }
        String host = referrer.replaceFirst("(?i)^https?://", "").split("[/?#:]", 2)[0].toLowerCase(Locale.ROOT);
        return HOST.matcher(host).matches() && !host.equals(own) ? host : null;
    }

    /** 링크에 붙인 짧은 이름만. 이메일이나 문장이 섞였으면 버린다. */
    private static String label(String given) {
        return given != null && LABEL.matcher(given).matches() ? given.toLowerCase(Locale.ROOT) : null;
    }

    private static byte[] hash(String browser) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(browser.getBytes(StandardCharsets.UTF_8));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    /** 통신비밀보호법 시행령 제41조가 인터넷 로그기록의 보관 기간으로 정한 3개월을 둔다. */
    @Scheduled(cron = "0 10 0 * * *", zone = "Asia/Seoul")
    void forgetOld() {
        jdbc.sql("DELETE FROM visit WHERE at < now() - interval '3 months'").update();
        jdbc.sql("DELETE FROM visit_step WHERE at < now() - interval '3 months'").update();
    }
}
