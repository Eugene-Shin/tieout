package tieout.usage;

import java.time.Instant;

/** 하루 한도에서 남은 수와, 한도가 다시 채워지는 시각. */
public record Usage(int limit, int left, Instant resetsAt) {

    static Usage of(int limit, int used, Instant resetsAt) {
        return new Usage(limit, Math.max(0, limit - used), resetsAt);
    }
}
