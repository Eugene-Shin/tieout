package tieout.visit;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import java.util.NavigableMap;
import java.util.TreeMap;
import java.util.stream.Stream;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** IPv4 주소가 어느 나라의 것인지. 서버가 받아 둔 목록(infra/server/blocked.sh)만 보고, 밖에 묻지 않는다. */
@Component
final class Countries {

    private static final Logger LOG = LoggerFactory.getLogger(Countries.class);

    /** 범위의 마지막 주소와 나라. */
    private record Range(long last, String country) {
    }

    private final String file;
    private volatile NavigableMap<Long, Range> ranges = new TreeMap<>();

    Countries(@Value("${tieout.countries}") String file) {
        this.file = file;
        load();
    }

    /** 목록은 배포할 때와 매주 월요일에 바뀐다. */
    @Scheduled(cron = "0 40 3 * * *", zone = "Asia/Seoul")
    void load() {
        if (file.isBlank()) {
            return;
        }
        NavigableMap<Long, Range> read = new TreeMap<>();
        try (Stream<String> lines = Files.lines(Path.of(file))) {
            lines.forEach(line -> add(read, line));
        } catch (IOException | IllegalArgumentException e) {
            LOG.warn("나라별 IP 목록을 읽지 못해 있던 것을 쓴다: {}", e.getClass().getSimpleName());
            return;
        }
        ranges = read;
    }

    private static void add(NavigableMap<Long, Range> read, String line) {
        String[] parts = line.split("[/,]");
        if (parts.length != 3) {
            throw new IllegalArgumentException("1.0.0.0/24,AU 모양이 아니다");
        }
        long first = number(parts[0]);
        read.put(first, new Range(first + (1L << (Integer.SIZE - Integer.parseInt(parts[1]))) - 1, parts[2].intern()));
    }

    /** 모르거나 IPv6이면 null. */
    String of(String address) {
        if (address.contains(":")) {
            return null;
        }
        long number = number(address);
        Map.Entry<Long, Range> found = ranges.floorEntry(number);
        return found != null && number <= found.getValue().last() ? found.getValue().country() : null;
    }

    private static long number(String address) {
        long number = 0;
        for (String part : address.split("\\.")) {
            number = number << Byte.SIZE | Integer.parseInt(part);
        }
        return number;
    }
}
