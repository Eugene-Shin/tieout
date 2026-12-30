package tieout.usage;

import java.time.Duration;
import java.time.Instant;
import java.util.HashMap;
import java.util.Map;

/** 같은 곳에서 1분에 보낼 수 있는 횟수. API 서버는 한 대라 메모리에서 센다. */
public final class MinuteLimit {

    private final int limit;
    private final Map<String, Integer> counts = new HashMap<>();
    private Instant until = Instant.EPOCH;

    public MinuteLimit(int limit) {
        this.limit = limit;
    }

    /** 하나를 쓴다. 남은 것이 없으면 false. */
    public synchronized boolean take(String who) {
        Instant now = Instant.now();
        if (now.isAfter(until)) {
            counts.clear();
            until = now.plus(Duration.ofMinutes(1));
        }
        return counts.merge(who, 1, Integer::sum) <= limit;
    }
}
