package tieout.admin;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.Locale;
import java.util.OptionalLong;
import java.util.stream.LongStream;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/** 인증 앱이 30초마다 새로 보이는 여섯 자리 인증번호(TOTP, RFC 6238). */
@Component
final class OperatorCode {

    private static final int STEP_SECONDS = 30;
    private static final int MIN_KEY_BYTES = 20;
    private static final String BASE32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

    /** 열쇠가 없으면 null. */
    private final SecretKeySpec key;

    OperatorCode(@Value("${tieout.operator-key}") String key) {
        this.key = key.isBlank() ? null : new SecretKeySpec(decode(key), "HmacSHA1");
    }

    boolean isSet() {
        return key != null;
    }

    /** 맞는 번호이면 몇 번째 30초의 것인지. 시계가 조금 어긋나도 되게 앞뒤 한 번씩을 더 본다. */
    OptionalLong step(String code, Instant now) {
        if (!isSet()) {
            return OptionalLong.empty();
        }
        long current = now.getEpochSecond() / STEP_SECONDS;
        byte[] given = code.getBytes(StandardCharsets.UTF_8);
        return LongStream.rangeClosed(current - 1, current + 1)
                .filter(step -> MessageDigest.isEqual(code(step).getBytes(StandardCharsets.UTF_8), given))
                .findFirst();
    }

    String at(Instant now) {
        return code(now.getEpochSecond() / STEP_SECONDS);
    }

    private String code(long step) {
        try {
            Mac mac = Mac.getInstance("HmacSHA1");
            mac.init(key);
            byte[] hash = mac.doFinal(ByteBuffer.allocate(Long.BYTES).putLong(step).array());
            int offset = hash[hash.length - 1] & 0xf;
            int number = ByteBuffer.wrap(hash, offset, Integer.BYTES).getInt() & Integer.MAX_VALUE;
            return "%06d".formatted(number % 1_000_000);
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
    }

    private static byte[] decode(String text) {
        String letters = text.replaceAll("[\\s=]", "").toUpperCase(Locale.ROOT);
        byte[] bytes = new byte[letters.length() * 5 / 8];
        for (int bit = 0; bit < bytes.length * 8; bit++) {
            int value = BASE32.indexOf(letters.charAt(bit / 5));
            if (value < 0) {
                throw wrongKey();
            }
            bytes[bit / 8] |= (byte) ((value >> (4 - bit % 5) & 1) << (7 - bit % 8));
        }
        if (bytes.length < MIN_KEY_BYTES) {
            throw wrongKey();
        }
        return bytes;
    }

    private static IllegalStateException wrongKey() {
        return new IllegalStateException("TIEOUT_OPERATOR_KEY는 20바이트 이상을 base32로 적은 값이어야 한다");
    }
}
