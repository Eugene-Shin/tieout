package tieout.verification;

import java.util.List;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tieout.Limits;
import tieout.Problem;
import tieout.company.Companies;
import tieout.company.Companies.Company;
import tieout.usage.AccountUsage;
import tieout.usage.ModelBudget;
import tieout.usage.Usage;

@Service
class VerificationService {

    private final Requests requests;
    private final Companies companies;
    private final AccountUsage usage;
    private final ModelBudget budget;
    private final Limits limits;

    VerificationService(Requests requests, Companies companies, AccountUsage usage, ModelBudget budget,
            Limits limits) {
        this.requests = requests;
        this.companies = companies;
        this.usage = usage;
        this.budget = budget;
        this.limits = limits;
    }

    /** take는 하루 한도에서 하나를 쓴다. 받을 수 없는 요청은 세지 않으려고 마지막에 부른다. */
    UUID requestAsVisitor(Target target, Runnable take) {
        if (target.wantsModel()) {
            throw new Problem(HttpStatus.UNAUTHORIZED, "AI 분석은 로그인하면 이용할 수 있습니다.");
        }
        checkCapacity(1);
        Company company = company(target);
        take.run();
        return requests.add(null, target, company);
    }

    @Transactional
    UUID request(UUID account, Target target) {
        checkCapacity(1);
        usage.lock(account);
        checkUsage(account, 1);
        return add(account, target, company(target));
    }

    @Transactional
    void requestAll(UUID account, List<Target> targets) {
        checkCapacity(targets.size());
        usage.lock(account);
        checkUsage(account, targets.size());
        for (Target target : targets) {
            try {
                add(account, target, company(target));
            } catch (Problem problem) {
                requests.addFailed(account, target, problem.getBody().getDetail());
            }
        }
    }

    private UUID add(UUID account, Target target, Company company) {
        // 넣기 전에 봐야 이 요청이 스스로를 세지 않는다.
        String refusal = target.wantsModel() ? modelRefusal(account) : null;
        UUID id = requests.add(account, target, company);
        if (refusal != null) {
            requests.refuseModel(id, refusal);
        }
        return id;
    }

    /** AI 분석을 맡길 수 없는 까닭. 맡길 수 있으면 null. */
    private String modelRefusal(UUID account) {
        if (!budget.isOpen()) {
            return "지금은 AI 분석을 이용할 수 없습니다. 코드로 검증한 결과만 보여 드립니다.";
        }
        Usage left = usage.model(account);
        return left.left() > 0 ? null
                : "오늘 이용할 수 있는 AI 분석 " + left.limit() + "건을 모두 썼습니다. 코드로 검증한 결과만 보여 드립니다.";
    }

    private void checkCapacity(int adding) {
        if (requests.countToday() + adding > limits.totalDaily()) {
            throw new Problem(HttpStatus.SERVICE_UNAVAILABLE,
                    "오늘 받을 수 있는 검증이 모두 찼습니다. 내일 다시 이용해 주세요.");
        }
        if (requests.queued() + adding > limits.maxQueued()) {
            throw new Problem(HttpStatus.SERVICE_UNAVAILABLE,
                    "지금 기다리는 검증이 많습니다. 잠시 뒤 다시 시도해 주세요.");
        }
    }

    private void checkUsage(UUID account, int adding) {
        Usage left = usage.code(account);
        if (left.left() < adding) {
            throw new Problem(HttpStatus.TOO_MANY_REQUESTS, left.left() == 0
                    ? "오늘 검증할 수 있는 " + left.limit() + "건을 모두 썼습니다. 내일 다시 이용해 주세요."
                    : "오늘은 " + left.left() + "건까지 더 검증할 수 있습니다.");
        }
    }

    /** 접수번호로 찾을 때는 null. */
    private Company company(Target target) {
        if (target.rceptNo() != null) {
            return null;
        }
        List<Company> found = target.corpCode() == null
                ? companies.named(target.company())
                : companies.coded(target.corpCode());
        return switch (found.size()) {
            case 0 -> throw new Problem(HttpStatus.UNPROCESSABLE_CONTENT,
                    "상장사 목록에서 회사를 찾을 수 없습니다. 회사명을 확인하거나 접수번호로 조회해 주세요.");
            case 1 -> found.getFirst();
            default -> throw new Problem(HttpStatus.UNPROCESSABLE_CONTENT,
                    "이름이 같은 회사가 여러 곳입니다. 목록에서 고르거나 접수번호로 조회해 주세요.");
        };
    }
}
