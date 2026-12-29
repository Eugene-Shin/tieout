package tieout.verification;

import java.util.List;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import tieout.Limits;
import tieout.Problem;
import tieout.company.Companies;
import tieout.company.Companies.Company;

@Service
class VerificationService {

    private final Requests requests;
    private final Companies companies;
    private final Limits limits;

    VerificationService(Requests requests, Companies companies, Limits limits) {
        this.requests = requests;
        this.companies = companies;
        this.limits = limits;
    }

    /** take는 요청한 사람의 하루 한도에서 하나를 쓴다. 받을 수 없는 요청은 세지 않으려고 마지막에 부른다. */
    UUID request(Target target, Runnable take) {
        if (requests.countToday() >= limits.totalDaily()) {
            throw new Problem(HttpStatus.SERVICE_UNAVAILABLE,
                    "오늘 받을 수 있는 검증이 모두 찼습니다. 내일 다시 이용해 주세요.");
        }
        if (requests.queued() >= limits.maxQueued()) {
            throw new Problem(HttpStatus.SERVICE_UNAVAILABLE,
                    "지금 기다리는 검증이 많습니다. 잠시 뒤 다시 시도해 주세요.");
        }
        Company company = target.rceptNo() == null ? company(target) : null;
        take.run();
        return requests.add(target, company);
    }

    private Company company(Target target) {
        List<Company> found = target.corpCode() == null
                ? companies.named(target.company())
                : companies.coded(target.corpCode());
        return switch (found.size()) {
            case 0 -> throw new Problem(HttpStatus.UNPROCESSABLE_CONTENT,
                    "상장사 목록에서 회사를 찾지 못했습니다. 회사명을 확인하거나 접수번호로 조회해 주세요.");
            case 1 -> found.getFirst();
            default -> throw new Problem(HttpStatus.UNPROCESSABLE_CONTENT,
                    "이름이 같은 회사가 여러 곳입니다. 목록에서 고르거나 접수번호로 조회해 주세요.");
        };
    }
}
