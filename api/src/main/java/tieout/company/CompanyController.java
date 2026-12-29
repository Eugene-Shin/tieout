package tieout.company;

import jakarta.validation.constraints.Size;
import java.util.List;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import tieout.company.Companies.Company;

@RestController
class CompanyController {

    private final Companies companies;

    CompanyController(Companies companies) {
        this.companies = companies;
    }

    @GetMapping("/api/companies")
    List<Company> search(@RequestParam @Size(max = 100) String q) {
        return companies.search(q);
    }
}
