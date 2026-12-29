package tieout.account;

import java.util.UUID;
import org.springframework.security.authentication.AbstractAuthenticationToken;
import org.springframework.security.core.authority.AuthorityUtils;

/** 로그인한 계정. 세션에는 계정 번호만 두고 로그인 서비스가 준 토큰은 두지 않는다. */
public final class AccountAuthentication extends AbstractAuthenticationToken {

    /** SecurityConfig의 hasRole에 적는 이름. */
    public static final String ROLE = "ACCOUNT";

    private static final long serialVersionUID = 1L;

    private final UUID account;

    public AccountAuthentication(UUID account) {
        super(AuthorityUtils.createAuthorityList("ROLE_" + ROLE));
        this.account = account;
        super.setAuthenticated(true);
    }

    @Override
    public UUID getPrincipal() {
        return account;
    }

    @Override
    public Object getCredentials() {
        return null;
    }
}
