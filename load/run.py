"""부하 시험. 서비스를 따로 띄우고 시나리오를 차례로 돌린다. 바깥으로 요청을 보내지 않는다.

    python3 load/run.py up            # 띄우고 예시 공시의 결과를 만든다
    python3 load/run.py usual rush    # 시나리오. 결과는 load/.run/이름.json
    python3 load/run.py down          # 모두 지운다

공시 원본은 data/raw/opendart(TIEOUT_LOAD_FILINGS)에서 읽는다.
시나리오와 기준은 docs/load-test.md에 있다.
"""

import json
import os
import re
import secrets
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parents[1]
RUN = ROOT / "load" / ".run"
FILINGS = Path(os.environ.get("TIEOUT_LOAD_FILINGS", ROOT / "data/raw/opendart"))
EXAMPLES = sorted(p.name[:14] for p in (FILINGS / "xbrl").glob("*_11011.zip"))
SECONDS = {"usual": 120, "rush": 60, "soak": 900, "abuse": 60, "faults": 270}
SITE = "https://tieout.internal/api/session"
SAME = "20269999999999"
COMPOSE = ["docker", "compose", "-p", "tieout-load", "--project-directory", str(ROOT)]
COMPOSE += ["--env-file", str(RUN / "env")]
COMPOSE += ["-f", str(ROOT / "compose.yaml"), "-f", str(ROOT / "load/compose.yaml")]


def sh(*command: str) -> str:
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    if done.returncode:
        raise SystemExit(f"{' '.join(command)}\n{done.stdout}{done.stderr}")
    return done.stdout.strip()


def compose(*command: str) -> str:
    return sh(*COMPOSE, *command)


def sql(query: str) -> list[list[str]]:
    psql = ("exec", "-T", "db", "psql", "-U", "postgres", "-d", "tieout", "-AtF", "|")
    return [line.split("|") for line in compose(*psql, "-c", query).splitlines()]


def fetch(url: str, body: dict[str, Any] | None = None) -> tuple[int, str]:
    """시험 망 안에서 부른다. 답이 없으면 상태는 0."""
    options = {"method": "PUT", "body": json.dumps(body)} if body else {}
    script = (
        f"fetch({json.dumps(url)},{json.dumps(options)}).then(async r=>console.log(r.status+' '+"
        "await r.text())).catch(()=>console.log('0 '))"
    )
    run = ("exec", "-T", "-e", "NODE_TLS_REJECT_UNAUTHORIZED=0", "-e", "NODE_NO_WARNINGS=1")
    status, _, text = compose(*run, "fake", "node", "-e", script).partition(" ")
    return int(status), text


def control(**settings: int) -> dict[str, Any]:
    result: dict[str, Any] = json.loads(fetch("http://localhost:8000/control", settings)[1])
    return result


# ── 띄우기 ────────────────────────────────────────────────


def up() -> None:
    certs = RUN / "certs"
    certs.mkdir(parents=True, exist_ok=True)
    names = "DNS:opendart.fss.or.kr,DNS:nid.naver.com"
    openssl = ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "7"]
    openssl += ["-subj", "/CN=load", "-addext", f"subjectAltName={names}"]
    sh(*openssl, "-keyout", str(certs / "key.pem"), "-out", str(certs / "cert.pem"))
    (certs / "ca.pem").write_bytes((certs / "cert.pem").read_bytes())
    values = {
        "TIEOUT_DOMAIN": "tieout.internal",
        "POSTGRES_PASSWORD": secrets.token_hex(24),
        "TIEOUT_DB_PASSWORD": secrets.token_hex(24),
        "TIEOUT_WORKER_DB_PASSWORD": secrets.token_hex(24),
        "TIEOUT_TOKEN_KEY": secrets.token_urlsafe(32)[:43].replace("-", "a").replace("_", "b")
        + "=",
        "OPENDART_API_KEY": "0" * 40,
        "TIEOUT_NAVER_CLIENT_ID": "load",
        "TIEOUT_NAVER_CLIENT_SECRET": "load",
        "TIEOUT_MODEL": "local",
        "TIEOUT_MODEL_URL": "http://model.internal:8000/v1/chat/completions",
        "TIEOUT_MODEL_MONTHLY_USD": "1000",
        "TIEOUT_EXAMPLES": " ".join(EXAMPLES),
        "TIEOUT_CODE_WORKERS": os.environ.get("TIEOUT_CODE_WORKERS", "2"),
        "LOAD_CERTS": str(certs),
        "LOAD_FILINGS": str(FILINGS),
    }
    (RUN / "env").write_text("".join(f"{k}={v}\n" for k, v in values.items()))
    (certs / "trust.p12").unlink(missing_ok=True)
    keytool = "keytool -importcert -noprompt -storetype PKCS12 -storepass changeit -alias load"
    mount = ["-v", f"{certs}:/certs", "--user", "0", "--entrypoint", "sh"]
    sh("docker", "run", "--rm", *mount, "tieout-api", "-c",
       f"{keytool} -file /certs/cert.pem -keystore /certs/trust.p12")  # fmt: skip
    for path in certs.iterdir():
        path.chmod(0o644)
    compose("up", "-d", "--no-build")
    wait_until(lambda: fetch(SITE)[0] == 200, 60)
    wait_until(lambda: len(sql("SELECT 1 FROM verification")) >= len(EXAMPLES), 180)
    wait_until(lambda: sql("SELECT count(*) > 0 FROM company") == [["t"]], 60)
    print("띄움:", ", ".join(EXAMPLES))


def wait_until(ready: Callable[[], object], seconds: float) -> float:
    """걸린 시간. 넘기면 멈춘다."""
    started = time.monotonic()
    while not ready():
        if time.monotonic() - started > seconds:
            raise SystemExit(f"{seconds}초 안에 끝나지 않음")
        time.sleep(1)
    return time.monotonic() - started


# ── 재기 ──────────────────────────────────────────────────


class Sampler(threading.Thread):
    """몇 초마다 컨테이너의 CPU와 메모리, DB 연결 수, 대기열 길이를 적는다."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.samples: list[dict[str, Any]] = []
        self._done = threading.Event()

    def run(self) -> None:
        started = time.monotonic()
        while not self._done.is_set():
            sample: dict[str, Any] = {"at": round(time.monotonic() - started)}
            lines = sh("docker", "stats", "--no-stream", "--format", "{{json .}}").splitlines()
            for line in lines:
                row = json.loads(line)
                if name := re.fullmatch(r"tieout-load-(\w+)-\d", row["Name"]):
                    cpu = float(row["CPUPerc"].rstrip("%"))
                    sample[name[1]] = [cpu, _megabytes(row["MemUsage"])]
            try:
                counts = sql(
                    "SELECT (SELECT count(*) FROM pg_stat_activity WHERE datname = 'tieout'), "
                    "(SELECT count(*) FROM request WHERE state = 'QUEUED')"
                )
                sample["connections"], sample["queued"] = map(int, counts[0])
            except SystemExit:
                pass  # DB를 껐다 켜는 동안
            self.samples.append(sample)
            self._done.wait(2)

    def finish(self) -> list[dict[str, Any]]:
        self._done.set()
        self.join()
        return self.samples


def _megabytes(usage: str) -> float:
    number, unit = re.findall(r"([\d.]+)(\w+)", usage)[0]
    return round(float(number) * {"KiB": 1 / 1024, "MiB": 1, "GiB": 1024}.get(unit, 0), 1)


def k6(scenario: str, seconds: int) -> subprocess.Popen[str]:
    values = {
        "SCENARIO": scenario,
        "SECONDS": seconds,
        "SAME": SAME,
        "EXAMPLES": ",".join(EXAMPLES),
    }
    env = [part for name, value in values.items() for part in ("-e", f"{name}={value}")]
    command = [*COMPOSE, "run", "--rm", "-T", *env, "k6", "run", "-q", "/scenarios.js"]
    return subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def run(scenario: str) -> dict[str, Any]:
    control(dartDelay=300, dartStatus=200, modelDelay=1000, modelStatus=200)
    began = sql("SELECT now()")[0][0]
    sampler = Sampler()
    sampler.start()
    load = k6(scenario, SECONDS.get(scenario, 60))
    faults = break_things() if scenario == "faults" else []
    out, errors = load.communicate()
    if not out.startswith("{"):
        raise SystemExit(errors[-2000:])
    drained = wait_until(lambda: not sql(_WAITING), 1200)
    if scenario == "faults":
        faults += restart_things()
    result = {
        "scenario": scenario,
        "http": _http(json.loads(out)),
        "errors": sorted(set(re.findall(r'msg="?([^"\n]{0,160})', errors)))[:5],
        "drainedAfterSeconds": round(drained),
        "requests": requests_since(began),
        "faults": faults,
        "samples": sampler.finish(),
    }
    if scenario == "same":
        calls = control(dartDelay=300)["calls"]
        result["dartCalls"] = calls.get(f"document.xml {SAME}", 0)
    (RUN / f"{scenario}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))
    return result


_WAITING = "SELECT 1 FROM request WHERE state IN ('QUEUED', 'RUNNING') LIMIT 1"


def _http(summary: dict[str, Any]) -> dict[str, Any]:
    kept = {}
    for name, metric in summary["metrics"].items():
        if re.match(r"(http_req_(duration|failed)|checks|accepted|http_reqs|dropped)", name):
            values = {k: round(v, 4) for k, v in metric["values"].items()}
            passed = {k: v["ok"] for k, v in metric.get("thresholds", {}).items()}
            kept[name] = {**values, **({"thresholds": passed} if passed else {})}
    return kept


def requests_since(began: str) -> dict[str, Any]:
    """맡긴 검증이 끝날 때까지 걸린 시간(초). 기다린 시간과 검증한 시간을 합한 것이다."""
    rows = sql(
        "SELECT state, extract(epoch FROM finished_at - created_at), verification_id "
        f"FROM request WHERE created_at >= '{began}' ORDER BY 2"
    )
    times = [float(row[1]) for row in rows if row[1]]
    if not times:
        return {"count": len(rows)}
    states = [row[0] for row in rows]
    return {
        "count": len(rows),
        "states": {state: states.count(state) for state in set(states)},
        "results": len({row[2] for row in rows if row[2]}),
        "median": round(statistics.median(times), 1),
        "p95": round(times[int(len(times) * 0.95)], 1),
        "max": round(times[-1], 1),
    }


# ── 장애 ──────────────────────────────────────────────────


def add(count: int, with_model: bool = False) -> list[str]:
    query = (
        "INSERT INTO request (id, rcept_no, with_model) SELECT gen_random_uuid(), "
        f"'2026' || lpad((random() * 1e9)::bigint::text, 10, '0'), {with_model} "
        f"FROM generate_series(1, {count}) RETURNING id"
    )
    return [row[0] for row in sql(query) if len(row[0]) == 36]


def finished(ids: list[str]) -> list[list[str]] | None:
    listed = ",".join(f"'{number}'" for number in ids)
    rows = sql(
        "SELECT state, coalesce(failure, ''), coalesce(model_failure, '') FROM request "
        f"WHERE id IN ({listed}) AND state IN ('DONE', 'FAILED')"
    )
    return rows if len(rows) == len(ids) else None


def after_fault(name: str, ids: list[str], seconds: float) -> dict[str, Any]:
    took = wait_until(lambda: finished(ids), seconds)
    rows = finished(ids) or []
    answers = sorted({" / ".join(filter(None, row)) for row in rows})
    return {"fault": name, "seconds": round(took), "answers": answers}


def break_things() -> list[dict[str, Any]]:
    """보는 사람이 있는 동안 워커와 바깥 서비스를 망가뜨린다."""
    time.sleep(10)
    found = []
    ids = add(6)
    time.sleep(3)
    compose("kill", "-s", "SIGKILL", "worker")
    time.sleep(5)
    compose("up", "-d", "--no-build", "worker")
    found.append(after_fault("검증하던 워커를 강제로 끔", ids, 150))
    control(dartDelay=20_000)
    found.append(after_fault("OpenDART가 20초씩 늦음", add(2), 120))
    control(dartDelay=0, dartStatus=503)
    found.append(after_fault("OpenDART가 503을 냄", add(1), 120))
    control(dartDelay=300, dartStatus=200, modelStatus=503)
    found.append(after_fault("모델 서버가 503을 냄", add(1, with_model=True), 120))
    control(modelStatus=200)
    return found


def restart_things() -> list[dict[str, Any]]:
    """보는 사람이 없을 때 DB와 파일 읽는 서버를 껐다 켠다."""
    compose("restart", "db")
    took = wait_until(lambda: fetch(SITE)[0] == 200, 60)
    found = [{"fault": "DB를 다시 켬(조회)", "seconds": round(took), "answers": ["200"]}]
    found.append(after_fault("DB를 다시 켬(검증)", add(2), 90))
    return found


def main() -> None:
    for name in sys.argv[1:] or [""]:
        if name == "up":
            up()
        elif name == "down":
            compose("--profile", "k6", "down", "-v")
        elif name in ("usual", "rush", "same", "logins", "abuse", "faults", "soak"):
            result = run(name)
            print(
                json.dumps(
                    {k: v for k, v in result.items() if k != "samples"},
                    ensure_ascii=False,
                    indent=1,
                )
            )
            _print_usage(result["samples"])
        else:
            raise SystemExit(__doc__)


def _print_usage(samples: list[dict[str, Any]]) -> None:
    for name in ("proxy", "web", "api", "worker", "reader", "db"):
        rows = [sample[name] for sample in samples if name in sample]
        cpu, memory = [row[0] for row in rows], [row[1] for row in rows]
        print(f"{name}: CPU 평균 {statistics.mean(cpu):.0f}% 최대 {max(cpu):.0f}%", end=", ")
        print(f"메모리 처음 {memory[0]:.0f} 끝 {memory[-1]:.0f} 최대 {max(memory):.0f}MB")
    for name in ("connections", "queued"):
        print(name, "최대", max(sample.get(name, 0) for sample in samples))


if __name__ == "__main__":
    main()
