package tieout.visit;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import java.util.UUID;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tieout.admin.Operators;

/** 화면이 바뀔 때마다 브라우저가 알린다. */
@RestController
class VisitController {

    private final Visits visits;
    private final Operators operators;

    VisitController(Visits visits, Operators operators) {
        this.visits = visits;
        this.operators = operators;
    }

    /** path 말고는 다른 사이트에서 처음 들어왔을 때만 있다. */
    record Visit(@NotNull @Size(max = 2000) String path, @Size(max = 2000) String referrer,
            @Size(max = 200) String source, @Size(max = 200) String medium, @Size(max = 200) String campaign) {
    }

    @PostMapping("/api/visits")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void visit(@AuthenticationPrincipal UUID account, @Valid @RequestBody Visit visit, HttpServletRequest request) {
        if (account == null || !operators.has(account)) {
            visits.add(request.getRemoteAddr(), request.getHeader(HttpHeaders.USER_AGENT), visit);
        }
    }
}
