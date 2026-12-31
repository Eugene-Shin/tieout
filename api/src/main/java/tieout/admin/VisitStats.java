package tieout.admin;

import java.time.Instant;
import java.time.LocalDate;
import java.util.List;
import java.util.UUID;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;
import tieout.admin.OperatorLog.Action;

/** 오늘까지 며칠 동안의 방문. 하루는 한국 시각 0시에 시작한다. */
@Repository
class VisitStats {

    static final int PAGE = 50;

    private static final String VISITORS = "count(DISTINCT visitor)";
    private static final String SINCE = """
            at >= date_trunc('day', now(), 'Asia/Seoul') - make_interval(days => :days - 1)
            """;
    private static final String IN_PERIOD = "(SELECT *, " + visitor("") + "FROM visit WHERE " + SINCE + ") v";
    private static final String DAY = "(at AT TIME ZONE 'Asia/Seoul')::date";

    private final JdbcClient jdbc;
    private final OperatorLog log;

    VisitStats(JdbcClient jdbc, OperatorLog log) {
        this.jdbc = jdbc;
        this.log = log;
    }

    record DayCount(LocalDate day, int visitors, int views) {
    }

    record Named(String name, int count) {
    }

    /**
     * 며칠 걸러 다시 온 방문자는 visitors에 한 번만 센다.
     *
     * @param screens 화면마다 열린 수
     * @param landings 그 기간에 처음 연 화면마다 방문자의 수. 아래도 모두 방문자의 수다
     * @param referrers 들어온 다른 사이트
     * @param promotions 홍보 링크에 붙인 이름(utm)
     * @param devices 휴대폰인지 PC인지
     * @param countries 나라. 모르면 빠진다
     */
    record Visits(int visitors, int views, List<DayCount> days, List<Named> screens, List<Named> landings,
            List<Named> referrers, List<Named> promotions, List<Named> devices, List<Named> countries) {
    }

    /** accounts는 그 주소에서 로그인한 계정의 번호. 없으면 null이다. */
    record Address(String address, int views, int browsers, String accounts, Instant first, Instant last) {
    }

    record Addresses(List<Address> items, int total, int size) {
    }

    Visits visits(int days) {
        List<DayCount> each = jdbc.sql("""
                SELECT d::date AS day, count(v.at) AS views, count(DISTINCT visitor) AS visitors
                FROM generate_series((now() AT TIME ZONE 'Asia/Seoul')::date - (:days - 1),
                                     (now() AT TIME ZONE 'Asia/Seoul')::date, interval '1 day') d
                LEFT JOIN (SELECT at,\s""" + DAY + " AS day, " + visitor(", " + DAY) + """
                FROM visit WHERE\s""" + SINCE + """
                ) v ON v.day = d::date
                GROUP BY d ORDER BY d
                """).param("days", days).query(DayCount.class).list();
        int visitors = jdbc.sql("SELECT " + VISITORS + " FROM " + IN_PERIOD)
                .param("days", days).query(Integer.class).single();
        return new Visits(visitors, each.stream().mapToInt(DayCount::views).sum(), each,
                named("screen", "count(*)", days), landings(days), named("referrer", VISITORS, days),
                named("concat_ws(' / ', coalesce(source, CASE WHEN coalesce(medium, campaign) IS NOT NULL"
                        + " THEN '이름 없음' END), medium, campaign)", VISITORS, days),
                named("CASE WHEN is_phone THEN '휴대폰' ELSE 'PC' END", VISITORS, days),
                named("country", VISITORS, days));
    }

    /**
     * 방문자는 IP 주소와 브라우저로 가르고, 같은 곳에서 로그인한 계정이 여럿이면 계정마다 따로 센다. 로그인하지 않고
     * 연 화면은 그곳에서 먼저 로그인한 계정의 것으로 본다. unit을 적으면 그 단위마다 따로 본다.
     */
    private static String visitor(String unit) {
        return "(address, browser, coalesce(account_id, first_value(account_id) OVER (PARTITION BY address, browser"
                + unit + " ORDER BY account_id IS NULL, at))) AS visitor ";
    }

    /** value와 count는 위에 적은 것만 온다. */
    private List<Named> named(String value, String count, int days) {
        return jdbc.sql("SELECT * FROM (SELECT " + value + " AS name, " + count + " AS count FROM " + IN_PERIOD
                + " GROUP BY 1) n WHERE name <> '' ORDER BY count DESC, name LIMIT 20")
                .param("days", days).query(Named.class).list();
    }

    private List<Named> landings(int days) {
        return jdbc.sql("SELECT screen AS name, count(*) AS count FROM (SELECT DISTINCT ON (visitor) screen"
                + " FROM " + IN_PERIOD + " ORDER BY visitor, at) f"
                + " GROUP BY 1 ORDER BY count DESC, name")
                .param("days", days).query(Named.class).list();
    }

    /** 많이 연 주소부터. 개인정보를 본 것이라 기록을 남긴다. */
    @Transactional
    Addresses addresses(UUID operator, int days, int page) {
        log.add(operator, Action.ADDRESSES_SEEN, null, "최근 " + days + "일, " + (page + 1) + "쪽");
        List<Address> items = jdbc.sql("""
                SELECT host(address) AS address, count(*) AS views, count(DISTINCT browser) AS browsers,
                       string_agg(DISTINCT left(account_id::text, 8), ', ') AS accounts,
                       min(at) AS first, max(at) AS last
                FROM visit WHERE\s""" + SINCE + """
                GROUP BY visit.address ORDER BY views DESC, last DESC LIMIT :size OFFSET :offset
                """)
                .param("days", days).param("size", PAGE).param("offset", (long) page * PAGE)
                .query(Address.class).list();
        int total = jdbc.sql("SELECT count(DISTINCT address) FROM visit WHERE " + SINCE)
                .param("days", days).query(Integer.class).single();
        return new Addresses(items, total, PAGE);
    }
}
