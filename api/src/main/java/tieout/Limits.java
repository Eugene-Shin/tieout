package tieout;

import java.util.Set;
import org.springframework.boot.context.properties.ConfigurationProperties;

/** application.yaml의 tieout.* 한도. reports는 지금 받는 보고서다. */
@ConfigurationProperties("tieout")
public record Limits(int anonymousDaily, int addressDaily, int accountDaily, int accountModelDaily, int totalDaily,
        int maxQueued, Set<ReportType> reports, Model model) {

    /**
     * @param daily 서비스 전체에서 하루에 받는 AI 분석의 수
     * @param provider 공시 내용을 받는 외부 회사. 직접 띄운 서버이면 비어 있다
     */
    public record Model(double monthlyUsd, double hourlyUsd, int expectedSeconds, int daily, String provider) {
    }
}
