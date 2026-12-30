package tieout.company;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.Size;
import java.util.List;
import java.util.UUID;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import tieout.company.Companies.Company;
import tieout.company.Companies.Match;

@RestController
class CompanyController {

    private final Companies companies;
    private final CheckLimit limit;

    CompanyController(Companies companies, CheckLimit limit) {
        this.companies = companies;
        this.limit = limit;
    }

    record Asked(@NotEmpty @Size(max = 50) List<@NotBlank @Size(max = 100) String> names) {
    }

    @GetMapping("/api/companies")
    List<Company> search(@RequestParam @Size(max = 100) String q) {
        return companies.search(q);
    }

    /** 여러 건을 등록하기 전에 줄마다 어느 회사인지 알려 준다. 적은 순서대로 답하고, 아무것도 저장하지 않는다. */
    @PostMapping("/api/companies/check")
    List<Match> check(@AuthenticationPrincipal UUID account, @Valid @RequestBody Asked asked) {
        limit.take(account);
        return asked.names().stream().map(companies::match).toList();
    }
}
