package tieout;

import java.util.List;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.stream.Stream;

/** 같은 일을 여러 스레드에서 한꺼번에 시작한다. */
public final class AtOnce {

    private AtOnce() {
    }

    /** 스레드마다의 답. 예외가 나면 그 예외가 답이다. */
    public static List<Object> run(int times, Callable<?> job) throws InterruptedException {
        CountDownLatch start = new CountDownLatch(1);
        try (ExecutorService threads = Executors.newFixedThreadPool(times)) {
            List<Future<Object>> answers = Stream.generate(() -> threads.<Object>submit(() -> {
                start.await();
                return job.call();
            })).limit(times).toList();
            start.countDown();
            threads.shutdown();
            return answers.stream().map(AtOnce::answer).toList();
        }
    }

    private static Object answer(Future<Object> future) {
        try {
            return future.get();
        } catch (InterruptedException e) {
            throw new IllegalStateException(e);
        } catch (java.util.concurrent.ExecutionException e) {
            return e.getCause();
        }
    }
}
