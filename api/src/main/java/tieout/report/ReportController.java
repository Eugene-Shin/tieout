package tieout.report;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.time.Duration;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tieout.Problem;
import tieout.usage.AddressLimit;

/** 결과 화면의 "판정이 이상해요". 로그인하지 않아도 보낼 수 있다. */
@RestController
class ReportController {

    static final int A_MINUTE = 5;
    /** 한 주소가 모두의 하루 몫(Reports.A_DAY)을 다 쓰지 못하게 한다. */
    static final int A_DAY = 20;

    private final Reports reports;
    private final AddressLimit minute = new AddressLimit(A_MINUTE, Duration.ofMinutes(1));
    private final AddressLimit day = new AddressLimit(A_DAY, Duration.ofDays(1));

    ReportController(Reports reports) {
        this.reports = reports;
    }

    /** note만 꼭 있다. rceptNo가 없으면 공시 전 파일의 결과다. */
    record Report(@Pattern(regexp = "\\d{14}") String rceptNo, @Pattern(regexp = "[a-z0-9-]{1,60}") String rule,
            @Pattern(regexp = "오류|불일치 가능성|검토 필요") String verdict, @Size(max = 300) String item,
            @NotBlank @Size(max = 1000) String note) {
    }

    @PostMapping("/api/reports")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void report(@Valid @RequestBody Report report, HttpServletRequest request) {
        if (!minute.take(request.getRemoteAddr())) {
            throw new Problem(HttpStatus.TOO_MANY_REQUESTS, "잠시 뒤에 다시 보내 주세요.");
        }
        if (!day.take(request.getRemoteAddr())) {
            throw new Problem(HttpStatus.TOO_MANY_REQUESTS, "오늘은 더 보낼 수 없습니다. 문의 이메일로 알려 주세요.");
        }
        reports.add(report);
    }
}
