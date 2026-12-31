package tieout.admin;

import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

/** 오늘까지 며칠 동안 기능을 쓴 수. */
@Repository
class UseStats {

    private final JdbcClient jdbc;

    UseStats(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    /** counts에는 한 번이라도 있던 것만 들어 있다. */
    record DayUses(LocalDate day, Map<String, Integer> counts) {
    }

    /** 방문자 가운데 몇 명이 그 일까지 했는지. 방문자는 VisitStats처럼 가르되, 맡긴 일의 계정도 함께 본다. */
    record Funnel(int visitors, int verified, int signedIn, int analyzed) {
    }

    /**
     * 기능의 이름은 tieout.visit.Uses와 워커의 Store에 있다.
     *
     * @param modelSeconds AI를 맡겨 끝날 때까지 걸린 시간의 가운데값. 끝난 것이 없으면 null
     */
    record Uses(List<DayUses> days, Funnel funnel, Integer modelSeconds) {
    }

    Uses uses(int days) {
        Map<LocalDate, Map<String, Integer>> found = new TreeMap<>();
        jdbc.sql("""
                SELECT d::date AS day, c.name, c.count
                FROM generate_series((now() AT TIME ZONE 'Asia/Seoul')::date - (:days - 1),
                                     (now() AT TIME ZONE 'Asia/Seoul')::date, interval '1 day') d
                LEFT JOIN daily_count c ON c.day = d::date
                """).param("days", days).query(row -> {
                    Map<String, Integer> counts = found.computeIfAbsent(
                            row.getObject("day", LocalDate.class), day -> new TreeMap<>());
                    if (row.getString("name") != null) {
                        counts.put(row.getString("name"), row.getInt("count"));
                    }
                });
        List<DayUses> each = found.entrySet().stream().map(e -> new DayUses(e.getKey(), e.getValue())).toList();
        return new Uses(each, funnel(days), modelSeconds(days));
    }

    private Funnel funnel(int days) {
        return jdbc.sql("""
                WITH found AS (SELECT at, address, browser, account_id, signed_in, NULL AS step FROM visit
                               UNION ALL SELECT at, address, browser, account_id, false, step FROM visit_step),
                     each AS (SELECT signed_in, step, (address, browser, coalesce(account_id,
                                     first_value(account_id) OVER (PARTITION BY address, browser
                                         ORDER BY account_id IS NULL, step IS NOT NULL, at))) AS visitor
                              FROM found
                              WHERE at >= date_trunc('day', now(), 'Asia/Seoul') - make_interval(days => :days - 1)),
                     visitor AS (SELECT bool_or(signed_in) AS signed_in, bool_or(step = 'VERIFY') AS verified,
                                        bool_or(step = 'AI') AS analyzed
                                 FROM each GROUP BY visitor HAVING bool_or(step IS NULL))
                SELECT count(*) AS visitors, count(*) FILTER (WHERE verified) AS verified,
                       count(*) FILTER (WHERE signed_in) AS signed_in, count(*) FILTER (WHERE analyzed) AS analyzed
                FROM visitor
                """).param("days", days).query(Funnel.class).single();
    }

    private Integer modelSeconds(int days) {
        return jdbc.sql("""
                SELECT percentile_cont(0.5)
                    WITHIN GROUP (ORDER BY extract(epoch FROM finished_at - created_at))::integer
                FROM request
                WHERE model_used AND state = 'DONE' AND model_failure IS NULL
                    AND finished_at >= date_trunc('day', now(), 'Asia/Seoul') - make_interval(days => :days - 1)
                """).param("days", days).query((row, number) -> row.getObject(1, Integer.class)).list().get(0);
    }
}
