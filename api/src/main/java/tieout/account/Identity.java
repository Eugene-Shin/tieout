package tieout.account;

import java.io.Serializable;
import java.util.Arrays;
import java.util.Objects;

/** 로그인 서비스가 확인해 준 이용자. refreshToken은 암호화한 값이고 없을 수 있다. */
record Identity(Provider provider, String subject, byte[] refreshToken) implements Serializable {

    private static final long serialVersionUID = 1L;

    @Override
    public boolean equals(Object other) {
        return other instanceof Identity that && provider == that.provider && subject.equals(that.subject)
                && Arrays.equals(refreshToken, that.refreshToken);
    }

    @Override
    public int hashCode() {
        return Objects.hash(provider, subject, Arrays.hashCode(refreshToken));
    }

    /** 식별자와 토큰이 로그에 남지 않게 한다. */
    @Override
    public String toString() {
        return provider.toString();
    }
}
