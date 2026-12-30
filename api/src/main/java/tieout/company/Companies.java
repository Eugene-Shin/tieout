package tieout.company;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Predicate;
import java.util.stream.Stream;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Component;

/**
 * 상장사 목록에서 회사를 찾는다. 목록은 워커가 하루에 한 번 DB에 채우고, 여기서는 메모리에 읽어 두고 비교한다.
 * 목록의 이름과 다른 이름과 상장폐지 여부는 company-names.csv에 있다.
 */
@Component
public final class Companies {

    private static final int SHOWN = 5;

    /** 오타로 볼 자모의 차이. 이름의 길이에서 이 비율까지다. */
    private static final double TYPO = 0.2;

    /** 이름 뒤에 더 적은 것으로 볼 글자 수. */
    private static final int SUFFIX = 4;

    private static final int NOT_SIMILAR = 1000;

    private final JdbcClient jdbc;
    private final Duration kept;
    private final Map<String, Known> known = readKnown();
    private final AtomicBoolean reading = new AtomicBoolean();
    private volatile Listed listed = new Listed(List.of(), Instant.EPOCH);

    Companies(JdbcClient jdbc, @Value("${tieout.companies-kept}") Duration kept) {
        this.jdbc = jdbc;
        this.kept = kept;
    }

    /** delisted는 상장폐지된 회사다. 이름이 같은 회사를 가리는 데 쓴다. */
    public record Company(String corpCode, String name, String stockCode, boolean delisted) {

        @Override
        public String toString() {
            return name + "(" + stockCode + (delisted ? ", 상장폐지" : "") + ")";
        }
    }

    /** company는 하나로 정해졌을 때만 있다. 그렇지 않으면 고를 만한 회사를 candidates에 적는다. */
    public record Match(Company company, List<Company> candidates) {
    }

    private record Known(boolean delisted, List<String> names) {
    }

    private record Name(String plain, String spoken, String jamo) {

        static Name of(String text) {
            String plain = Names.plain(text);
            String spoken = Names.spoken(plain);
            return new Name(plain, spoken, Names.jamo(spoken));
        }
    }

    /** names의 첫째가 목록의 이름이다. */
    private record Entry(Company company, List<Name> names) {
    }

    private record Listed(List<Entry> entries, Instant readAt) {
    }

    private record Scored(Company company, int score) {
    }

    /** 이름이나 종목코드로 찾는다. 같은 것, 앞부분이 같은 것, 들어 있는 것, 오타로 보이는 것 순서다. */
    public List<Company> search(String text) {
        Name wanted = Name.of(text);
        if (wanted.plain().isEmpty()) {
            return List.of();
        }
        String code = text.strip().toUpperCase(Locale.ROOT);
        return entries().stream()
                .map(entry -> new Scored(entry.company(), code.equals(entry.company().stockCode()) ? 0
                        : score(wanted, entry.names())))
                .filter(scored -> scored.score() < Integer.MAX_VALUE)
                .sorted(Comparator.comparingInt(Scored::score)
                        .thenComparing(scored -> scored.company().delisted())
                        .thenComparing(scored -> scored.company().name().length())
                        .thenComparing(scored -> scored.company().name()))
                .limit(SHOWN)
                .map(Scored::company)
                .toList();
    }

    /** 똑같이 맞으면 목록의 이름이 다른 이름보다 앞이다. */
    private static int score(Name wanted, List<Name> names) {
        int best = Integer.MAX_VALUE;
        for (int i = 0; i < names.size(); i++) {
            int score = score(wanted, names.get(i));
            if (score < NOT_SIMILAR) {
                best = Math.min(best, 2 * score + (i == 0 ? 0 : 1));
            }
        }
        return best;
    }

    private static int score(Name wanted, Name name) {
        if (name.spoken().equals(wanted.spoken())) {
            return 0;
        }
        if (name.spoken().startsWith(wanted.spoken())) {
            return 1;
        }
        if (name.plain().contains(wanted.plain())) {
            return 2;
        }
        // "기아자동차"처럼 이름 뒤에 더 적었다.
        if (name.spoken().length() > 1 && wanted.spoken().startsWith(name.spoken())
                && wanted.spoken().length() - name.spoken().length() <= SUFFIX) {
            return 3;
        }
        int most = (int) (Math.max(name.jamo().length(), wanted.jamo().length()) * TYPO);
        int distance = Names.distance(wanted.jamo(), name.jamo(), most);
        return distance <= most ? 3 + distance : NOT_SIMILAR;
    }

    /** 적은 이름이 가리키는 회사. 비슷할 뿐이면 정하지 않고 후보로만 돌려준다. */
    public Match match(String text) {
        List<Company> found = named(text);
        return switch (found.size()) {
            case 0 -> new Match(null, search(text));
            case 1 -> new Match(found.getFirst(), List.of());
            default -> new Match(null, found);
        };
    }

    private List<Company> named(String text) {
        Name wanted = Name.of(text);
        String code = text.strip().toUpperCase(Locale.ROOT);
        // 목록의 이름과 같은 회사가 있으면 다른 이름까지 보지 않는다.
        return Stream.<Predicate<Entry>>of(
                        entry -> code.equals(entry.company().stockCode()),
                        entry -> entry.names().getFirst().plain().equals(wanted.plain()),
                        entry -> entry.names().stream().anyMatch(name -> name.spoken().equals(wanted.spoken())))
                .map(same -> entries().stream().filter(same).map(Entry::company)
                        .sorted(Comparator.comparing(Company::delisted).thenComparing(Company::stockCode))
                        .limit(SHOWN).toList())
                .filter(found -> !found.isEmpty())
                .findFirst()
                .orElse(List.of());
    }

    public List<Company> coded(String corpCode) {
        return entries().stream().map(Entry::company).filter(company -> company.corpCode().equals(corpCode)).toList();
    }

    /** 새로 읽는 동안 다른 요청은 앞의 목록을 쓴다. DB 연결을 쥔 요청이 여기서 기다리면 서로 멈출 수 있다. */
    private List<Entry> entries() {
        Listed now = listed;
        if (now.readAt().plus(kept).isAfter(Instant.now())) {
            return now.entries();
        }
        if (now.entries().isEmpty()) {
            return read();
        }
        if (!reading.compareAndSet(false, true)) {
            return now.entries();
        }
        try {
            return read();
        } finally {
            reading.set(false);
        }
    }

    private List<Entry> read() {
        List<Entry> read = jdbc.sql("SELECT corp_code, name, stock_code FROM company")
                .query((row, number) -> {
                    String corpCode = row.getString("corp_code");
                    String name = row.getString("name");
                    Known more = known.getOrDefault(corpCode, new Known(false, List.of()));
                    return new Entry(new Company(corpCode, name, row.getString("stock_code"), more.delisted()),
                            Stream.concat(Stream.of(name), more.names().stream()).map(Name::of).toList());
                })
                .list();
        // 워커가 처음 채우기 전이면 다음에 다시 읽는다.
        listed = new Listed(read, read.isEmpty() ? Instant.EPOCH : Instant.now());
        return read;
    }

    /** 고유번호, 상장폐지이면 D, 목록의 이름과 다른 이름들. */
    private static Map<String, Known> readKnown() {
        Map<String, Known> known = new HashMap<>();
        try {
            for (String line : new ClassPathResource("company-names.csv").getContentAsString(StandardCharsets.UTF_8)
                    .lines().filter(line -> !line.startsWith("#")).toList()) {
                List<String> cells = new ArrayList<>(List.of(line.split(",", -1)));
                known.put(cells.get(0), new Known("D".equals(cells.get(1)),
                        cells.stream().skip(2).filter(name -> !name.isEmpty()).toList()));
            }
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
        return known;
    }
}
