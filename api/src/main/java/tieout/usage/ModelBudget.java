package tieout.usage;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;
import tieout.Limits;

/** 이번 달 GPU 지출과 오늘 받은 AI 분석의 수. 한도에 닿으면 AI 분석만 멈추고 코드 검증은 계속한다. */
@Repository
public class ModelBudget {

    private final JdbcClient jdbc;
    private final Limits.Model limits;
    private final ModelSettings settings;

    ModelBudget(JdbcClient jdbc, Limits limits, ModelSettings settings) {
        this.jdbc = jdbc;
        this.limits = limits.model();
        this.settings = settings;
    }

    /** 여러 계정이 동시에 물어도 한도를 넘지 않게 줄을 세운다. 요청을 넣는 트랜잭션 안에서 부른다. */
    public boolean isOpenForNext() {
        jdbc.sql("SELECT 1 FROM pg_advisory_xact_lock(hashtext('tieout.model_budget'))")
                .query(Integer.class)
                .single();
        return isOpen();
    }

    public boolean isOpen() {
        ModelSettings.Given given = settings.given();
        int daily = given.modelDaily() == null ? limits.daily() : given.modelDaily();
        return given.modelOpen() && isWithinSpending() && countToday() < daily;
    }

    /** 저장된 AI 분석을 다시 연 것은 세지 않고, 전날 맡겨 오늘 한 것은 오늘로 센다. 공시 전 파일의 분석은 계정에 센 수만 있다. */
    public int countToday() {
        return jdbc.sql("""
                SELECT count(*) + (SELECT coalesce(sum(carried_model), 0) FROM account
                                   WHERE carried_on = (now() AT TIME ZONE 'Asia/Seoul')::date)
                FROM request
                WHERE with_model AND (state IN ('QUEUED', 'RUNNING') OR model_used
                    AND greatest(created_at, finished_at) >= date_trunc('day', now(), 'Asia/Seoul'))
                """)
                .query(Integer.class)
                .single();
    }

    /** 이미 쓴 시간에, 받아 두고 아직 끝나지 않은 분석이 쓸 시간을 어림해 더한다. */
    public boolean isWithinSpending() {
        double seconds = jdbc.sql("""
                SELECT (SELECT coalesce(sum(seconds), 0) FROM model_usage
                        WHERE day >= date_trunc('month', now() AT TIME ZONE 'Asia/Seoul'))
                    + :expected * (SELECT count(*) FROM request WHERE with_model AND state IN ('QUEUED', 'RUNNING'))
                """)
                .param("expected", limits.expectedSeconds())
                .query(Double.class)
                .single();
        return seconds / 3600 * limits.hourlyUsd() < limits.monthlyUsd();
    }
}
