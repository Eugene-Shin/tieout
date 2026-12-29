package tieout.account;

import java.util.EnumMap;
import java.util.List;
import java.util.Map;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.util.StringUtils;

/**
 * application.yaml의 tieout.login.*.
 *
 * @param baseUrl 이용자가 보는 서비스 주소. 요청의 Host 머리글은 믿지 않는다.
 * @param tokenKey 32바이트 비밀 값(base64). 로그인 서비스를 하나라도 쓰면 있어야 한다.
 * @param clients 로그인 서비스에 등록한 앱. 키가 비어 있는 서비스는 쓰지 않는다.
 */
@ConfigurationProperties("tieout.login")
record LoginSettings(String baseUrl, String tokenKey, Map<Provider, Client> clients) {

    record Client(String clientId, String clientSecret) {

        boolean isSet() {
            return StringUtils.hasText(clientId) && StringUtils.hasText(clientSecret);
        }
    }

    LoginSettings {
        Map<Provider, Client> used = new EnumMap<>(Provider.class);
        clients.forEach((provider, client) -> {
            if (client.isSet()) {
                used.put(provider, client);
            }
        });
        clients = Map.copyOf(used);
    }

    /** 화면에 보이는 순서대로. */
    List<Provider> providers() {
        return clients.keySet().stream().sorted().toList();
    }
}
