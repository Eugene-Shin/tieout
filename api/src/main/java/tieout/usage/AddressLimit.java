package tieout.usage;

import java.time.Duration;
import java.time.Instant;
import java.util.HashMap;
import java.util.Map;

/** 한 주소에서 정한 시간에 보낼 수 있는 횟수. API 서버는 한 대라 메모리에서 센다. */
public final class AddressLimit {

    private final int limit;
    private final Duration span;
    private final Map<String, Integer> counts = new HashMap<>();
    private Instant until = Instant.EPOCH;

    public AddressLimit(int limit, Duration span) {
        this.limit = limit;
        this.span = span;
    }

    /** 하나를 쓴다. 남은 것이 없으면 false. */
    public synchronized boolean take(String address) {
        Instant now = Instant.now();
        if (now.isAfter(until)) {
            counts.clear();
            until = now.plus(span);
        }
        return counts.merge(VisitorUsage.network(address), 1, Integer::sum) <= limit;
    }
}
