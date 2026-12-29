package tieout;

import org.springframework.boot.context.properties.ConfigurationProperties;

/** application.yaml의 tieout.* 한도. */
@ConfigurationProperties("tieout")
public record Limits(int anonymousDaily, int totalDaily, int maxQueued) {
}
