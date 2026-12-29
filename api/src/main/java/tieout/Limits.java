package tieout;

import java.util.Set;
import org.springframework.boot.context.properties.ConfigurationProperties;

/** application.yaml의 tieout.* 한도. reports는 지금 받는 보고서다. */
@ConfigurationProperties("tieout")
public record Limits(int anonymousDaily, int addressDaily, int accountDaily, int accountModelDaily, int totalDaily,
        int maxQueued, Set<ReportType> reports, Model model) {

    public record Model(double monthlyUsd, double hourlyUsd, int expectedSeconds) {
    }
}
