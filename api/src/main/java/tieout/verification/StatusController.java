package tieout.verification;

import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

/** 밖에서 서비스가 도는지 볼 때 쓴다(infra/watch.sh). 누구나 볼 수 있어 까닭이나 수는 답하지 않는다. */
@RestController
class StatusController {

    private final JdbcClient jdbc;

    StatusController(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    /**
     * 검증이 10분 넘게 기다리는데 그동안 끝난 것이 없거나, 한 시간 안에 맡긴 것이 우리 쪽 문제로 5건부터, 절반 이상 실패했으면
     * 503이다. API가 바로 거절한 줄과 AI 분석이 끝난 것은 검증이 끝난 것으로 보지 않는다. 없는 공시를 찾은 것은 첫 번째 시도에서
     * 끝나 실패로 세지 않는다. AI 분석은 외부 서버가 붐벼 실패하는 일이 잦아 보지 않는다.
     */
    @GetMapping("/api/status")
    ResponseEntity<Void> status() {
        boolean isWell = jdbc.sql("""
                SELECT NOT (stuck AND NOT moving) AND (failed < 5 OR failed < verified)
                FROM (SELECT count(*) FILTER (WHERE created_at < now() - interval '10 minutes') > 0 AS stuck
                      FROM request WHERE state = 'QUEUED' AND stage = 'CODE') waiting,
                     (SELECT EXISTS (SELECT 1 FROM request WHERE stage = 'CODE' AND step IS NOT NULL
                                         AND finished_at > now() - interval '10 minutes')
                          OR EXISTS (SELECT 1 FROM verification WHERE model IS NULL
                                         AND created_at > now() - interval '10 minutes')
                          AS moving) worker,
                     (SELECT count(*) FILTER (WHERE state = 'FAILED' AND (step = 'VERIFY' OR attempts >= 3)) AS failed,
                             count(*) FILTER (WHERE verification_id IS NOT NULL) AS verified
                      FROM request WHERE created_at > now() - interval '1 hour') recent
                """).query(Boolean.class).single();
        return ResponseEntity.status(isWell ? HttpStatus.OK : HttpStatus.SERVICE_UNAVAILABLE).build();
    }
}
