package tieout.usage;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import org.junit.jupiter.api.Test;
import tieout.Problem;

class AddressUsageTest {

    private Instant now = Instant.parse("2026-01-01T14:59:00Z");

    private final AddressUsage usage = new AddressUsage(2, new Clock() {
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
    void eachAddressIsCountedUntilMidnightInKorea() {
        usage.take("192.0.2.1");
        assertThat(usage.of("192.0.2.1")).isEqualTo(new Usage(2, 1, Instant.parse("2026-01-01T15:00:00Z")));
        usage.take("192.0.2.1");
        assertThatThrownBy(() -> usage.take("192.0.2.1")).isInstanceOf(Problem.class);
        usage.take("192.0.2.2");
        now = Instant.parse("2026-01-01T15:00:00Z");
        assertThat(usage.of("192.0.2.1").left()).isEqualTo(2);
    }

    @Test
    void addressesInOneIpv6NetworkAreCountedTogether() {
        usage.take("2001:db8::1");
        usage.take("2001:db8::2");
        assertThat(usage.of("2001:db8::3").left()).isZero();
        assertThat(usage.of("2001:db8:0:1::1").left()).isEqualTo(2);
    }
}
