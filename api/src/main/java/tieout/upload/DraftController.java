package tieout.upload;

import jakarta.servlet.http.HttpServletRequest;
import java.net.URI;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;
import tieout.Problem;
import tieout.upload.Drafts.Draft;
import tieout.upload.Drafts.State;
import tieout.usage.AccountUsage;
import tieout.visit.Uses;
import tieout.visit.Uses.Use;

/** 다른 앱이 준 올리기 링크의 화면이 부르는 것. 링크를 부탁한 계정으로 로그인한 사람만 쓴다. */
@RestController
class DraftController {

    private final Drafts drafts;
    private final Reader reader;
    private final AccountUsage accounts;
    private final Uses uses;

    DraftController(Drafts drafts, Reader reader, AccountUsage accounts, Uses uses) {
        this.drafts = drafts;
        this.reader = reader;
        this.accounts = accounts;
        this.uses = uses;
    }

    /**
     * 누가 부탁한 링크인지.
     *
     * @param app 앱의 설명 문서 주소
     * @param appHost 앱의 설명 문서가 있는 곳
     * @param appName 앱이 스스로 적은 이름
     */
    record Asked(String app, String appHost, String appName, Instant expires) {
    }

    @GetMapping("/api/drafts/{id}")
    Asked asked(@AuthenticationPrincipal UUID account, @PathVariable UUID id) {
        Draft draft = drafts.find(account, id).filter(found -> found.state() == State.WAITING)
                .orElseThrow(Drafts::ended);
        return new Asked(draft.app(), URI.create(draft.app()).getHost(), draft.appName(), draft.expires());
    }

    /** 올린 사람에게는 늘 모든 결과를 돌려준다. detailed는 앱에도 그렇게 할지다. */
    @PostMapping(value = "/api/drafts/{id}", produces = MediaType.APPLICATION_JSON_VALUE)
    String verify(@AuthenticationPrincipal UUID account, @PathVariable UUID id,
            @RequestParam("file") List<MultipartFile> files, @RequestParam boolean detailed,
            HttpServletRequest request) {
        UploadController.check(files);
        drafts.start(account, id, detailed);
        boolean ended = false;
        try {
            String result = reader.verify(files, accounts.take(account));
            drafts.finish(id, result);
            ended = true;
            uses.verified(request, account, Use.MCP_FILE, 1, false);
            return result;
        } catch (Problem problem) {
            // 파일을 잘못 골랐거나 자리가 없었으면 같은 링크로 다시 올릴 수 있다.
            if (problem.getStatusCode().isSameCodeAs(HttpStatus.UNPROCESSABLE_CONTENT)) {
                drafts.fail(id, problem.getBody().getDetail());
                ended = true;
            }
            throw problem;
        } finally {
            if (!ended) {
                drafts.release(id);
            }
        }
    }
}
