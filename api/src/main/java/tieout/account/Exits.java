package tieout.account;

import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.springframework.session.FindByIndexNameSessionRepository;
import org.springframework.session.Session;
import org.springframework.stereotype.Component;
import tieout.account.Accounts.Removed;
import tieout.connect.Connections;
import tieout.upload.Drafts;

/** 계정을 지우거나 로그인을 해제하고, 그 계정으로 열려 있던 브라우저와 연결한 앱을 끊는다. */
@Component
class Exits {

    private final Accounts accounts;
    private final Connections connections;
    private final Drafts drafts;
    private final FindByIndexNameSessionRepository<? extends Session> sessions;

    Exits(Accounts accounts, Connections connections, Drafts drafts,
            FindByIndexNameSessionRepository<? extends Session> sessions) {
        this.accounts = accounts;
        this.connections = connections;
        this.drafts = drafts;
        this.sessions = sessions;
    }

    List<Removed> delete(UUID account) {
        List<Removed> removed = accounts.delete(account);
        drafts.removeAll(account);
        signOut(account, null);
        return removed;
    }

    /**
     * 빼앗긴 로그인을 해제하는 것일 수 있으니 그 로그인으로 들어온 다른 브라우저와 연결한 앱도 끊는다.
     *
     * @param mine 남겨 둘 세션
     */
    Optional<Removed> disconnect(UUID account, Provider provider, String mine) {
        Optional<Removed> removed = accounts.disconnect(account, provider);
        if (removed.isPresent()) {
            cut(account, mine);
        }
        return removed;
    }

    /** 로그인 서비스에서 연결을 끊은 이용자를 정리한다. 정리한 계정을 돌려준다. */
    Optional<UUID> unlinked(Accounts.Unlink unlink) {
        // 끊다가 실패하면 로그인이 남아 있어야 다시 온 알림으로 마저 정리한다.
        accounts.linkedBefore(unlink).ifPresent(account -> cut(account, null));
        return accounts.unlinked(unlink);
    }

    /** 이 계정으로 열려 있던 브라우저와 연결한 앱을 끊는다. */
    void cut(UUID account, String mine) {
        // 브라우저가 남아 있으면 앱을 다시 연결할 수 있어 먼저 내보낸다.
        signOut(account, mine);
        connections.removeAll(account);
        drafts.removeAll(account);
    }

    private void signOut(UUID account, String mine) {
        sessions.findByPrincipalName(account.toString()).keySet().stream()
                .filter(id -> !id.equals(mine)).forEach(sessions::deleteById);
    }
}
