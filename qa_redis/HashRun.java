import com.a02.boot.framework.core.utils.SpringUtils;
import com.a02.boot.framework.redis.config.RedisAutoConfiguration;
import com.a02.boot.framework.redis.config.properties.RedissonProperties;
import com.a02.boot.framework.redis.utils.RedisUtils;
import org.redisson.Redisson;
import org.redisson.api.RMap;
import org.redisson.api.RedissonClient;
import org.redisson.config.Config;
import org.springframework.beans.factory.support.DefaultListableBeanFactory;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;

/** Launched only by check.py against a fresh, disposable Redis. */
public final class HashRun {
    private static final String PREFIX = System.getenv("A02_DISPOSABLE_PREFIX");

    private static void check(boolean ok, String message) {
        if (!ok) throw new AssertionError(message);
    }

    private static void basics(RedissonClient client) {
        String key = PREFIX + "cases";
        RMap<String, String> stored = client.getMap(key);
        check(!stored.isExists(), "Key already in use");
        RedisUtils.setCacheMap(key, null, 1);
        RedisUtils.setCacheMap(key, Map.of(), 10);
        check(!stored.isExists(), "Empty input created a key");

        for (int width : new int[]{-1, 0, Integer.MIN_VALUE}) {
            for (Map<String, String> values : java.util.Arrays.asList(
                    null, Map.<String, String>of(), Map.of("k", "bad"))) {
                try {
                    RedisUtils.setCacheMap(key, values, width);
                    throw new AssertionError("Accepted invalid batch size " + width);
                } catch (IllegalArgumentException e) {
                    check(e.getMessage().contains("batchSize"), "Unexpected error for " + width);
                }
            }
        }
        check(!stored.isExists(), "Invalid input created a key");

        RedisUtils.setCacheMap(key, Map.of("SKU-0", "旧价", "保留", "未改动"));
        check(stored.expire(Duration.ofMinutes(2)), "Could not set expiry");
        long before = stored.remainTimeToLive();
        var data = new LinkedHashMap<String, String>();
        data.put("SKU-0", "新价");
        data.put("产品二", "33");
        data.put("other", "");
        var snapshot = Map.copyOf(data);
        for (int width : new int[]{1, 2, 3, 4, Integer.MAX_VALUE}) {
            RedisUtils.setCacheMap(key, data, width);
            check(stored.readAllMap().equals(Map.of(
                    "SKU-0", "新价", "保留", "未改动", "产品二", "33", "other", "")), "Bad contents");
            long after = stored.remainTimeToLive();
            check(after > 0 && after <= before, "Lost or extended TTL");
            check(data.equals(snapshot), "Input map changed");
        }

        // The first batch is visible even when the last field fails to encode.
        String partial = PREFIX + "partial";
        var invalid = new LinkedHashMap<String, String>();
        invalid.put("1", "a");
        invalid.put("2", "b");
        invalid.put("3", null);
        try {
            RedisUtils.setCacheMap(partial, invalid, 2);
            throw new AssertionError("Null value did not fail");
        } catch (RuntimeException e) {
            System.out.println("Partial write raised " + e.getClass().getSimpleName());
        }
        check(RedisUtils.getCacheMap(partial).equals(Map.of("1", "a", "2", "b")), "Unexpected partial write");
        System.out.println("PASS validation, Unicode, overwrite, retained fields, TTL and partial write");
    }

    private static void edges(RedissonClient client) {
        for (int width : new int[]{1, 2, 3, 7, 16, 31, 100, Integer.MAX_VALUE}) {
            for (int size : new int[]{1, 2, 3, 6, 7, 8, 15, 16, 17, 30, 31, 32, 99, 100, 101}) {
                var data = new LinkedHashMap<String, String>();
                for (int i = 0; i < size; i++) data.put("货号-" + i, "值" + i);
                String key = PREFIX + "edge." + width + "." + size;
                RedisUtils.setCacheMap(key, data, width);
                RMap<String, String> stored = client.getMap(key);
                check(stored.size() == size && stored.readAllMap().equals(data), "Bad round trip " + key);
                check(stored.delete(), "Cannot delete " + key);
            }
        }
        System.out.println("PASS readback for 120 size/width pairs");
    }

    private static void large(RedissonClient client) {
        var data = new LinkedHashMap<String, String>();
        String value = "a".repeat(4096);
        for (int i = 0; i < 2503; i++) data.put("p" + (10000 + i), value);
        for (int trial = 0; trial < 5; trial++) {
            for (int order = 0; order < 2; order++) {
                int mode = (order + trial) % 2;
                String key = PREFIX + "large." + mode + "." + trial;
                if (mode == 0) RedisUtils.setCacheMap(key, data);
                else RedisUtils.setCacheMap(key, data, 100);
                RMap<String, String> stored = client.getMap(key);
                check(stored.size() == 2503 && stored.readAllMap().equals(data), "Lost fields " + key);
                check(stored.delete(), "Cannot delete " + key);
            }
        }
        System.out.println("PASS readback for 5 alternating large pairs");
    }

    public static void main(String[] args) {
        check(PREFIX != null && PREFIX.matches("a02qa:[0-9a-f]{16}:"), "Use check.py");
        int port = Integer.parseInt(args[0]);
        Config cfg = new Config();
        cfg.useSingleServer().setAddress("redis://127.0.0.1:" + port)
                .setConnectionMinimumIdleSize(1).setConnectionPoolSize(3).setTimeout(15000);
        var properties = new RedissonProperties();
        properties.setThreads(2);
        properties.setNettyThreads(2);
        new RedisAutoConfiguration().redissonCustomizer(properties).customize(cfg);
        RedissonClient client = Redisson.create(cfg);
        try {
            var factory = new DefaultListableBeanFactory();
            factory.registerSingleton("redisTestClient", client);
            new SpringUtils().postProcessBeanFactory(factory);
            basics(client);
            edges(client);
            large(client);
        } finally {
            client.shutdown();
        }
    }
}
