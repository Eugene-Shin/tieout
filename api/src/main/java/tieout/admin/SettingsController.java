package tieout.admin;

import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tieout.admin.OperatorLog.Action;
import tieout.usage.ModelBudget;
import tieout.usage.ModelSettings;

/** AI 분석을 켜고 끄고 하루 한도를 바꾼다. */
@RestController
@RequestMapping("/api/admin/settings")
class SettingsController {

    private static final int MOST = 10_000;

    private final ModelSettings settings;
    private final ModelBudget budget;
    private final OperatorLog log;

    SettingsController(ModelSettings settings, ModelBudget budget, OperatorLog log) {
        this.settings = settings;
        this.budget = budget;
        this.log = log;
    }

    /** @param withinSpending 서버에 정한 이번 달 지출 한도 안인지. 넘었으면 켜도 받지 않는다 */
    record Shown(boolean modelOpen, Integer modelDaily, Integer accountModelDaily, int defaultModelDaily,
            int defaultAccountModelDaily, int usedToday, boolean withinSpending) {
    }

    record Change(@NotNull Boolean modelOpen, @Min(0) @Max(MOST) Integer modelDaily,
            @Min(0) @Max(MOST) Integer accountModelDaily) {
    }

    @GetMapping
    Shown shown() {
        ModelSettings.Given given = settings.given();
        return new Shown(given.modelOpen(), given.modelDaily(), given.accountModelDaily(), settings.defaultDaily(),
                settings.defaultAccountDaily(), budget.countToday(), budget.isWithinSpending());
    }

    @PostMapping
    @ResponseStatus(HttpStatus.NO_CONTENT)
    @Transactional
    void change(@AuthenticationPrincipal UUID operator, @Valid @RequestBody Change change) {
        settings.save(new ModelSettings.Given(change.modelOpen(), change.modelDaily(), change.accountModelDaily()));
        log.add(operator, Action.SETTINGS_CHANGED, null, "AI 분석 " + (change.modelOpen() ? "켬" : "끔")
                + ", 하루 " + said(change.modelDaily()) + ", 계정마다 " + said(change.accountModelDaily()));
    }

    private static String said(Integer limit) {
        return limit == null ? "기본값" : limit + "건";
    }
}
