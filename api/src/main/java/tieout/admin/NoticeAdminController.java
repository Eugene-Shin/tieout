package tieout.admin;

import jakarta.validation.Valid;
import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.time.LocalDate;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

/** 공지와 이용 정지. */
@RestController
@RequestMapping("/api/admin")
class NoticeAdminController {

    private final AdminNotices notices;

    NoticeAdminController(AdminNotices notices) {
        this.notices = notices;
    }

    /** number는 한 계정에만 보일 때의 계정 번호, link는 자세한 내용이 있는 우리 화면. 없으면 null이다. */
    record Post(@NotNull AdminNotices.Kind kind, @Pattern(regexp = "[0-9a-f]{8}") String number,
            @NotBlank @Size(max = 100) String title, @NotBlank @Size(max = 1000) String body,
            @Pattern(regexp = "/[a-z]+(/[a-z0-9-]+)*") String link, @NotNull LocalDate from, @NotNull LocalDate until,
            @NotNull Boolean banner) {

        @AssertTrue
        boolean isRestrictionForOneAccount() {
            return kind != AdminNotices.Kind.RESTRICTION || number != null;
        }
    }

    record Withdrawn(@NotNull Boolean withdrawn) {
    }

    record Banner(@NotNull Boolean banner) {
    }

    record Suspension(@Min(1) @Max(365) int days, @NotBlank @Size(max = 500) String reason) {
    }

    @GetMapping("/notices")
    AdminNotices.Page page(@RequestParam(defaultValue = "0") @Min(0) @Max(10_000) int page) {
        return notices.page(page);
    }

    @PostMapping("/notices")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void post(@AuthenticationPrincipal UUID operator, @Valid @RequestBody Post post) {
        notices.post(operator, post.number(), post.kind(), post.title(), post.body(), post.link(), post.from(),
                post.until(), post.banner());
    }

    /** 내린 공지를 다시 올릴 수도 있다. */
    @PostMapping("/notices/{id}/withdrawn")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void withdraw(@AuthenticationPrincipal UUID operator, @PathVariable long id,
            @Valid @RequestBody Withdrawn given) {
        notices.setWithdrawn(operator, id, given.withdrawn());
    }

    /** 이미 올린 공지를 배너로 띄우거나, 공지사항 화면에만 둔다. */
    @PostMapping("/notices/{id}/banner")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void banner(@AuthenticationPrincipal UUID operator, @PathVariable long id, @Valid @RequestBody Banner given) {
        notices.setBanner(operator, id, given.banner());
    }

    @PostMapping("/accounts/{id}/suspend")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void suspend(@AuthenticationPrincipal UUID operator, @PathVariable UUID id,
            @Valid @RequestBody Suspension suspension) {
        notices.suspend(operator, id, suspension.days(), suspension.reason());
    }

    @PostMapping("/accounts/{id}/unsuspend")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void unsuspend(@AuthenticationPrincipal UUID operator, @PathVariable UUID id) {
        notices.unsuspend(operator, id);
    }
}
