package tieout.account;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.session.FindByIndexNameSessionRepository;
import org.springframework.session.Session;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tieout.Limits;
import tieout.Problem;
import tieout.ReportType;
import tieout.account.Accounts.Login;
import tieout.admin.Operators;
import tieout.connect.Connections;
import tieout.upload.Asker;
import tieout.upload.Drafts;
import tieout.usage.AccountUsage;
import tieout.usage.ModelBudget;
import tieout.usage.Usage;
import tieout.usage.VisitorUsage;
import tieout.visit.Uses;
import tieout.visit.Uses.Use;

@RestController
class AccountController {

    private final Accounts accounts;
    private final LoginSettings settings;
    private final LoginHandler handler;
    private final Unlinker unlinker;
    private final VisitorUsage visitors;
    private final AccountUsage usage;
    private final ModelBudget budget;
    private final Limits limits;
    private final boolean draftAnalysis;
    private final boolean appsOpen;
    private final String location;
    private final Connections connections;
    private final Drafts drafts;
    private final Asker asker;
    private final Consents consents;
    private final Notices notices;
    private final Operators operators;
    private final Uses uses;
    private final FindByIndexNameSessionRepository<? extends Session> sessions;

    AccountController(Accounts accounts, LoginSettings settings, LoginHandler handler, Unlinker unlinker,
            VisitorUsage visitors, AccountUsage usage, ModelBudget budget, Limits limits,
            @Value("${tieout.draft-analysis}") boolean draftAnalysis,
            @Value("${tieout.apps}") boolean appsOpen, @Value("${tieout.server-location}") String location,
            Connections connections, Drafts drafts, Asker asker, Consents consents,
            Notices notices, Operators operators, Uses uses,
            FindByIndexNameSessionRepository<? extends Session> sessions) {
        this.accounts = accounts;
        this.settings = settings;
        this.handler = handler;
        this.unlinker = unlinker;
        this.visitors = visitors;
        this.usage = usage;
        this.budget = budget;
        this.limits = limits;
        this.draftAnalysis = draftAnalysis;
        this.appsOpen = appsOpen;
        this.location = location.isBlank() ? null : location;
        this.connections = connections;
        this.drafts = drafts;
        this.asker = asker;
        this.consents = consents;
        this.notices = notices;
        this.operators = operators;
        this.uses = uses;
        this.sessions = sessions;
    }

    /**
     * 화면이 처음 열릴 때 묻는 것.
     *
     * @param account 계정 번호의 앞부분. 로그인하지 않았으면 null
     * @param operator 운영 화면을 쓸 수 있는지
     * @param logins 계정에 연결된 로그인. 로그인하지 않았으면 null
     * @param providers 쓸 수 있는 로그인 서비스
     * @param pending 새 계정을 만들지 연결할지 아직 고르지 않은 로그인
     * @param modelReady 지금 AI 분석을 받을 수 있는지
     * @param modelProvider AI 분석을 하면 공시 내용을 받는 외부 회사. 없으면 null
     * @param draftAnalysis 공시 전 파일도 동의하면 AI로 분석하는지
     * @param serverLocation 올린 파일이 전송되는 서버가 있는 곳. 적지 않았으면 null
     * @param appsOpen AI 앱을 계정에 연결할 수 있는지
     * @param notices 화면 위에 띄울 알림
     * @param reports 지금 받는 보고서
     * @param code 오늘 남은 검증
     * @param model 오늘 남은 AI 분석. 로그인하지 않았으면 null
     */
    record SessionView(String account, boolean operator, List<Login> logins, List<Provider> providers,
            Provider pending, boolean modelReady, String modelProvider, boolean draftAnalysis, boolean appsOpen,
            String serverLocation, List<Notices.Notice> notices, Set<ReportType> reports, Usage code, Usage model) {
    }

    /** 로그인 서비스에 연결 해제를 알리지 못한 것들. */
    record Unlinked(List<Provider> failed) {
    }

    @GetMapping("/api/session")
    SessionView session(@AuthenticationPrincipal UUID account, HttpServletRequest request) {
        Provider pending = LoginAttempt.pending(request).map(Identity::provider).orElse(null);
        String provider = limits.model().provider().isBlank() ? null : limits.model().provider();
        List<Notices.Notice> shown = notices.shown(account);
        return account == null
                ? new SessionView(null, false, null, settings.providers(), pending, budget.isOpen(), provider,
                        draftAnalysis, appsOpen, location, shown, limits.reports(),
                        visitors.of(request), null)
                : new SessionView(Operators.number(account), operators.has(account), accounts.logins(account),
                        settings.providers(), null, budget.isOpen(), provider,
                        draftAnalysis, appsOpen, location, shown, limits.reports(),
                        usage.code(account), usage.model(account));
    }

    /** 처음 보는 로그인으로 새 계정을 만든다. terms는 동의한 이용약관의 버전. */
    @PostMapping("/api/account")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void create(@RequestParam(required = false) String terms, HttpServletRequest request,
            HttpServletResponse response) {
        consents.check(Consents.Kind.TERMS, terms);
        Identity identity = LoginAttempt.pending(request).orElseThrow(() -> new Problem(HttpStatus.CONFLICT,
                "로그인한 지 오래되어 계정을 만들지 못했습니다. 다시 로그인해 주세요."));
        Optional<UUID> made = accounts.create(identity);
        made.ifPresent(account -> uses.add(account, Use.SIGN_UP, 1));
        UUID account = made.or(() -> accounts.find(identity)).orElseThrow();
        LoginAttempt.clearPending(request);
        request.changeSessionId();
        handler.signIn(request, response, account);
    }

    @DeleteMapping("/api/account")
    Unlinked delete(@AuthenticationPrincipal UUID account) {
        List<Accounts.Removed> removed = accounts.delete(account);
        drafts.removeAll(account);
        asker.forgetAll(account);
        sessions.findByPrincipalName(account.toString()).keySet().forEach(sessions::deleteById);
        return new Unlinked(unlinker.unlink(removed));
    }

    @DeleteMapping("/api/account/logins/{provider}")
    Unlinked disconnect(@AuthenticationPrincipal UUID account, @PathVariable Provider provider,
            HttpServletRequest request) {
        Accounts.Removed removed = accounts.disconnect(account, provider)
                .orElseThrow(() -> new Problem(HttpStatus.CONFLICT,
                        "하나 남은 로그인은 해제할 수 없습니다. 다른 로그인을 먼저 연결해 주세요."));
        // 빼앗긴 로그인을 해제하는 것일 수 있으니 그 로그인으로 들어온 다른 브라우저와 연결한 앱도 끊는다.
        // 브라우저가 남아 있으면 앱을 다시 연결할 수 있어 먼저 내보낸다.
        String mine = request.getSession().getId();
        sessions.findByPrincipalName(account.toString()).keySet().stream()
                .filter(id -> !id.equals(mine)).forEach(sessions::deleteById);
        connections.removeAll(account);
        drafts.removeAll(account);
        return new Unlinked(unlinker.unlink(List.of(removed)));
    }
}
