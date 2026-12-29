package tieout;

import org.springframework.boot.context.properties.ConfigurationProperties;

/** application.yaml의 tieout.* 한도. */
@ConfigurationProperties("tieout")
public record Limits(int anonymousDaily, int addressDaily, int accountDaily, int accountModelDaily, int totalDaily,
        int maxQueued, Model model) {

    public record Model(double monthlyUsd, double hourlyUsd, int expectedSeconds) {
    }
}
