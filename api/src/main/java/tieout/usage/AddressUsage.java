package tieout.usage;

import java.net.Inet6Address;
import java.net.InetAddress;
import java.net.UnknownHostException;
import java.time.Clock;
import java.time.Instant;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.Map;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import tieout.Limits;
import tieout.Problem;

/**
 * 로그인하지 않은 요청을 주소별로 하루 단위로 센다.
 * IP 주소를 저장하지 않으려고 메모리에만 둔다. API 서버는 한 대이고, 다시 켜면 처음부터 센다.
 */
@Component
public class AddressUsage {

    private final Clock clock;
    private final int limit;
    private final Map<String, Integer> counts = new HashMap<>();
    private Instant day = Instant.EPOCH;

    @Autowired
    AddressUsage(Limits limits) {
        this(limits.anonymousDaily(), Clock.systemUTC());
    }

    AddressUsage(int limit, Clock clock) {
        this.limit = limit;
        this.clock = clock;
    }

    public synchronized Usage of(String address) {
        Day today = today();
        return Usage.of(limit, counts.getOrDefault(network(address), 0), today.end());
    }

    /** 하나를 쓴다. 남은 것이 없으면 거절한다. */
    public synchronized void take(String address) {
        today();
        String network = network(address);
        int used = counts.getOrDefault(network, 0);
        if (used >= limit) {
            throw new Problem(HttpStatus.TOO_MANY_REQUESTS,
                    "로그인 없이 하루에 조회할 수 있는 " + limit + "건을 모두 썼습니다. 내일 다시 이용해 주세요.");
        }
        counts.put(network, used + 1);
    }

    private Day today() {
        Day today = Day.today(clock);
        if (!today.start().equals(day)) {
            counts.clear();
            day = today.start();
        }
        return today;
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
}
