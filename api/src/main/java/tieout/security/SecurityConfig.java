package tieout.security;

import jakarta.servlet.http.HttpServletRequest;
import java.util.Optional;
import java.util.UUID;
import java.util.function.BiPredicate;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.security.authorization.AuthorizationDecision;
import org.springframework.security.authorization.AuthorizationManager;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.oauth2.client.web.OAuth2AuthorizationRequestResolver;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.access.intercept.RequestAuthorizationContext;
import org.springframework.security.web.authentication.HttpStatusEntryPoint;
import org.springframework.security.web.authentication.logout.HttpStatusReturningLogoutSuccessHandler;
import tieout.account.AccountAuthentication;
import tieout.account.LoginHandler;
import tieout.admin.Operators;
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

    /** 운영 화면. 운영자가 아니면 없는 것처럼 답하고, 운영자이면 인증번호를 넣기 전에는 403으로 답한다. */
    @Bean
    @Order(3)
    SecurityFilterChain admin(HttpSecurity http, Operators operators) throws Exception {
        return http
                .securityMatcher("/api/admin", "/api/admin/**")
                .authorizeHttpRequests(requests -> requests
                        .requestMatchers(HttpMethod.GET, "/api/admin")
                        .access(operator(operators, (request, account) -> true))
                        .requestMatchers(HttpMethod.POST, "/api/admin/code")
                        .access(operator(operators, (request, account) -> true))
                        // 새 주소를 만들고 여기에 적지 않아도 운영자가 아니면 막힌다.
                        .anyRequest()
                        .access(operator(operators, operators::hasEntered)))
                .exceptionHandling(errors -> errors
                        .authenticationEntryPoint(new HttpStatusEntryPoint(HttpStatus.NOT_FOUND))
                        .accessDeniedHandler((request, response, error) -> response.setStatus(
                                account(SecurityContextHolder.getContext().getAuthentication()).filter(operators::has)
                                        .isPresent() ? HttpStatus.FORBIDDEN.value() : HttpStatus.NOT_FOUND.value())))
                .requestCache(cache -> cache.disable())
                .csrf(csrf -> csrf.spa())
                .logout(logout -> logout.disable())
                .build();
    }

    /** 로그인 서비스가 보내는 알림. 쿠키를 보지 않고 알림의 서명만 본다(WebhookController). 그래서 세션도 CSRF 확인도 없다. */
    @Bean
    @Order(4)
    SecurityFilterChain webhooks(HttpSecurity http) throws Exception {
        return http
                .securityMatcher("/api/webhooks/**")
                .authorizeHttpRequests(requests -> requests
                        .requestMatchers(HttpMethod.POST, "/api/webhooks/kakao", "/api/webhooks/naver")
                        .permitAll()
                        .anyRequest()
                        .denyAll())
                .exceptionHandling(errors -> errors
                        .authenticationEntryPoint(new HttpStatusEntryPoint(HttpStatus.NOT_FOUND)))
                .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .requestCache(cache -> cache.disable())
                .csrf(csrf -> csrf.disable())
                .logout(logout -> logout.disable())
                .build();
    }

    private static AuthorizationManager<RequestAuthorizationContext> operator(Operators operators,
            BiPredicate<HttpServletRequest, UUID> also) {
        return (user, context) -> new AuthorizationDecision(account(user.get())
                .filter(operators::has)
                .filter(account -> also.test(context.getRequest(), account))
                .isPresent());
    }

    private static Optional<UUID> account(Authentication user) {
        return user instanceof AccountAuthentication signedIn ? Optional.of(signedIn.getPrincipal()) : Optional.empty();
    }

    @Bean
    SecurityFilterChain api(HttpSecurity http, OAuth2AuthorizationRequestResolver loginStart, LoginHandler login,
            Asker asker) throws Exception {
        return http
                // 새 주소를 만들고 여기에 적지 않으면 막힌다.
                .authorizeHttpRequests(requests -> requests
                        .requestMatchers(HttpMethod.GET, "/actuator/health", "/api/session", "/api/companies",
                                "/api/rules", "/api/notices", "/api/status", "/api/review",
                                "/api/verifications/{id}", "/api/verifications/{id}/result",
                                "/api/verifications/{id}/details", "/api/filings/{rceptNo}/details",
                                "/api/filings/{rceptNo}", "/api/filings/{rceptNo}/result",
                                "/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp",
                                // 있는 로그인 서비스이면 여기까지 오지 않는다. 없으면 404로 답한다.
                                "/oauth2/authorization/{service}")
                        .permitAll()
                        // 새 계정은 로그인 서비스를 다녀온 세션에서만 만들어진다(AccountController).
                        .requestMatchers(HttpMethod.POST, "/api/verifications", "/api/uploads", "/api/account",
                                // 로그인하지 않으면 한 번에 하나만 묻는다(CompanyController).
                                "/api/companies/check", "/api/visits", "/api/uses", "/api/reports", "/api/review")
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
