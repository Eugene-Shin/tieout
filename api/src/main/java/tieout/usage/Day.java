package tieout.usage;

import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;

/** 한도를 세는 하루. 한국 시각 0시에 시작한다. */
record Day(Instant start, Instant end) {

    private static final ZoneId KST = ZoneId.of("Asia/Seoul");

    static Day today(Clock clock) {
        LocalDate date = LocalDate.ofInstant(clock.instant(), KST);
        return new Day(date.atStartOfDay(KST).toInstant(), date.plusDays(1).atStartOfDay(KST).toInstant());
    }
}
