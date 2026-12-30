package tieout.security;

import java.util.UUID;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.oauth2.client.web.OAuth2AuthorizationRequestResolver;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.authentication.HttpStatusEntryPoint;
import org.springframework.security.web.authentication.logout.HttpStatusReturningLogoutSuccessHandler;
import tieout.account.AccountAuthentication;
import tieout.account.LoginHandler;
import tieout.upload.Asker;

@Configuration
class SecurityConfig {

    /** 앱 연결을 열기 전에는 앱이 쓰는 주소를 모두 없는 것처럼 답한다. 로그인에 쓰는 주소는 그대로다. */
    @Bean
    @Order(0)
    @ConditionalOnProperty(name = "tieout.apps", havingValue = "false")
    SecurityFilterChain closedApps(HttpSecurity http) throws Exception {
        return http
                .securityMatcher("/mcp", "/mcp/**", "/oauth2/authorize", "/oauth2/token", "/oauth2/revoke",
                        "/.well-known/**", "/api/connect", "/api/drafts/**")
                .authorizeHttpRequests(requests -> requests.anyRequest().denyAll())
                .exceptionHandling(errors -> errors
                        .authenticationEntryPoint(new HttpStatusEntryPoint(HttpStatus.NOT_FOUND))
                        .accessDeniedHandler((request, response, error) ->
                                response.setStatus(HttpStatus.NOT_FOUND.value())))
                .requestCache(cache -> cache.disable())
                .csrf(csrf -> csrf.disable())
                .build();
    }

    /** MCP는 쿠키를 보지 않고 앱이 보낸 토큰만 본다(McpController). 그래서 세션도 CSRF 확인도 없다. */
    @Bean
    @Order(2)
    SecurityFilterChain mcp(HttpSecurity http) throws Exception {
        return http
                .securityMatcher("/mcp")
                .authorizeHttpRequests(requests -> requests.anyRequest().permitAll())
                .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .requestCache(cache -> cache.disable())
                .csrf(csrf -> csrf.disable())
                .logout(logout -> logout.disable())
                .build();
    }

    @Bean
    SecurityFilterChain api(HttpSecurity http, OAuth2AuthorizationRequestResolver loginStart, LoginHandler login,
            Asker asker) throws Exception {
        return http
                // 새 주소를 만들고 여기에 적지 않으면 막힌다.
                .authorizeHttpRequests(requests -> requests
                        .requestMatchers(HttpMethod.GET, "/actuator/health", "/api/session", "/api/companies",
                                "/api/rules", "/api/verifications/{id}", "/api/verifications/{id}/result",
                                "/api/verifications/{id}/details", "/api/filings/{rceptNo}/details",
                                "/api/filings/{rceptNo}", "/api/filings/{rceptNo}/result",
                                "/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp",
                                // 있는 로그인 서비스이면 여기까지 오지 않는다. 없으면 404로 답한다.
                                "/oauth2/authorization/{service}")
                        .permitAll()
                        // 새 계정은 로그인 서비스를 다녀온 세션에서만 만들어진다(AccountController).
                        .requestMatchers(HttpMethod.POST, "/api/verifications", "/api/uploads", "/api/account",
                                // 로그인하지 않으면 한 번에 하나만 묻는다(CompanyController).
                                "/api/companies/check")
                        .permitAll()
                        .requestMatchers(HttpMethod.GET, "/api/verifications", "/api/connect", "/api/account/apps",
                                "/api/drafts/{id}", "/api/analyses", "/api/analyses/{id}")
                        .hasRole(AccountAuthentication.ROLE)
                        .requestMatchers(HttpMethod.POST, "/api/verifications/batch", "/api/drafts/{id}",
                                "/api/analyses", "/api/analyses/{id}/again")
                        .hasRole(AccountAuthentication.ROLE)
                        .requestMatchers(HttpMethod.DELETE, "/api/account", "/api/account/logins/{provider}",
                                "/api/account/apps", "/api/analyses/{id}")
                        .hasRole(AccountAuthentication.ROLE)
                        .requestMatchers("/error")
                        .permitAll()
                        .anyRequest()
                        .denyAll())
                .oauth2Login(oauth2 -> oauth2
                        .loginPage("/login")
                        .authorizationEndpoint(endpoint -> endpoint.authorizationRequestResolver(loginStart))
                        .authorizedClientRepository(login)
                        .successHandler(login)
                        .failureHandler(login))
                .logout(logout -> logout
                        .logoutUrl("/api/logout")
                        .addLogoutHandler((request, response, user) -> {
                            if (user != null && user.getPrincipal() instanceof UUID account) {
                                asker.forgetAll(account);
                            }
                        })
                        .logoutSuccessHandler(new HttpStatusReturningLogoutSuccessHandler(HttpStatus.NO_CONTENT)))
                .exceptionHandling(errors -> errors
                        .authenticationEntryPoint(new HttpStatusEntryPoint(HttpStatus.UNAUTHORIZED)))
                .requestCache(cache -> cache.disable())
                .csrf(csrf -> csrf.spa())
                .headers(headers -> headers
                        .contentSecurityPolicy(policy -> policy
                                .policyDirectives("default-src 'none'; frame-ancestors 'none'")))
                .formLogin(form -> form.disable())
                .httpBasic(basic -> basic.disable())
                .build();
    }
}
