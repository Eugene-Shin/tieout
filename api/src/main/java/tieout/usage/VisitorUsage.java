package tieout.usage;

import jakarta.servlet.http.Cookie;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.net.Inet6Address;
import java.net.InetAddress;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.Map;
import java.util.UUID;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseCookie;
import org.springframework.security.crypto.keygen.KeyGenerators;
import org.springframework.stereotype.Component;
import org.springframework.web.util.WebUtils;
import tieout.Limits;
import tieout.Problem;

/**
 * 로그인하지 않은 요청을 하루 단위로 센다. 한 주소를 여러 사람이 쓰는 회사도 막히지 않게 브라우저마다 세고,
 * 쿠키를 지워 가며 쓰지 못하게 주소로도 센다. 쿠키를 받지 않는 프로그램은 주소로만 막힌다.
 *
 * <p>쿠키와 주소는 날마다 새로 만드는 비밀 값으로 해시해 메모리에만 두고, 하루가 지나면 지운다. API 서버는 한
 * 대이고, 다시 켜면 처음부터 센다.
 */
@Component
public class VisitorUsage {

    private static final String COOKIE = "tieout_visitor";

    private final Clock clock;
    private final int browserLimit;
    private final int addressLimit;
    private final boolean secureCookie;
    private final Map<String, Integer> counts = new HashMap<>();
    private Instant day = Instant.EPOCH;
    private SecretKeySpec key;

    @Autowired
    VisitorUsage(Limits limits, @Value("${server.servlet.session.cookie.secure}") boolean secureCookie) {
        this(limits.anonymousDaily(), limits.addressDaily(), secureCookie, Clock.systemUTC());
    }

    VisitorUsage(int browserLimit, int addressLimit, boolean secureCookie, Clock clock) {
        this.browserLimit = browserLimit;
        this.addressLimit = addressLimit;
        this.secureCookie = secureCookie;
        this.clock = clock;
    }

    public synchronized Usage of(HttpServletRequest request) {
        Day today = today();
        Usage address = Usage.of(addressLimit, count(address(request)), today.end());
        Cookie cookie = WebUtils.getCookie(request, COOKIE);
        Usage browser = Usage.of(browserLimit, cookie == null ? 0 : count(browser(cookie.getValue())), today.end());
        return browser.left() <= address.left() ? browser
                : new Usage(browser.limit(), address.left(), today.end());
    }

    /** 하나를 쓴다. 남은 것이 없으면 거절한다. 되돌리는 일을 돌려준다. */
    public synchronized Runnable take(HttpServletRequest request, HttpServletResponse response) {
        if (of(request).left() == 0) {
            throw new Problem(HttpStatus.TOO_MANY_REQUESTS,
                    "로그인 없이 오늘 조회할 수 있는 수를 모두 썼습니다. 로그인하거나 내일 다시 이용해 주세요.");
        }
        Cookie cookie = WebUtils.getCookie(request, COOKIE);
        String visitor = cookie == null ? UUID.randomUUID().toString() : cookie.getValue();
        if (cookie == null) {
            response.addHeader(HttpHeaders.SET_COOKIE, ResponseCookie.from(COOKIE, visitor)
                    .path("/").maxAge(Duration.ofDays(1)).httpOnly(true).secure(secureCookie).sameSite("Lax")
                    .build().toString());
        }
        String browser = browser(visitor);
        String address = address(request);
        counts.merge(browser, 1, Integer::sum);
        counts.merge(address, 1, Integer::sum);
        return () -> giveBack(browser, address);
    }

    /** 날이 바뀌었으면 해시가 달라 아무것도 바뀌지 않는다. */
    private synchronized void giveBack(String... counted) {
        for (String hashed : counted) {
            counts.computeIfPresent(hashed, (key, count) -> count - 1);
        }
    }

    private int count(String hashed) {
        return counts.getOrDefault(hashed, 0);
    }

    private Day today() {
        Day today = Day.today(clock);
        if (!today.start().equals(day)) {
            counts.clear();
            key = new SecretKeySpec(KeyGenerators.secureRandom(32).generateKey(), "HmacSHA256");
            day = today.start();
        }
        return today;
    }

    private String browser(String visitor) {
        return hash("browser " + visitor);
    }

    private String address(HttpServletRequest request) {
        return hash("address " + network(request.getRemoteAddr()));
    }

    /** IPv6는 한 사람이 /64 전체를 쓰므로 앞 64비트로 센다. */
    private static String network(String address) {
        try {
            // 서버가 알려 준 주소는 늘 숫자라 DNS를 묻지 않는다.
            InetAddress parsed = InetAddress.getByName(address);
            return parsed instanceof Inet6Address
                    ? HexFormat.of().formatHex(Arrays.copyOf(parsed.getAddress(), 8))
                    : address;
        } catch (UnknownHostException e) {
            return address;
        }
    }

    private String hash(String text) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(key);
            return HexFormat.of().formatHex(mac.doFinal(text.getBytes(StandardCharsets.UTF_8)));
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
    }
}
