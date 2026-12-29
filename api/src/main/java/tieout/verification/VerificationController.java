package tieout.verification;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.Valid;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tieout.Problem;
import tieout.usage.AddressUsage;
import tieout.verification.Requests.Request;

@RestController
class VerificationController {

    private final VerificationService service;
    private final Requests requests;
    private final AddressUsage usage;

    VerificationController(VerificationService service, Requests requests, AddressUsage usage) {
        this.service = service;
        this.requests = requests;
        this.usage = usage;
    }

    record Created(UUID id) {
    }

    @PostMapping("/api/verifications")
    @ResponseStatus(HttpStatus.ACCEPTED)
    Created request(@Valid @RequestBody Target target, HttpServletRequest http) {
        return new Created(service.request(target, () -> usage.take(http.getRemoteAddr())));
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

    private static Problem notFound() {
        return new Problem(HttpStatus.NOT_FOUND, "검증 결과를 찾을 수 없습니다.");
    }
}
