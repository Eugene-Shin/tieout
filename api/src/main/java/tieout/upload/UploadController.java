package tieout.upload;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.util.List;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;
import tieout.Problem;
import tieout.usage.AccountUsage;
import tieout.usage.VisitorUsage;
import tieout.visit.Uses;
import tieout.visit.Uses.Use;

/**
 * 공시 전 파일의 검증. 파일은 메모리로만 지나가고, 파일도 결과도 저장하지 않으며 이름도 로그에 남기지 않는다.
 * 여는 일은 네트워크와 키가 없는 다른 컨테이너가 한다(worker/service/upload.py).
 */
@RestController
class UploadController {

    /** XBRL, 사업보고서, 감사보고서, 연결감사보고서. 모두 합한 크기는 application.yaml이 묶는다. */
    private static final int MAX_FILES = 4;

    private final Reader reader;
    private final VisitorUsage visitors;
    private final AccountUsage accounts;
    private final Uses uses;

    UploadController(Reader reader, VisitorUsage visitors, AccountUsage accounts, Uses uses) {
        this.reader = reader;
        this.visitors = visitors;
        this.accounts = accounts;
        this.uses = uses;
    }

    @PostMapping(value = "/api/uploads", produces = MediaType.APPLICATION_JSON_VALUE)
    String verify(@AuthenticationPrincipal UUID account, @RequestParam("file") List<MultipartFile> files,
            HttpServletRequest request, HttpServletResponse response) {
        check(files);
        Runnable giveBack = account == null ? visitors.take(request, response) : accounts.take(account);
        // 미공개 정보라 브라우저와 중간 서버에도 남기지 않는다(Spring Security가 no-store를 붙인다).
        String result = reader.verify(files, giveBack);
        uses.verified(request, account, Use.FILE, 1, false);
        return result;
    }

    static void check(List<MultipartFile> files) {
        if (files.size() > MAX_FILES || files.stream().anyMatch(MultipartFile::isEmpty)) {
            throw new Problem(HttpStatus.BAD_REQUEST, "파일은 네 개까지 올릴 수 있습니다. 빈 파일은 검증할 수 없습니다.");
        }
    }
}
