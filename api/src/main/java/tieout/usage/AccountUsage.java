package tieout.usage;

import java.time.Clock;
import java.time.OffsetDateTime;
import java.time.format.DateTimeFormatter;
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

    private static final DateTimeFormatter UNTIL = DateTimeFormatter.ofPattern("yyyy년 M월 d일 H시 m분");

    private final JdbcClient jdbc;
    private final Limits limits;
    private final ModelSettings settings;

    AccountUsage(JdbcClient jdbc, Limits limits, ModelSettings settings) {
        this.jdbc = jdbc;
        this.limits = limits;
        this.settings = settings;
    }

    public record Used(int code, int model) {
    }

    public Usage code(UUID account) {
        return Usage.of(limits.accountDaily(), used(account).code(), Day.today(Clock.systemUTC()).end());
    }

    public Usage model(UUID account) {
        return Usage.of(settings.accountDaily(), used(account).model(), Day.today(Clock.systemUTC()).end());
    }

    /**
     * 회사나 공시를 찾지 못해 검증까지 가지 못한 요청, 저장된 AI 분석을 다시 연 것, 우리 쪽 문제로 실패한 AI 분석은 세지
     * 않는다. 다만 검증까지 가지 못한 요청도 하루 한도를 넘는 것부터는 센다. 없는 번호를 끝없이 넣지 못하게 한다.
     */
    private Used used(UUID account) {
        return used(account, limits.accountDaily());
    }

    /** 지우거나 해제하는 로그인에 남길 수. 다시 가입해 봐주는 건수를 새로 받지 못하게 실패도 모두 센다. */
    public Used usedWithFailures(UUID account) {
        return used(account, 0);
    }

    private Used used(UUID account, int forgiven) {
        return jdbc.sql("""
                SELECT count(r.id) FILTER (WHERE r.state <> 'FAILED' OR r.step <> 'FETCH')
                           + greatest(count(r.id) FILTER (WHERE r.state = 'FAILED'
                                               AND (r.step IS NULL OR r.step = 'FETCH')) - :forgiven, 0)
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
                .param("forgiven", forgiven)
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
        checkSuspension(account);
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

    /** 이용이 정지됐거나 검증을 이만큼 더 할 수 없으면 거절한다. */
    public void check(UUID account, int adding) {
        checkSuspension(account);
        Usage left = code(account);
        if (left.left() < adding) {
            throw new Problem(HttpStatus.TOO_MANY_REQUESTS, left.left() == 0
                    ? "오늘 검증할 수 있는 " + left.limit() + "건을 모두 썼습니다. 내일 다시 이용해 주세요."
                    : "오늘은 " + left.left() + "건까지 더 검증할 수 있습니다.");
        }
    }

    /** 정지된 동안에도 저장된 결과를 보고 계정을 지울 수는 있다. */
    private void checkSuspension(UUID account) {
        jdbc.sql("SELECT suspended_until FROM account WHERE id = :account AND suspended_until > now()")
                .param("account", account)
                .query(OffsetDateTime.class)
                .optional()
                .ifPresent(until -> {
                    throw new Problem(HttpStatus.FORBIDDEN, "이용이 정지된 계정입니다. "
                            + until.atZoneSameInstant(Day.KST).format(UNTIL) + "까지 검증을 요청할 수 없습니다.");
                });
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
        if (!tryLock(account)) {
            // 다른 창에서 계정을 지웠다.
            throw new Problem(HttpStatus.UNAUTHORIZED, "로그인이 끝났습니다. 다시 로그인해 주세요.");
        }
    }

    /** 지운 계정이면 false. */
    public boolean tryLock(UUID account) {
        return jdbc.sql("SELECT id FROM account WHERE id = :account FOR UPDATE")
                .param("account", account)
                .query(UUID.class)
                .optional()
                .isPresent();
    }

    /** 계정을 만든다. 오늘 지운 계정에 연결됐던 로그인이면 그 계정이 쓴 만큼 이어서 세고, 정지됐던 로그인이면 정지도 잇는다. */
    public void open(UUID account, byte[] login) {
        jdbc.sql("""
                INSERT INTO account (id, carried_on, carried, carried_model, suspended_until)
                SELECT :account, d.today, coalesce(u.used, 0), coalesce(u.used_model, 0),
                       (SELECT max(suspended_until) FROM deleted_usage WHERE login_hash = :login)
                FROM (SELECT (now() AT TIME ZONE 'Asia/Seoul')::date AS today) d
                LEFT JOIN deleted_usage u ON u.day = d.today AND u.login_hash = :login
                """)
                .param("account", account)
                .param("login", login)
                .update();
    }

    /** 지우는 계정의 로그인에 오늘 쓴 수와 정지를 남긴다. */
    public void keep(UUID account, byte[] login, Used used) {
        jdbc.sql("""
                INSERT INTO deleted_usage VALUES (:login, (now() AT TIME ZONE 'Asia/Seoul')::date, :code, :model,
                    (SELECT suspended_until FROM account WHERE id = :account))
                ON CONFLICT (login_hash, day) DO UPDATE SET
                    used = greatest(deleted_usage.used, excluded.used),
                    used_model = greatest(deleted_usage.used_model, excluded.used_model),
                    suspended_until = greatest(deleted_usage.suspended_until, excluded.suspended_until)
                """)
                .param("account", account)
                .param("login", login)
                .param("code", used.code())
                .param("model", used.model())
                .update();
    }

    @Scheduled(cron = "0 5 0 * * *", zone = "Asia/Seoul")
    public void forgetDeleted() {
        jdbc.sql("""
                DELETE FROM deleted_usage WHERE day < (now() AT TIME ZONE 'Asia/Seoul')::date
                    AND (suspended_until IS NULL OR suspended_until <= now())
                """).update();
    }
}
