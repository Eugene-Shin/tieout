package tieout.account;

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.time.DateTimeException;
import java.time.Instant;
import java.util.Base64;
import javax.crypto.Cipher;
import javax.crypto.Mac;
import javax.crypto.spec.IvParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import tieout.Problem;
import tieout.account.Accounts.Unlink;
import tieout.account.LoginSettings.Client;

/**
 * 네이버 로그인의 연결 끊기 알림을 확인한다. 키와 암호 방식은 네이버가 정한 것이다.
 * developers.naver.com/docs/login/devguide 4.4.
 */
@Component
class NaverEvents {

    private static final Logger LOG = LoggerFactory.getLogger(NaverEvents.class);
    private static final int IV_BYTES = 16;

    private final Client client;

    NaverEvents(LoginSettings settings) {
        client = settings.clients().get(Provider.NAVER);
    }

    Unlink read(String clientId, String encryptUniqueId, String timestamp, String signature) {
        if (client == null) {
            throw new Problem(HttpStatus.NOT_FOUND, "네이버 로그인을 쓰지 않습니다.");
        }
        try {
            byte[] key = MessageDigest.getInstance("MD5")
                    .digest(client.clientSecret().getBytes(StandardCharsets.UTF_8));
            // 서명이 맞기 전에는 암호를 풀지 않는다.
            String expected = sign(key, "clientId=" + clientId + "&encryptUniqueId=" + encryptUniqueId
                    + "&timestamp=" + timestamp);
            if (!client.clientId().equals(clientId) || !MessageDigest.isEqual(
                    expected.getBytes(StandardCharsets.UTF_8), signature.getBytes(StandardCharsets.UTF_8))) {
                throw refused();
            }
            return new Unlink(Provider.NAVER, decrypt(key, encryptUniqueId),
                    Instant.ofEpochSecond(Long.parseLong(timestamp)));
        } catch (GeneralSecurityException | IllegalArgumentException | DateTimeException e) {
            throw refused();
        }
    }

    private static Problem refused() {
        LOG.warn("네이버 알림을 거절함");
        return new Problem(HttpStatus.BAD_REQUEST, "확인할 수 없는 알림입니다.");
    }

    private static String sign(byte[] key, String text) throws GeneralSecurityException {
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(key, "HmacSHA256"));
        return Base64.getUrlEncoder().withoutPadding()
                .encodeToString(mac.doFinal(text.getBytes(StandardCharsets.UTF_8)));
    }

    private static String decrypt(byte[] key, String text) throws GeneralSecurityException {
        byte[] bytes = Base64.getUrlDecoder().decode(text);
        Cipher cipher = Cipher.getInstance("AES/CBC/PKCS5Padding");
        cipher.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"), new IvParameterSpec(bytes, 0, IV_BYTES));
        return new String(cipher.doFinal(bytes, IV_BYTES, bytes.length - IV_BYTES), StandardCharsets.UTF_8);
    }
}
