package tieout.verification;

import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tieout.Limits;
import tieout.Problem;
import tieout.ReportType;
import tieout.company.Companies;
import tieout.company.Companies.Company;
import tieout.company.Companies.Match;
import tieout.usage.AccountUsage;
import tieout.usage.ModelBudget;
import tieout.usage.Usage;
import tieout.visit.Uses;
import tieout.visit.Uses.Use;

@Service
public class VerificationService {

    private final Requests requests;
    private final Companies companies;
    private final AccountUsage usage;
    private final ModelBudget budget;
    private final Limits limits;
    private final Uses uses;

    VerificationService(Requests requests, Companies companies, AccountUsage usage, ModelBudget budget,
            Limits limits, Uses uses) {
        this.requests = requests;
        this.companies = companies;
        this.usage = usage;
        this.budget = budget;
        this.limits = limits;
        this.uses = uses;
    }

    /** take는 하루 한도에서 하나를 쓴다. 받을 수 없는 요청은 세지 않으려고 마지막에 부른다. */
    UUID requestAsVisitor(Target target, Runnable take) {
        if (target.wantsModel()) {
            throw new Problem(HttpStatus.UNAUTHORIZED, "AI 분석은 로그인하면 이용할 수 있습니다.");
        }
        checkCapacity(1);
        Company company = company(target);
        take.run();
        return requests.add(null, target, company, 0);
    }

    @Transactional
    public UUID request(UUID account, Target target) {
        checkCapacity(1);
        usage.lock(account);
        usage.check(account, 1);
        return add(account, target, company(target), 0);
    }

    /** 이름을 다르게 적었어도 같은 공시를 가리키는 줄은 한 번만 넣는다. */
    @Transactional
    void requestAll(UUID account, List<Target> targets) {
        checkCapacity(targets.size());
        usage.lock(account);
        usage.check(account, targets.size());
        Set<List<Object>> added = new HashSet<>();
        for (int line = 0; line < targets.size(); line++) {
            Target target = targets.get(line);
            try {
                Company company = company(target);
                if (added.add(company == null ? List.of(target.rceptNo())
                        : List.of(company.corpCode(), target.year(), target.report()))) {
                    add(account, target, company, line);
                }
            } catch (Problem problem) {
                requests.addFailed(account, target, problem.getBody().getDetail(), line);
            }
        }
    }

    private UUID add(UUID account, Target target, Company company, int line) {
        // 넣기 전에 봐야 이 요청이 스스로를 세지 않는다.
        String refusal = target.wantsModel() ? modelRefusal(account) : null;
        UUID id = requests.add(account, target, company, line);
        if (refusal != null) {
            requests.refuseModel(id, refusal);
        }
        return id;
    }

    /** AI 분석을 맡길 수 없는 까닭. 맡길 수 있으면 null. */
    private String modelRefusal(UUID account) {
        if (!budget.isOpenForNext()) {
            return "지금은 AI 분석을 이용할 수 없습니다. 현재는 규칙과 계산으로 검증한 결과만 표시됩니다.";
        }
        Usage left = usage.model(account);
        if (left.left() > 0) {
            return null;
        }
        // 검증은 받으므로 거절한 요청(LimitWatch)에는 들어가지 않는다.
        uses.add(account, Use.LIMIT, 1);
        return "오늘 이용할 수 있는 AI 분석 " + left.limit() + "건을 모두 썼습니다. 현재는 규칙과 계산으로 검증한 결과만 표시됩니다.";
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

    /** 접수번호로 찾을 때는 null. */
    private Company company(Target target) {
        if (target.rceptNo() != null) {
            return null;
        }
        if (!limits.reports().contains(target.report())) {
            throw new Problem(HttpStatus.UNPROCESSABLE_CONTENT, "지금은 "
                    + String.join(", ", limits.reports().stream().sorted().map(ReportType::title).toList())
                    + "만 검증할 수 있습니다.");
        }
        if (target.corpCode() != null) {
            return companies.coded(target.corpCode()).stream().findFirst()
                    .orElseThrow(() -> unknown(List.of()));
        }
        Match match = companies.match(target.company());
        if (match.company() == null) {
            throw unknown(match.candidates());
        }
        return match.company();
    }

    private static Problem unknown(List<Company> candidates) {
        return new Problem(HttpStatus.UNPROCESSABLE_CONTENT, candidates.isEmpty()
                ? "상장사 목록에서 회사를 찾을 수 없습니다. 회사명을 확인하거나 접수번호로 조회해 주세요."
                : "회사를 하나로 정할 수 없습니다. 다음 가운데 하나를 종목코드로 적어 주세요: "
                        + candidates.stream().map(Company::toString).collect(Collectors.joining(", ")));
    }
}
