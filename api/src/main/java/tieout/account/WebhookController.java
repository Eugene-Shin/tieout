package tieout.account;

import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tieout.account.Accounts.Unlink;
import tieout.upload.Asker;

/**
 * 이용자가 로그인 서비스에서 연결을 끊었다는 알림을 받는다. 로그인이 아니라 알림의 서명으로 확인한다. 모르는 이용자이거나
 * 이미 정리했어도 받았다고 답한다.
 */
@RestController
class WebhookController {

    private static final Logger LOG = LoggerFactory.getLogger(WebhookController.class);

    private final KakaoEvents kakao;
    private final NaverEvents naver;
    private final Exits exits;
    private final Asker asker;

    WebhookController(KakaoEvents kakao, NaverEvents naver, Exits exits, Asker asker) {
        this.kakao = kakao;
        this.naver = naver;
        this.exits = exits;
        this.asker = asker;
    }

    @PostMapping("/api/webhooks/kakao")
    ResponseEntity<Map<String, String>> kakao(@RequestBody(required = false) String token) {
        try {
            kakao.read(token).ifPresent(this::leave);
            return ResponseEntity.accepted().build();
        } catch (KakaoEvents.Refused refused) {
            LOG.warn("카카오 알림을 거절함: {}", refused.getMessage());
            return ResponseEntity.badRequest()
                    .body(Map.of("err", refused.getMessage(), "description", "The token could not be verified."));
        }
    }

    @PostMapping("/api/webhooks/naver")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void naver(@RequestParam String clientId, @RequestParam String encryptUniqueId, @RequestParam String timestamp,
            @RequestParam String signature) {
        leave(naver.read(clientId, encryptUniqueId, timestamp, signature));
    }

    private void leave(Unlink unlink) {
        Optional<UUID> account = exits.unlinked(unlink);
        LOG.info("{} 연결 해제 알림: {}", unlink.provider(), account.isPresent() ? "정리함" : "정리할 로그인이 없음");
        // 다른 서버에 묻는 일이라 오래 걸릴 수 있다. 답이 3초를 넘으면 카카오가 실패로 본다.
        account.ifPresent(left -> Thread.startVirtualThread(() -> asker.forgetAll(left)));
    }
}
