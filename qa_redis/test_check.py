"""Independent checks on split validation. No network, Java, Redis, or project files needed."""

import unittest
from unittest.mock import patch

import check


class ParserTest(unittest.TestCase):
    prefix = "a02qa:0123456789abcdef:"

    def entry(self, name, count):
        key = (self.prefix + name).encode("ascii")
        args = [b"HMSET", key] + [b"f", b"v"] * count
        if len(args) > 32:
            args = args[:31] + [f"... ({len(args) - 31} more arguments)".encode()]
        return [1, 2, 3, args]

    def setUp(self):
        self.log = []
        for b in (1, 2, 3, 7, 16, 31, 100, 2147483647):
            for n in (1, 2, 3, 6, 7, 8, 15, 16, 17, 30, 31, 32, 99, 100, 101):
                for start in range(0, n, b):
                    self.log.append(self.entry(f"edge.{b}.{n}", min(b, n - start)))
        for i in range(5):
            self.log.append(self.entry(f"large.0.{i}", 2503))
            for start in range(0, 2503, 100):
                self.log.append(self.entry(f"large.1.{i}", min(100, 2503 - start)))
        self.assertEqual(len(self.log), 1171)
        self.log.reverse()

    def run_check(self):
        with patch.object(check, "redis", return_value=self.log):
            check.verify(0, self.prefix)

    def test_clean(self):
        self.run_check()

    def test_wrong_tail(self):
        self.log[0] = self.entry("large.1.4", 4)
        with self.assertRaises(RuntimeError):
            self.run_check()

    def test_no_batching(self):
        self.log[:26] = [self.entry("large.1.4", 2503)]
        with self.assertRaises(RuntimeError):
            self.run_check()

    def test_swapped_tail(self):
        self.log[0], self.log[1] = self.log[1], self.log[0]
        with self.assertRaises(RuntimeError):
            self.run_check()

    def test_missing_tail(self):
        self.log.pop(0)
        with self.assertRaises(RuntimeError):
            self.run_check()

    def test_duplicate(self):
        self.log.append(self.log[-1])
        with self.assertRaises(RuntimeError):
            self.run_check()

    def test_full_log(self):
        self.log = (self.log * 10)[: check.LOG_LIMIT]
        with self.assertRaises(RuntimeError):
            self.run_check()

    def test_wrong_instance(self):
        other = b"process_id:3333\r\nredis_version:7.4.12\r\n"
        with patch.object(check, "redis", return_value=other) as run:

            class Process:
                pid = 4444

                def poll(self):
                    return None

            with self.assertRaisesRegex(RuntimeError, "unrelated Redis"):
                check.ready(Process(), 0)
            run.assert_called_once_with(0, "INFO", "server")


if __name__ == "__main__":
    unittest.main(verbosity=2)
