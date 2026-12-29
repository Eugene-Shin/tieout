package tieout.usage;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import jakarta.servlet.http.Cookie;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import tieout.Problem;

class VisitorUsageTest {

    private Instant now = Instant.parse("2026-01-01T14:59:00Z");

    /** 브라우저마다 2건, 주소마다 3건. */
    private final VisitorUsage usage = new VisitorUsage(2, 3, true, new Clock() {
        @Override
        public Instant instant() {
            return now;
        }

        @Override
        public ZoneId getZone() {
            return ZoneOffset.UTC;
        }

        @Override
        public Clock withZone(ZoneId zone) {
            return this;
        }
    });

    @Test
    void eachBrowserIsCountedUntilMidnightInKorea() {
        MockHttpServletResponse first = take("192.0.2.1", null);
        assertThat(first.getHeader("Set-Cookie")).contains("HttpOnly", "Secure", "SameSite=Lax");
        String browser = first.getCookie("tieout_visitor").getValue();
        assertThat(left("192.0.2.1", browser)).isEqualTo(new Usage(2, 1, Instant.parse("2026-01-01T15:00:00Z")));
        assertThat(take("192.0.2.1", browser).getCookies()).isEmpty();
        assertThatThrownBy(() -> take("192.0.2.1", browser)).isInstanceOf(Problem.class);
        assertThat(left("192.0.2.1", "another").left()).isEqualTo(1);
        now = Instant.parse("2026-01-01T15:00:00Z");
        assertThat(left("192.0.2.1", browser).left()).isEqualTo(2);
    }

    @Test
    void droppingTheCookieStopsAtTheAddressLimit() {
        for (int i = 0; i < 3; i++) {
            take("192.0.2.1", null);
        }
        assertThatThrownBy(() -> take("192.0.2.1", null)).isInstanceOf(Problem.class);
        assertThatThrownBy(() -> take("192.0.2.1", "made-up")).isInstanceOf(Problem.class);
        take("192.0.2.2", null);
    }

    @Test
    void addressesInOneIpv6NetworkAreCountedTogether() {
        take("2001:db8::1", null);
        take("2001:db8::2", null);
        take("2001:db8::3", null);
        assertThat(left("2001:db8::4", null).left()).isZero();
        assertThat(left("2001:db8:0:1::1", null).left()).isEqualTo(2);
    }

    private MockHttpServletResponse take(String address, String browser) {
        MockHttpServletResponse response = new MockHttpServletResponse();
        usage.take(request(address, browser), response);
        return response;
    }

    private Usage left(String address, String browser) {
        return usage.of(request(address, browser));
    }

    private static MockHttpServletRequest request(String address, String browser) {
        MockHttpServletRequest request = new MockHttpServletRequest();
        request.setRemoteAddr(address);
        if (browser != null) {
            request.setCookies(new Cookie("tieout_visitor", browser));
        }
        return request;
    }
}
