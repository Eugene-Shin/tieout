package tieout.admin;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.Pattern;
import java.util.UUID;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** 통계. */
@RestController
@RequestMapping("/api/admin")
class StatsController {

    private static final int MAX_DAYS = 90;

    private final VisitStats visits;
    private final UseStats uses;
    private final AccountStats accounts;

    StatsController(VisitStats visits, UseStats uses, AccountStats accounts) {
        this.visits = visits;
        this.uses = uses;
        this.accounts = accounts;
    }

    @GetMapping("/visits")
    VisitStats.Visits visits(@RequestParam @Min(1) @Max(MAX_DAYS) int days) {
        return visits.visits(days);
    }

    @GetMapping("/addresses")
    VisitStats.Addresses addresses(@AuthenticationPrincipal UUID operator,
            @RequestParam @Min(1) @Max(MAX_DAYS) int days,
            @RequestParam(defaultValue = "0") @Min(0) @Max(10_000) int page) {
        return visits.addresses(operator, days, page);
    }

    @GetMapping("/uses")
    UseStats.Uses uses(@RequestParam @Min(1) @Max(MAX_DAYS) int days) {
        return uses.uses(days);
    }

    @GetMapping("/accounts")
    AccountStats.Page accounts(@AuthenticationPrincipal UUID operator,
            @RequestParam(defaultValue = "") @Pattern(regexp = "[0-9a-f-]{0,36}") String number,
            @RequestParam(defaultValue = "0") @Min(0) @Max(10_000) int page) {
        return accounts.page(operator, number, page);
    }
}
