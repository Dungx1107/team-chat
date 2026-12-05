"""Một lượt đo chịu lỗi: tải người dùng thật (kịch bản session) + tạo sự cố đúng thời điểm.

    python run_fault.py --repo <thư mục mã nguồn> --label before|after --case H2 --users 500 --rep 1

Dòng thời gian (giây tính từ lúc Locust bắt đầu):
    0 ── 60 mọi người mở app ── 180 chat đều (mốc so sánh) ── 240 CÓ SỰ CỐ ── 360 phục hồi
Với H7/H7b sự cố không được gỡ (backend treo cho tới khi tự phục hồi hoặc hết giờ đo).

Ngoài Locust, một đầu dò gọi mỗi 1-2 giây bằng một user riêng (user cuối của tokens.csv,
không thuộc nhóm người dùng ảo) để thấy rõ từng thời điểm:
    health   GET /health                không dùng DB: có bị nghẽn theo không
    ready    GET /health/ready          (chỉ bản sau) trạng thái monitor
    rooms    GET /api/rooms             cần DB
    send     POST tin nhắn              chức năng chính
    group    POST /calls/group rồi POST /calls/{id}/sfu-session   bấm "gọi nhóm"

Chỉ chạy trên môi trường đo (docker-compose.bench.yml), không bao giờ trên Supabase.
"""
import argparse
import gzip
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]                      # repo đang chứa bộ đo này
LOCUSTFILE = ROOT / "benchmark" / "locustfile.py"
LK_BIN_DIR = ROOT / "benchmark" / "experiments" / "07_livekit_sfu" / "bin"
HOST = "http://localhost:8001"

ARRIVAL_S, FAULT_AT_S, FAULT_LEN_S, TOTAL_S = 60, 180, 60, 360
if os.environ.get("HM_QUICK"):  # chạy thử quy trình, không dùng làm số liệu
    ARRIVAL_S, FAULT_AT_S, FAULT_LEN_S, TOTAL_S = 20, 60, 30, 120
LATENCY_MS = 90                             # giống Supabase ở Seoul, như các thí nghiệm trước
ACTIVE_RATIO = "0.2"                        # 20% chat chủ động, 80% chủ yếu đọc
LOCUST_PROCS = 4
BACKEND_WORKERS = "4"

DB, BACKEND, LIVEKIT = "teamchat_bench_db", "teamchat_bench_backend", "team-chat-bench-livekit-1"
AUTOHEAL = "team-chat-bench-autoheal-1"
NETWORK = "team-chat-bench_default"


def sh(cmd, check=False, env=None, timeout=600):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=env, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(cmd)}\n{r.stdout}\n{r.stderr}")
    return r


def livekit_env():
    """Lấy LIVEKIT_* từ .env của repo chính để cả hai bản dùng cùng khóa; không in ra."""
    env = {**os.environ, "BENCH_WORKERS": BACKEND_WORKERS, "MSYS_NO_PATHCONV": "1"}
    dotenv = ROOT / ".env"
    if dotenv.exists():
        for line in dotenv.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\s*(LIVEKIT_API_KEY|LIVEKIT_API_SECRET|LIVEKIT_ROOM_PREFIX)\s*=\s*(.*)", line)
            if m:
                env[m.group(1)] = m.group(2).strip().strip('"')
    return env


# ---------------------------------------------------------------- chuẩn bị môi trường

def tc(args):
    return sh(["docker", "exec", DB, "tc", "qdisc"] + args)


def prepare(repo: Path, label: str, env: dict):
    compose = ["docker", "compose", "-f", str(repo / "docker-compose.bench.yml")]
    sh(["docker", "exec", DB, "sh", "-c", "command -v tc >/dev/null || apk add --no-cache -q iproute2-tc"])
    tc(["del", "dev", "eth0", "root"])
    sh(compose + ["--profile", "livekit", "up", "-d", "db", "redis", "livekit"], env=env, check=True)
    sh(compose + ["stop", "-t", "5", "backend"], env=env)
    sh(["docker", "exec", DB, "psql", "-U", "postgres", "-d", "teamchat_bench", "-qtAc",
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        "WHERE datname='teamchat_bench' AND pid <> pg_backend_pid()"])
    seed = sh(compose + ["run", "--rm", "backend", "python", "/benchmark/shared/seed_data.py"], env=env)
    if "XONG" not in seed.stdout:
        raise RuntimeError("seed lỗi:\n" + seed.stdout[-2000:] + seed.stderr[-2000:])
    sh(["docker", "exec", "teamchat_bench_redis", "redis-cli", "-n", "1", "FLUSHDB"])
    sh(compose + ["up", "-d", "--force-recreate", "backend"], env=env, check=True)
    if label == "after":
        sh(compose + ["--profile", "autoheal", "up", "-d", "autoheal"], env=env, check=True)
    else:
        sh(["docker", "stop", AUTOHEAL])
    for _ in range(90):
        if http("GET", "/health", timeout=3)[0] == 200:
            break
        time.sleep(2)
    else:
        raise RuntimeError("backend không lên")
    tc(["add", "dev", "eth0", "root", "netem", "delay", f"{LATENCY_MS}ms"])
    time.sleep(10)  # monitor (bản sau) chạy vài lượt, kết nối ổn định
    return compose


# ---------------------------------------------------------------- HTTP + đầu dò

def http(method, path, token=None, body=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(HOST + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            code, payload = r.status, r.read()
    except urllib.error.HTTPError as e:
        code, payload = e.code, e.read()
    except Exception as e:  # timeout, từ chối kết nối...
        code, payload = type(e).__name__, b""
    return code, (time.perf_counter() - t) * 1000, payload


class Probe:
    def __init__(self, chat_user, call_user, with_ready: bool):
        # Hai user ở hai phòng khác nhau: gửi tin và mở cuộc gọi nhóm cùng lúc trong CÙNG
        # một phòng gây deadlock DB có sẵn trong code (khóa users/rooms ngược thứ tự),
        # làm nhiễu số đo của đầu dò
        (self.token, self.room), (self.call_token, self.call_room) = chat_user, call_user
        self.records = []           # (nhãn, thời điểm bắt đầu, mã, ms)
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.jobs = [("health", 1.0, self.health), ("rooms", 1.0, self.rooms),
                     ("send", 2.0, self.send), ("group", 2.0, self.group)]
        if with_ready:
            self.jobs.append(("ready", 1.0, self.ready))

    def _rec(self, name, started, code, ms):
        with self.lock:
            self.records.append((name, round(started, 3), code, round(ms, 1)))

    def health(self):
        return http("GET", "/health")[:2]

    def ready(self):
        code, ms, payload = http("GET", "/health/ready", timeout=10)
        try:
            db = json.loads(payload)["components"]["database"]["status"]
            lk = json.loads(payload)["components"].get("livekit", {}).get("status")
            return f"{code}:{db}:{lk}", ms
        except Exception:
            return code, ms

    def rooms(self):
        return http("GET", "/api/rooms", self.token)[:2]

    def send(self):
        return http("POST", f"/api/rooms/{self.room}/messages", self.token, {"content": "probe"})[:2]

    def group(self):
        # Đúng hai bước frontend làm khi bấm gọi nhóm; thời gian là tổng hai bước
        code, ms, payload = http("POST", "/api/calls/group", self.call_token,
                                 {"room_id": self.call_room, "kind": "VIDEO"})
        if code != 201:
            return code, ms
        call_id = json.loads(payload)["id"]
        code2, ms2, _ = http("POST", f"/api/calls/{call_id}/sfu-session", self.call_token)
        return code2, ms + ms2

    def _loop(self, name, every, fn):
        nxt = time.time()
        while not self.stop.is_set():
            started = time.time()

            def run(started=started):
                code, ms = fn()
                self._rec(name, started, code, ms)

            threading.Thread(target=run, daemon=True).start()
            nxt += every
            self.stop.wait(max(0, nxt - time.time()))

    def start(self):
        for name, every, fn in self.jobs:
            threading.Thread(target=self._loop, args=(name, every, fn), daemon=True).start()


# ---------------------------------------------------------------- tài nguyên

PG_SAMPLE_SQL = """
SELECT json_build_object(
  'conns',     count(*),
  'active',    count(*) FILTER (WHERE state = 'active'),
  'idle_tx',   count(*) FILTER (WHERE state LIKE 'idle in transaction%'),
  'lock_wait', count(*) FILTER (WHERE wait_event_type = 'Lock'),
  'xact',      (SELECT xact_commit + xact_rollback FROM pg_stat_database WHERE datname = 'teamchat_bench'))
FROM pg_stat_activity
WHERE datname = 'teamchat_bench' AND backend_type = 'client backend' AND pid <> pg_backend_pid()
"""


class ResourceSampler:
    """Mỗi ~2 giây ghi CPU/RAM các container và tình trạng kết nối Postgres.

    Chạy ngoài container được đo. psql đi qua socket nội bộ của container DB nên vẫn đọc
    được cả khi mạng tới DB bị cắt (H2).
    """

    def __init__(self, every=2.0):
        self.every = every
        self.docker, self.pg = [], []   # (t, tên, cpu %, RAM MiB) / (t, {...})
        self.stop = threading.Event()

    def _docker_loop(self):
        while not self.stop.is_set():
            t = time.time()
            out = sh(["docker", "stats", "--no-stream", "--format", "{{.Name}},{{.CPUPerc}},{{.MemUsage}}",
                      BACKEND, DB, "teamchat_bench_redis"], timeout=30).stdout
            for line in out.splitlines():
                try:
                    name, cpu, mem = line.split(",")
                    self.docker.append((round(t, 1), name, float(cpu.rstrip("%")), _mib(mem.split("/")[0])))
                except ValueError:
                    pass
            self.stop.wait(max(0, t + self.every - time.time()))

    def _pg_loop(self):
        while not self.stop.is_set():
            t = time.time()
            r = sh(["docker", "exec", DB, "psql", "-U", "postgres", "-d", "teamchat_bench", "-qtAc", PG_SAMPLE_SQL],
                   timeout=30)
            try:
                self.pg.append((round(t, 1), json.loads(r.stdout.strip())))
            except ValueError:
                pass
            self.stop.wait(max(0, t + self.every - time.time()))

    def start(self):
        for fn in (self._docker_loop, self._pg_loop):
            threading.Thread(target=fn, daemon=True).start()


def _mib(s):
    m = re.match(r"\s*([\d.]+)\s*([KMG]i?B|B)", s)
    if not m:
        raise ValueError(s)
    scale = {"B": 1 / 2**20, "KiB": 1 / 1024, "KB": 1 / 1024, "MiB": 1, "MB": 1, "GiB": 1024, "GB": 1024}
    return round(float(m.group(1)) * scale[m.group(2)], 1)


# ---------------------------------------------------------------- sự cố

def backend_pids(env):
    out = sh(["docker", "exec", BACKEND, "sh", "-c",
              'for p in /proc/[0-9]*; do echo "${p#/proc/} $(cat $p/comm 2>/dev/null)"; done'], env=env).stdout
    procs = [line.split() for line in out.splitlines() if len(line.split()) == 2]
    master = [p for p, c in procs if c == "uvicorn"]
    workers = [p for p, c in procs if c.startswith("python")]
    return master, workers


def inject(case, env, marks):
    """Tạo sự cố; trả về hàm gỡ (None nếu sự cố không gỡ)."""
    marks["fault_start"] = time.time()
    if case == "H2":    # mạng tới DB đứt: gói tin DB gửi đi bị bỏ hết
        tc(["change", "dev", "eth0", "root", "netem", "delay", f"{LATENCY_MS}ms", "loss", "100%"])
        return lambda: tc(["change", "dev", "eth0", "root", "netem", "delay", f"{LATENCY_MS}ms"])
    if case == "H5":    # LiveKit chết (deploy, hết RAM)
        sh(["docker", "stop", "-t", "2", LIVEKIT])
        return lambda: sh(["docker", "start", LIVEKIT])
    if case in ("H7", "H7b"):  # backend treo: đóng băng toàn bộ / một worker
        master, workers = backend_pids(env)
        targets = master + workers if case == "H7" else workers[:1]
        marks["frozen_pids"] = targets
        sh(["docker", "exec", BACKEND, "sh", "-c", "kill -STOP " + " ".join(targets)])
        return None
    return lambda: None  # H0, H8: không có sự cố, vẫn đánh dấu cửa sổ để so sánh


# ---------------------------------------------------------------- bot gọi nhóm (H5)

def start_bots(env, run_id):
    names = []
    for i in range(2):  # 2 cuộc gọi nhóm 4 người đang diễn ra
        name = f"h5bots_{run_id}_{i}"
        sh(["docker", "run", "-d", "--name", name, "--network", NETWORK,
            "-v", f"{LK_BIN_DIR.as_posix()}:/opt/lk:ro", "debian:bookworm-slim",
            "/opt/lk/lk", "load-test", "--url", "http://livekit:7880",
            "--api-key", env.get("LIVEKIT_API_KEY", "teamchat-local"),
            "--api-secret", env.get("LIVEKIT_API_SECRET", ""),
            "--room", f"bench-h5-{i}", "--identity-prefix", f"h5c{i}",
            "--video-publishers", "4", "--subscribers", "0", "--video-resolution", "low",
            "--duration", f"{TOTAL_S}s"], env=env, check=True)
        names.append(name)
    return names


def stop_bots(names):
    logs = {}
    for n in names:
        r = sh(["docker", "logs", "--tail", "80", n])
        logs[n] = (r.stdout + r.stderr)[-6000:]
        st = sh(["docker", "inspect", "-f", "{{.State.Status}} exit={{.State.ExitCode}}", n]).stdout.strip()
        logs[n] = f"[{st}]\n" + logs[n]
        sh(["docker", "rm", "-f", n])
    return logs


# ---------------------------------------------------------------- Locust

def run_locust(users, tokens_file, samples_dir, log_path):
    base = {**os.environ, "BENCH_SCENARIO": "session", "BENCH_TOKENS": str(tokens_file),
            "BENCH_SKIP_SECONDS": "0", "BENCH_SAMPLES_DIR": samples_dir,
            "BENCH_WORKER_COUNT": str(LOCUST_PROCS), "BENCH_ACTIVE_RATIO": ACTIVE_RATIO,
            "PYTHONIOENCODING": "utf-8"}
    common = [sys.executable, "-m", "locust", "-f", str(LOCUSTFILE), "--host", HOST,
              "--headless", "--only-summary", "--loglevel", "ERROR"]
    load = ["-u", str(users), "-r", str(users / ARRIVAL_S), "-t", f"{TOTAL_S}s"]
    # Mỗi lượt một cổng riêng: cổng mặc định 5557 có thể còn bị giữ từ lượt trước
    port = str(random.randint(20000, 40000))
    log = open(log_path, "w", encoding="utf-8")
    master = subprocess.Popen(common + load + ["--master", "--expect-workers", str(LOCUST_PROCS),
                                               "--master-bind-port", port],
                              env={**base, "BENCH_WORKER_INDEX": "-1"}, stdout=log, stderr=log)
    workers = [subprocess.Popen(common + ["--worker", "--master-port", port],
                                env={**base, "BENCH_WORKER_INDEX": str(i)}, stdout=log, stderr=log)
               for i in range(LOCUST_PROCS)]
    return master, workers


# ---------------------------------------------------------------- một lượt

def run_one(repo: Path, label: str, case: str, users: int, rep: int, out_dir: Path):
    run_id = f"{case}_u{users}_{label}_r{rep}"
    out = out_dir / f"{run_id}.json"
    env = livekit_env()
    print(f"== {run_id} ({time.strftime('%H:%M:%S')}) chuẩn bị...", flush=True)
    prepare(repo, label, env)

    tokens_file = repo / "benchmark" / "shared" / "data" / "tokens.csv"
    rows = [ln.split(",") for ln in tokens_file.read_text(encoding="utf-8").strip().splitlines()[1:]]
    # Không thuộc người dùng ảo (Locust dùng tối đa 1000 user đầu)
    chat_user = (rows[1900][0], int(rows[1900][3]))   # user 1901, nhóm 39
    call_user = (rows[1999][0], int(rows[1999][3]))   # user 2000, nhóm 40

    commit = sh(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"]).stdout.strip()
    dirty = bool(sh(["git", "-C", str(repo), "status", "--porcelain", "--", "backend"]).stdout.strip())
    marks = {}
    bots = start_bots(env, run_id) if case == "H5" else []

    samples_dir = tempfile.mkdtemp(prefix="hm_")
    probe = Probe(chat_user, call_user, with_ready=(label == "after"))
    sampler = ResourceSampler()
    sampler.start()
    t0 = time.time()
    marks["t0"] = t0
    out_dir.mkdir(parents=True, exist_ok=True)
    master, workers = run_locust(users, tokens_file, samples_dir, out_dir / f"{run_id}_locust.log")
    probe.start()

    time.sleep(max(0, t0 + FAULT_AT_S - time.time()))
    print(f"   sự cố {case} lúc {time.strftime('%H:%M:%S')}", flush=True)
    undo = inject(case, env, marks)
    if undo is not None:
        time.sleep(max(0, marks["fault_start"] + FAULT_LEN_S - time.time()))
        undo()
        marks["fault_end"] = time.time()

    try:
        master.wait(timeout=TOTAL_S + 180)
    except subprocess.TimeoutExpired:
        master.kill()
    for w in workers:
        try:
            w.wait(timeout=90)
        except subprocess.TimeoutExpired:
            w.kill()
    marks["t_end"] = time.time()
    probe.stop.set()
    sampler.stop.set()
    time.sleep(31)  # chờ request đầu dò còn treo trả về (timeout 30 s)

    samples = []
    for f in Path(samples_dir).glob("samples_*.json"):
        samples += json.loads(f.read_text(encoding="utf-8"))
    shutil.rmtree(samples_dir, ignore_errors=True)
    # Locust không chạy, hoặc dừng giữa chừng (mẫu cuối cùng còn cách lúc kết thúc quá 30 s):
    # không lưu kết quả hỏng, để run_all thử lại
    last = max((s[0] for s in samples), default=t0)
    if len(samples) < users or marks["t_end"] - last > 30:
        tc(["del", "dev", "eth0", "root"])
        sh(["docker", "start", LIVEKIT])
        stop_bots(bots)
        raise RuntimeError(f"Locust chỉ ghi {len(samples)} request, mẫu cuối ở giây {last - t0:.0f}, "
                           f"xem {run_id}_locust.log")

    # Nhật ký: dòng đổi trạng thái của monitor, số lần container khởi động lại
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t0 - 5)) + "Z"
    logs = sh(["docker", "logs", "--timestamps", "--since", since, BACKEND]).stdout + \
        sh(["docker", "logs", "--timestamps", "--since", since, BACKEND]).stderr
    health_lines = [ln for ln in logs.splitlines() if "health:" in ln]
    state = sh(["docker", "inspect", "-f",
                "{{.State.StartedAt}} restarts={{.RestartCount}} health={{if .State.Health}}{{.State.Health.Status}}{{end}}",
                BACKEND]).stdout.strip()
    autoheal_log = sh(["docker", "logs", "--since", since, AUTOHEAL]).stdout[-3000:] if label == "after" else ""
    bot_logs = stop_bots(bots)

    # Dọn: gỡ mọi sự cố còn sót
    tc(["del", "dev", "eth0", "root"])
    sh(["docker", "start", LIVEKIT])
    if case in ("H7", "H7b"):
        sh(["docker", "exec", BACKEND, "sh", "-c", "kill -CONT " + " ".join(marks.get("frozen_pids", [])) + " 2>/dev/null"])

    result = {
        "run_id": run_id, "label": label, "case": case, "users": users, "rep": rep,
        "commit": commit, "dirty_backend": dirty, "marks": marks,
        "config": {"arrival_s": ARRIVAL_S, "fault_at_s": FAULT_AT_S, "fault_len_s": FAULT_LEN_S,
                   "total_s": TOTAL_S, "db_latency_ms": LATENCY_MS, "active_ratio": ACTIVE_RATIO,
                   "backend_workers": BACKEND_WORKERS, "locust_procs": LOCUST_PROCS},
        "probe": probe.records, "health_log": health_lines, "backend_state": state,
        "autoheal_log": autoheal_log, "bot_logs": bot_logs,
        "resources": {"docker": sampler.docker, "pg": sampler.pg},
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    with gzip.open(out_dir / f"{run_id}_samples.json.gz", "wt", encoding="utf-8") as f:
        json.dump(samples, f)
    out.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    print(f"   xong: {len(samples)} request Locust, {len(probe.records)} lượt đầu dò, "
          f"{len(health_lines)} dòng health, {state}", flush=True)
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser()
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--label", choices=["before", "after"], required=True)
    p.add_argument("--case", choices=["H0", "H2", "H5", "H7", "H7b", "H8"], required=True)
    p.add_argument("--users", type=int, required=True)
    p.add_argument("--rep", type=int, default=1)
    p.add_argument("--out-dir", type=Path, default=HERE / "results")
    a = p.parse_args()
    run_one(a.repo.resolve(), a.label, a.case, a.users, a.rep, a.out_dir)


if __name__ == "__main__":
    main()
