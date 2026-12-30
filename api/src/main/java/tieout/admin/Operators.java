package tieout.admin;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpSession;
import java.io.Serializable;
import java.time.Duration;
import java.time.Instant;
import java.util.OptionalLong;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;
import tieout.Problem;
import tieout.admin.OperatorLog.Action;

/** 운영 화면을 쓸 수 있는 계정. 로그인만으로는 부족하고 인증 앱의 번호까지 넣어야 한다. */
@Repository
public class Operators {

    static final int TRIES = 5;
    static final Duration IDLE = Duration.ofMinutes(30);
    /** 계속 쓰고 있어도 이만큼 지나면 다시 묻는다. */
    static final Duration LONGEST = Duration.ofHours(12);

    private static final String KEY = "operator.entered";

    private final JdbcClient jdbc;
    private final OperatorCode code;
    private final OperatorLog log;

    Operators(JdbcClient jdbc, OperatorCode code, OperatorLog log) {
        this.jdbc = jdbc;
        this.code = code;
        this.log = log;
    }

    /** 이 세션에서 인증번호를 넣은 계정, 넣은 때, 마지막으로 쓴 때. */
    record Entered(UUID account, Instant since, Instant at) implements Serializable {

        private static final long serialVersionUID = 1L;

        boolean isFor(UUID operator) {
            Instant now = Instant.now();
            return account.equals(operator) && now.isBefore(at.plus(IDLE)) && now.isBefore(since.plus(LONGEST));
        }
    }

    /** 화면에 보이는 계정 번호. */
    public static String number(UUID account) {
        return account.toString().substring(0, 8);
    }

    /** 지정을 풀면 바로 막히게 요청마다 확인한다. */
    public boolean has(UUID account) {
        return code.isSet() && jdbc.sql("SELECT 1 FROM operator WHERE account_id = :account")
                .param("account", account)
                .query(Integer.class)
                .optional()
                .isPresent();
    }

    /** 인증번호를 넣은 세션인지. 맞으면 쓰지 않은 시간을 처음부터 다시 잰다. */
    public boolean hasEntered(HttpServletRequest request, UUID account) {
        HttpSession session = request.getSession(false);
        if (session == null || !(session.getAttribute(KEY) instanceof Entered entered) || !entered.isFor(account)) {
            return false;
        }
        session.setAttribute(KEY, new Entered(account, entered.since(), Instant.now()));
        return true;
    }

    void remember(HttpServletRequest request, UUID account) {
        Instant now = Instant.now();
        request.getSession().setAttribute(KEY, new Entered(account, now, now));
    }

    /** 맞는 번호인지. 틀려도 기록이 남아야 해서 던지지 않고 답한다. */
    @Transactional
    boolean enter(UUID account, String given) {
        // 동시에 여러 번호를 넣어 보지 못하게 줄을 세운다.
        jdbc.sql("SELECT 1 FROM operator WHERE account_id = :account FOR UPDATE")
                .param("account", account).query(Integer.class).optional();
        int failed = jdbc.sql("""
                SELECT count(*) FROM operator_log
                WHERE account_id = :account AND action = 'CODE_FAILED' AND at > now() - interval '10 minutes'
                """).param("account", account).query(Integer.class).single();
        if (failed >= TRIES) {
            throw new Problem(HttpStatus.TOO_MANY_REQUESTS, "인증번호를 여러 번 틀렸습니다. 10분 뒤 다시 시도해 주세요.");
        }
        OptionalLong step = code.step(given, Instant.now());
        boolean accepted = step.isPresent() && jdbc.sql("""
                UPDATE operator SET last_step = :step
                WHERE account_id = :account AND (last_step IS NULL OR last_step < :step)
                """).param("step", step.getAsLong()).param("account", account).update() == 1;
        log.add(account, accepted ? Action.CODE_ENTERED : Action.CODE_FAILED, null, null);
        return accepted;
    }
}
