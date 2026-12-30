package tieout.upload;

import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.security.DigestInputStream;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.List;
import java.util.UUID;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;
import tieout.Problem;
import tieout.account.Consents;
import tieout.usage.AccountUsage;
import tieout.usage.ModelBudget;
import tieout.visit.Uses;
import tieout.visit.Uses.Use;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/**
 * 공시 전 파일의 AI 분석. 이용자가 그 파일을 보내는 데 동의했을 때만 한다.
 *
 * <p>파일은 보관하지 않는다. 브라우저가 파일을 보내면 읽기 서버({@link Reader})가 질문만 뽑고 지운다. 질문은
 * 모델을 부르는 서버({@link Asker})의 메모리에만 있다. 답이 모이면 브라우저가 파일을 다시 보내 결과를 만든다. 화면이
 * 닫혀도 묻는 일은 계속되고, 같은 계정이 같은 파일을 다시 보내면 이어진다.
 */
@RestController
class AnalysisController {

    private final Reader reader;
    private final Asker asker;
    private final AccountUsage accounts;
    private final ModelBudget budget;
    private final Consents consents;
    private final Uses uses;
    private final JsonMapper json;
    private final boolean isOpen;

    AnalysisController(Reader reader, Asker asker, AccountUsage accounts, ModelBudget budget,
            Consents consents, Uses uses, JsonMapper json, @Value("${tieout.draft-analysis}") boolean isOpen) {
        this.reader = reader;
        this.asker = asker;
        this.accounts = accounts;
        this.budget = budget;
        this.consents = consents;
        this.uses = uses;
        this.json = json;
        this.isOpen = isOpen;
    }

    /** 맡긴 분석이 없으면 analysis가 null이다. */
    record Current(JsonNode analysis) {
    }

    /**
     * 물을 것이 남았으면 {"id"}, 끝났으면 {"result"}로 답한다. 이미 맡긴 파일이면 새로 세지 않고 이어서 한다.
     * consent는 동의한 문구의 버전이다. 결과를 받은 화면이 DELETE를 부를 때까지 답을 두어, 결과를 보내다 끊겨도 다시 받을 수 있다.
     */
    @PostMapping(value = "/api/analyses", produces = MediaType.APPLICATION_JSON_VALUE)
    String analyze(@AuthenticationPrincipal UUID account, @RequestParam("file") List<MultipartFile> files,
            @RequestParam(required = false) String consent, HttpServletRequest request) {
        checkOpen();
        consents.check(Consents.Kind.FILE_ANALYSIS, consent);
        UploadController.check(files);
        String file = digest(files);
        JsonNode current = asker.current(account).orElse(null);
        if (current == null) {
            String begun = begin(account, files, file);
            uses.analyzed(request, account, Use.FILE_AI, 1);
            return begun;
        }
        if (!isSame(current, file)) {
            throw new Problem(HttpStatus.CONFLICT, "다른 파일을 AI로 분석하고 있습니다. 그만둔 뒤에 다시 시도해 주세요.");
        }
        UUID id = UUID.fromString(current.get("id").asString());
        if (!"ANSWERED".equals(current.get("state").asString())) {
            return started(id);
        }
        JsonNode read = reader.analyze(files, asker.answers(account, id), () -> { });
        return read.has("questions") ? started(asker.ask(account, id, file, read.get("questions"))) : read.toString();
    }

    private String begin(UUID account, List<MultipartFile> files, String file) {
        if (!budget.isOpen()) {
            throw new Problem(HttpStatus.SERVICE_UNAVAILABLE, "지금은 AI 분석을 받지 않습니다.");
        }
        Runnable giveBack = accounts.takeModel(account);
        JsonNode read = reader.analyze(files, "{}", giveBack);
        if (!read.has("questions")) {
            // AI를 쓰지 않았으니 코드 검증으로 센다.
            giveBack.run();
            accounts.take(account);
            return read.toString();
        }
        consents.record(account, Consents.Kind.FILE_ANALYSIS);
        try {
            UUID id = asker.ask(account, null, file, read.get("questions"));
            if (!accounts.exists(account)) {
                // 파일을 읽는 사이에 다른 창에서 계정을 지웠다.
                asker.forget(account, id);
            }
            return started(id);
        } catch (Problem problem) {
            // 읽는 사이에 또 보낸 것은 돌려주지 않는다. 돌려주면 파일을 끝없이 읽게 할 수 있다.
            if (problem.getStatusCode() != HttpStatus.CONFLICT) {
                giveBack.run();
                throw problem;
            }
            JsonNode mine = asker.current(account).filter(found -> isSame(found, file)).orElseThrow(() -> problem);
            return started(UUID.fromString(mine.get("id").asString()));
        }
    }

    private String started(UUID id) {
        return json.createObjectNode().put("id", id.toString()).toString();
    }

    private static boolean isSame(JsonNode analysis, String file) {
        return file.equals(analysis.get("file").asString());
    }

    /** 고른 순서와 상관없이 같은 파일들이면 같은 값. 화면(web/src/lib/useFileAnalysis.ts)도 똑같이 구한다. */
    private static String digest(List<MultipartFile> files) {
        String each = files.stream().map(file -> {
            MessageDigest sha = sha256();
            try (InputStream in = new DigestInputStream(file.getInputStream(), sha)) {
                in.transferTo(OutputStream.nullOutputStream());
            } catch (IOException e) {
                throw new UncheckedIOException(e);
            }
            return HexFormat.of().formatHex(sha.digest());
        }).sorted().collect(Collectors.joining(","));
        return HexFormat.of().formatHex(sha256().digest(each.getBytes(StandardCharsets.US_ASCII)));
    }

    private static MessageDigest sha256() {
        try {
            return MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    @GetMapping("/api/analyses")
    Current current(@AuthenticationPrincipal UUID account) {
        checkOpen();
        return new Current(asker.current(account).orElse(null));
    }

    @GetMapping("/api/analyses/{id}")
    JsonNode status(@AuthenticationPrincipal UUID account, @PathVariable UUID id) {
        checkOpen();
        return asker.status(account, id);
    }

    /** 끝내지 못한 분석을 멈춘 곳부터 다시 한다. */
    @PostMapping("/api/analyses/{id}/again")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void again(@AuthenticationPrincipal UUID account, @PathVariable UUID id) {
        checkOpen();
        asker.again(account, id);
    }

    /** 결과를 받았거나 그만두었다. 남은 질문을 보내지 않고 지운다. */
    @DeleteMapping("/api/analyses/{id}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void forget(@AuthenticationPrincipal UUID account, @PathVariable UUID id) {
        checkOpen();
        asker.forget(account, id);
    }

    private void checkOpen() {
        if (!isOpen) {
            throw new Problem(HttpStatus.NOT_FOUND, "공시 전 파일의 AI 분석을 열지 않았습니다.");
        }
    }
}
