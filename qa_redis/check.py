"""Run the Java fixture in its own JVM against a new local Redis process only."""

import argparse
import collections
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = Path("a02-framework/a02-spring-boot-starter-redis")
WIDTHS = (1, 2, 3, 7, 16, 31, 100, 2147483647)
LENGTHS = (1, 2, 3, 6, 7, 8, 15, 16, 17, 30, 31, 32, 99, 100, 101)
LOG_LIMIT = 6000


def require(value, message):
    if not value:
        raise RuntimeError(message)


def redis(port, *words):
    """RESP2 reader for INFO, DBSIZE and SLOWLOG on our own instance."""

    def read(stream):
        head = stream.readline().rstrip(b"\r\n")
        if not head:
            raise EOFError("Missing Redis reply")
        if head.startswith(b"*"):
            return [read(stream) for _ in range(int(head[1:]))]
        if head.startswith(b"$"):
            n = int(head[1:])
            if n < 0:
                return None
            value = stream.read(n)
            require(len(value) == n and stream.read(2) == b"\r\n", "Truncated Redis reply")
            return value
        if head.startswith(b":"):
            return int(head[1:])
        if head.startswith(b"+"):
            return head[1:]
        raise RuntimeError("Unexpected reply type")

    data = "".join("$%d\r\n%s\r\n" % (len(str(word)), word) for word in words)
    with socket.create_connection(("127.0.0.1", port), 2) as conn:
        conn.settimeout(20)
        conn.sendall(("*%d\r\n%s" % (len(words), data)).encode("ascii"))
        with conn.makefile("rb") as stream:
            return read(stream)


def ready(server, port):
    for _ in range(100):
        require(server.poll() is None, "Redis did not start")
        try:
            info = redis(port, "INFO", "server")
        except OSError:
            time.sleep(0.06)
            continue
        fields = dict(line.split(b":", 1) for line in info.splitlines() if b":" in line)
        require(int(fields[b"process_id"]) == server.pid, "Refusing to use an unrelated Redis")
        require(redis(port, "DBSIZE") == 0, "Redis must be empty")
        print("Disposable Redis", fields[b"redis_version"].decode("ascii"), flush=True)
        return
    raise TimeoutError("No response from test instance")


def widths(entries, prefix):
    result = collections.defaultdict(list)
    for entry in reversed(entries):
        parts = entry[3]
        if (
            len(parts) < 2
            or parts[0].lower() != b"hmset"
            or not parts[1].startswith(prefix.encode("ascii"))
        ):
            continue
        name = parts[1].decode("ascii")[len(prefix) :]
        # Redis shortens long SLOWLOG entries with an extra argument-count marker.
        more = re.search(rb"\((\d+) more arguments\)$", parts[-1])
        argc = len(parts) if not more else len(parts) - 1 + int(more[1])
        require(argc >= 4 and argc % 2 == 0, "Bad HMSET argument count")
        result[name].append((argc - 2) // 2)
    return result


def verify(port, prefix):
    entries = redis(port, "SLOWLOG", "GET", LOG_LIMIT)
    require(len(entries) < LOG_LIMIT, "SLOWLOG truncated")
    observed = widths(entries, prefix)
    expected = {}
    for batch in WIDTHS:
        for size in LENGTHS:
            count, remainder = divmod(size, batch)
            expected[f"edge.{batch}.{size}"] = [batch] * count + ([remainder] if remainder else [])
    for trial in range(5):
        expected[f"large.0.{trial}"] = [2503]
        expected[f"large.1.{trial}"] = [100] * 25 + [3]
    for name, sizes in expected.items():
        require(observed.get(name) == sizes, f"Unexpected widths for {name} -> {observed.get(name)}")
    total = sum(len(sizes) for sizes in expected.values())
    print(f"PASS {len(expected)} writes verified against {total} HMSET commands")
    print("PASS original [2503], batched [100] x 25 + [3] on all five pairs")


def executable(name, java=False):
    home = os.getenv("JAVA_HOME") if java else None
    found = shutil.which(name, path=str(Path(home) / "bin") if home else None)
    require(found, "Missing executable " + name)
    # Some distributions use a redis-server symlink and dispatch based on argv[0].
    return os.path.abspath(found)


def check(project, server_bin):
    report = project / MODULE / "target/surefire-reports"
    reports = sorted(report.glob("TEST-*.xml"))
    require(reports, "Build and run the Redis starter tests first. See README.md")
    cp = ET.parse(reports[0]).find('.//property[@name="java.class.path"]').attrib["value"]
    require("redisson-3.52.0" in cp and MODULE.name in cp, "Unexpected Maven class path")
    classes = (project / MODULE / "target/classes").resolve()
    require(
        classes in [Path(p).resolve() for p in cp.split(os.pathsep)],
        "Build this checkout before testing",
    )
    with tempfile.TemporaryDirectory(prefix="a02-hash-") as tmp:
        java = executable("java", java=True)
        javac = executable("javac", java=True)
        subprocess.run(
            [
                javac,
                "-proc:none",
                "-encoding",
                "UTF-8",
                "-cp",
                cp,
                "-d",
                tmp,
                str(HERE / "HashRun.java"),
            ],
            check=True,
            timeout=60,
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        conf = Path(tmp) / "redis.conf"
        conf.write_text(
            f'bind 127.0.0.1\nport {port}\nprotected-mode yes\nsave ""\n'
            f"appendonly no\nslowlog-log-slower-than 0\nslowlog-max-len {LOG_LIMIT}\n",
            encoding="ascii",
        )
        server = subprocess.Popen(
            [server_bin, conf.name],
            cwd=tmp,
            stdout=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            ready(server, port)
            prefix = "a02qa:" + secrets.token_hex(8) + ":"
            env = dict(os.environ, A02_DISPOSABLE_PREFIX=prefix)
            subprocess.run(
                [
                    java,
                    "-Xmx400m",
                    "-Dfile.encoding=UTF-8",
                    "-cp",
                    tmp + os.pathsep + cp,
                    "HashRun",
                    str(port),
                ],
                cwd=tmp,
                env=env,
                check=True,
                timeout=150,
            )
            require(server.poll() is None, "Test server crashed")
            verify(port, prefix)
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=HERE.parent, help="Built checkout to test")
    parser.add_argument("--redis-server", default="redis-server", help="Path to the Redis executable")
    args = parser.parse_args()
    check(args.project.resolve(), executable(args.redis_server))
