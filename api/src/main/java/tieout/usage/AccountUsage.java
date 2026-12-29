package tieout.usage;

import java.time.Clock;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;
import tieout.Limits;
import tieout.Problem;

/** 계정이 오늘 쓴 검증과 AI 분석. 요청 기록에서 센다. */
@Repository
public class AccountUsage {

    private final JdbcClient jdbc;
    private final Limits limits;

    AccountUsage(JdbcClient jdbc, Limits limits) {
        this.jdbc = jdbc;
        this.limits = limits;
    }

    public record Used(int code, int model) {
    }

    public Usage code(UUID account) {
        return Usage.of(limits.accountDaily(), used(account).code(), Day.today(Clock.systemUTC()).end());
    }

    public Usage model(UUID account) {
        return Usage.of(limits.accountModelDaily(), used(account).model(), Day.today(Clock.systemUTC()).end());
    }

    /** 회사를 찾지 못해 워커까지 가지 않은 요청, 저장된 AI 분석을 다시 연 것, 우리 쪽 문제로 실패한 AI 분석은 세지 않는다. */
    public Used used(UUID account) {
        return jdbc.sql("""
                SELECT count(r.id) FILTER (WHERE r.state <> 'FAILED' OR r.attempts > 0)
                           + coalesce(max(a.carried), 0) AS code,
                       count(r.id) FILTER (WHERE r.with_model AND r.state <> 'FAILED' AND r.model_failure IS NULL
                           AND (r.state <> 'DONE' OR r.model_used)) + coalesce(max(a.carried_model), 0) AS model
                FROM (SELECT id,
                             CASE WHEN carried_on = (now() AT TIME ZONE 'Asia/Seoul')::date THEN carried END AS carried,
                             CASE WHEN carried_on = (now() AT TIME ZONE 'Asia/Seoul')::date THEN carried_model END
                                 AS carried_model
                      FROM account WHERE id = :account) a
                LEFT JOIN request r
                    ON r.account_id = a.id AND r.created_at >= date_trunc('day', now(), 'Asia/Seoul')
                """)
                .param("account", account)
                .query(Used.class)
                .single();
    }

    /** 목록에 남지 않는 검증(공시 전 파일) 하나를 쓴다. 되돌리는 일을 돌려준다. */
    @Transactional
    public Runnable take(UUID account) {
        lock(account);
        check(account, 1);
        return carry(account, 1, 0);
    }

    /** 공시 전 파일의 AI 분석 하나를 쓴다. 되돌리는 일을 돌려준다. */
    @Transactional
    public Runnable takeModel(UUID account) {
        lock(account);
        Usage left = model(account);
        if (left.left() == 0) {
            throw new Problem(HttpStatus.TOO_MANY_REQUESTS,
                    "오늘 할 수 있는 AI 분석 " + left.limit() + "건을 모두 썼습니다. 내일 다시 이용해 주세요.");
        }
        return carry(account, 0, 1);
    }

    private Runnable carry(UUID account, int code, int model) {
        jdbc.sql("""
                UPDATE account SET
                    carried = CASE WHEN carried_on = d.today THEN carried ELSE 0 END + :code,
                    carried_model = CASE WHEN carried_on = d.today THEN carried_model ELSE 0 END + :model,
                    carried_on = d.today
                FROM (SELECT (now() AT TIME ZONE 'Asia/Seoul')::date AS today) d
                WHERE id = :account
                """)
                .param("code", code)
                .param("model", model)
                .param("account", account)
                .update();
        return () -> jdbc.sql("""
                UPDATE account SET carried = greatest(carried - :code, 0),
                    carried_model = greatest(carried_model - :model, 0)
                WHERE id = :account AND carried_on = (now() AT TIME ZONE 'Asia/Seoul')::date
                """)
                .param("code", code)
                .param("model", model)
                .param("account", account)
                .update();
    }

    /** 검증을 이만큼 더 할 수 없으면 거절한다. */
    public void check(UUID account, int adding) {
        Usage left = code(account);
        if (left.left() < adding) {
            throw new Problem(HttpStatus.TOO_MANY_REQUESTS, left.left() == 0
                    ? "오늘 검증할 수 있는 " + left.limit() + "건을 모두 썼습니다. 내일 다시 이용해 주세요."
                    : "오늘은 " + left.left() + "건까지 더 검증할 수 있습니다.");
        }
    }

    public boolean exists(UUID account) {
        return jdbc.sql("SELECT id FROM account WHERE id = :account")
                .param("account", account)
                .query(UUID.class)
                .optional()
                .isPresent();
    }

    /** 같은 계정의 요청이 동시에 와도 한도를 넘지 않게 줄을 세운다. 트랜잭션 안에서 부른다. */
    public void lock(UUID account) {
        jdbc.sql("SELECT id FROM account WHERE id = :account FOR UPDATE")
                .param("account", account)
                .query(UUID.class)
                .optional()
                // 다른 창에서 계정을 지웠다.
                .orElseThrow(() -> new Problem(HttpStatus.UNAUTHORIZED, "로그인이 끝났습니다. 다시 로그인해 주세요."));
    }

    /** 계정을 만든다. 오늘 지운 계정에 연결됐던 로그인이면 그 계정이 쓴 만큼 이어서 센다. */
    public void open(UUID account, byte[] login) {
        jdbc.sql("""
                INSERT INTO account (id, carried_on, carried, carried_model)
                SELECT :account, d.today, coalesce(u.used, 0), coalesce(u.used_model, 0)
                FROM (SELECT (now() AT TIME ZONE 'Asia/Seoul')::date AS today) d
                LEFT JOIN deleted_usage u ON u.day = d.today AND u.login_hash = :login
                """)
                .param("account", account)
                .param("login", login)
                .update();
    }

    public void keep(byte[] login, Used used) {
        jdbc.sql("""
                INSERT INTO deleted_usage VALUES (:login, (now() AT TIME ZONE 'Asia/Seoul')::date, :code, :model)
                ON CONFLICT (login_hash, day) DO UPDATE SET used = excluded.used, used_model = excluded.used_model
                """)
                .param("login", login)
                .param("code", used.code())
                .param("model", used.model())
                .update();
    }

    @Scheduled(cron = "0 5 0 * * *", zone = "Asia/Seoul")
    void forgetDeleted() {
        jdbc.sql("DELETE FROM deleted_usage WHERE day < (now() AT TIME ZONE 'Asia/Seoul')::date").update();
    }
}
