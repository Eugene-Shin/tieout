package tieout.account;

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.util.Base64;
import javax.crypto.Mac;
import javax.crypto.SecretKey;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.security.crypto.encrypt.AesGcmBytesEncryptor;
import org.springframework.security.crypto.encrypt.BytesEncryptor;
import org.springframework.security.crypto.keygen.KeyGenerators;
import org.springframework.stereotype.Component;
import org.springframework.util.StringUtils;

/** 갱신 토큰을 암호화하고, 지운 계정의 로그인을 알아볼 수 없는 값으로 바꾼다. */
@Component
final class Secrets {

    private static final int KEY_BYTES = 32;

    private final BytesEncryptor encryptor;
    private final SecretKey hashKey;

    Secrets(LoginSettings settings) {
        byte[] key = key(settings);
        // 용도마다 다른 열쇠를 쓴다.
        encryptor = AesGcmBytesEncryptor
                .withSecretKey(new SecretKeySpec(hmac(key, "refresh-token"), "AES"))
                .build();
        hashKey = new SecretKeySpec(hmac(key, "deleted-login"), "HmacSHA256");
    }

    byte[] encrypt(String text) {
        return text == null ? null : encryptor.encrypt(text.getBytes(StandardCharsets.UTF_8));
    }

    String decrypt(byte[] encrypted) {
        return new String(encryptor.decrypt(encrypted), StandardCharsets.UTF_8);
    }

    byte[] hash(Provider provider, String subject) {
        return hmac(hashKey.getEncoded(), provider + ":" + subject);
    }

    private static byte[] key(LoginSettings settings) {
        if (settings.clients().isEmpty()) {
            // 로그인을 쓰지 않으면 저장할 토큰도 없다.
            return KeyGenerators.secureRandom(KEY_BYTES).generateKey();
        }
        byte[] key = StringUtils.hasText(settings.tokenKey())
                ? Base64.getDecoder().decode(settings.tokenKey())
                : new byte[0];
        if (key.length != KEY_BYTES) {
            throw new IllegalStateException("TIEOUT_TOKEN_KEY는 32바이트를 base64로 적은 값이어야 한다");
        }
        return key;
    }

    private static byte[] hmac(byte[] key, String text) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(key, "HmacSHA256"));
            return mac.doFinal(text.getBytes(StandardCharsets.UTF_8));
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
    }
}
