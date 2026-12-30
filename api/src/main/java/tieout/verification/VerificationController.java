package tieout.verification;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.Size;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tieout.Problem;
import tieout.usage.VisitorUsage;
import tieout.verification.Requests.Page;
import tieout.verification.Requests.Request;
import tieout.verification.Requests.Saved;
import tieout.verification.Requests.Status;
import tieout.visit.Uses;
import tieout.visit.Uses.Use;

@RestController
class VerificationController {

    private final VerificationService service;
    private final Requests requests;
    private final VisitorUsage usage;
    private final Uses uses;

    VerificationController(VerificationService service, Requests requests, VisitorUsage usage,
            Uses uses) {
        this.service = service;
        this.requests = requests;
        this.usage = usage;
        this.uses = uses;
    }

    record Created(UUID id) {
    }

    record Batch(@NotEmpty @Size(max = 50) List<@Valid Target> targets) {
    }

    @PostMapping("/api/verifications")
    @ResponseStatus(HttpStatus.ACCEPTED)
    Created request(@AuthenticationPrincipal UUID account, @Valid @RequestBody Target target,
            HttpServletRequest request, HttpServletResponse response) {
        UUID id = account == null
                ? service.requestAsVisitor(target, () -> usage.take(request, response))
                : service.request(account, target);
        uses.verified(request, account, Use.VERIFY, 1, target.wantsModel());
        return new Created(id);
    }

    /** 여러 건을 한 번에 넣는다. 회사를 찾지 못한 줄도 까닭과 함께 목록에 남는다. */
    @PostMapping("/api/verifications/batch")
    @ResponseStatus(HttpStatus.ACCEPTED)
    void requestAll(@AuthenticationPrincipal UUID account, @Valid @RequestBody Batch batch,
            HttpServletRequest request) {
        service.requestAll(account, batch.targets());
        uses.verified(request, account, Use.BATCH, batch.targets().size(),
                batch.targets().stream().anyMatch(Target::wantsModel));
    }

    /** 내가 요청한 검증. 새것부터. */
    @GetMapping("/api/verifications")
    Page list(@AuthenticationPrincipal UUID account, @RequestParam(defaultValue = "") @Size(max = 100) String q,
            @RequestParam(required = false) Status status,
            @RequestParam(defaultValue = "0") @Min(0) @Max(10_000) int page) {
        return requests.list(account, q, status, page);
    }

    /** 공시는 공개 자료라 주소(추측할 수 없는 UUID)를 아는 사람은 로그인 없이 본다. */
    @GetMapping("/api/verifications/{id}")
    Request find(@PathVariable UUID id) {
        return requests.find(id).orElseThrow(VerificationController::notFound);
    }

    @GetMapping(value = "/api/verifications/{id}/result", produces = MediaType.APPLICATION_JSON_VALUE)
    String result(@PathVariable UUID id) {
        return requests.result(id).orElseThrow(VerificationController::notFound);
    }

    /** 저장된 결과 가운데 가장 새것. 공시 하나를 바로 여는 주소이고, 검증을 새로 시키지는 않는다. */
    @GetMapping("/api/filings/{rceptNo:\\d{14}}")
    Saved saved(@PathVariable String rceptNo) {
        return requests.saved(rceptNo).orElseThrow(VerificationController::notFound);
    }

    @GetMapping(value = "/api/filings/{rceptNo:\\d{14}}/result", produces = MediaType.APPLICATION_JSON_VALUE)
    String savedResult(@PathVariable String rceptNo) {
        return requests.savedResult(rceptNo).orElseThrow(VerificationController::notFound);
    }

    /** 일치와 검증 불가를 한 건씩 적은 목록. 저장한 gzip을 그대로 보내고 브라우저가 푼다. */
    @GetMapping("/api/verifications/{id}/details")
    ResponseEntity<byte[]> details(@PathVariable UUID id) {
        return packed(requests.details(id));
    }

    @GetMapping("/api/filings/{rceptNo:\\d{14}}/details")
    ResponseEntity<byte[]> savedDetails(@PathVariable String rceptNo) {
        return packed(requests.savedDetails(rceptNo));
    }

    private static ResponseEntity<byte[]> packed(Optional<byte[]> details) {
        return ResponseEntity.ok()
                .contentType(MediaType.APPLICATION_JSON)
                .header(HttpHeaders.CONTENT_ENCODING, "gzip")
                .body(details.orElseThrow(VerificationController::notFound));
    }

    private static Problem notFound() {
        return new Problem(HttpStatus.NOT_FOUND, "검증 결과를 찾을 수 없습니다.");
    }
}
