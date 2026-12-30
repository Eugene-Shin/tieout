package tieout.visit;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import java.time.Duration;
import java.util.UUID;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tieout.Problem;
import tieout.admin.Operators;
import tieout.usage.AddressLimit;

/** 화면이 바뀔 때마다 브라우저가 알린다. */
@RestController
class VisitController {

    private final Visits visits;
    private final Operators operators;
    private final Uses uses;
    private final AddressLimit limit = new AddressLimit(Visits.A_MINUTE, Duration.ofMinutes(1));

    VisitController(Visits visits, Operators operators, Uses uses) {
        this.visits = visits;
        this.operators = operators;
        this.uses = uses;
    }

    /** path 말고는 다른 사이트에서 처음 들어왔을 때만 있다. */
    record Visit(@NotNull @Size(max = 2000) String path, @Size(max = 2000) String referrer,
            @Size(max = 200) String source, @Size(max = 200) String medium, @Size(max = 200) String campaign) {
    }

    record Used(@NotNull Uses.Use use) {
    }

    @PostMapping("/api/visits")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void visit(@AuthenticationPrincipal UUID account, @Valid @RequestBody Visit visit, HttpServletRequest request) {
        if (account == null || !operators.has(account)) {
            visits.add(request.getRemoteAddr(), request.getHeader(HttpHeaders.USER_AGENT), account != null,
                    visit);
        }
    }

    /** 서버를 거치지 않고 화면 안에서 쓴 기능. */
    @PostMapping("/api/uses")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void use(@AuthenticationPrincipal UUID account, @Valid @RequestBody Used used, HttpServletRequest request) {
        if (!Uses.ON_SCREEN.contains(used.use())) {
            throw new Problem(HttpStatus.BAD_REQUEST, "화면에서 쓰는 기능이 아닙니다.");
        }
        if (limit.take(request.getRemoteAddr())) {
            uses.add(account, used.use(), 1);
        }
    }
}
