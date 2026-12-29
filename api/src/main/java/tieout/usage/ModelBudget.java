package tieout.usage;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;
import tieout.Limits;

/** 이번 달 GPU 지출. 한도에 닿으면 AI 분석만 멈추고 코드 검증은 계속한다. */
@Repository
public class ModelBudget {

    private final JdbcClient jdbc;
    private final Limits.Model limits;

    ModelBudget(JdbcClient jdbc, Limits limits) {
        this.jdbc = jdbc;
        this.limits = limits.model();
    }

    /** 이미 쓴 시간에, 받아 두고 아직 끝나지 않은 분석이 쓸 시간을 어림해 더한다. */
    public boolean isOpen() {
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
