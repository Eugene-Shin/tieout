package tieout.company;

import java.time.Duration;
import java.time.Instant;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import tieout.Problem;

/** 한 계정이 1분에 확인할 수 있는 횟수. 한 번에 50개 이름을 목록 전체와 비교한다. API 서버는 한 대라 메모리에서 센다. */
@Component
class CheckLimit {

    static final int A_MINUTE = 20;

    private final Map<UUID, Integer> counts = new HashMap<>();
    private Instant until = Instant.EPOCH;

    synchronized void take(UUID account) {
        Instant now = Instant.now();
        if (now.isAfter(until)) {
            counts.clear();
            until = now.plus(Duration.ofMinutes(1));
        }
        if (counts.merge(account, 1, Integer::sum) > A_MINUTE) {
            throw new Problem(HttpStatus.TOO_MANY_REQUESTS, "확인 요청이 너무 많습니다. 1분 뒤 다시 시도해 주세요.");
        }
    }
}
