package tieout.admin;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tieout.Problem;

/** 운영 화면에 들어오는 일과 운영 기록. 누가 부를 수 있는지는 SecurityConfig가 정한다. */
@RestController
@RequestMapping("/api/admin")
class AdminController {

    private final Operators operators;
    private final OperatorLog log;

    AdminController(Operators operators, OperatorLog log) {
        this.operators = operators;
        this.log = log;
    }

    record Entry(boolean entered) {
    }

    record Code(@NotNull @Size(max = 10) String code) {
    }

    /** 인증번호를 넣기 전에도 답한다. */
    @GetMapping
    Entry entry(@AuthenticationPrincipal UUID operator, HttpServletRequest request) {
        return new Entry(operators.hasEntered(request, operator));
    }

    @PostMapping("/code")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void enter(@AuthenticationPrincipal UUID operator, @Valid @RequestBody Code code, HttpServletRequest request) {
        if (!operators.enter(operator, code.code())) {
            throw new Problem(HttpStatus.BAD_REQUEST, "인증번호가 맞지 않습니다. 새 번호가 나오면 다시 입력해 주세요.");
        }
        operators.remember(request, operator);
        // 전에 새어 나간 세션 쿠키로는 운영 화면이 열리지 않게 한다.
        request.changeSessionId();
    }

    @GetMapping("/log")
    OperatorLog.Page log(@RequestParam(defaultValue = "0") @Min(0) @Max(10_000) int page) {
        return log.page(page);
    }
}
