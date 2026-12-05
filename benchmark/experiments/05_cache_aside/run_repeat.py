"""Đo lặp Cache-Aside (mục 4.7, 4.8 của README): mỗi lượt độc lập, một mức tải.

    python run_repeat.py --repo <mã nguồn cần đo> --plan scan
    python run_repeat.py --repo ... --plan repeat --levels 800 900 2000
    python run_repeat.py --repo ... --plan peak

Khác lần đo cũ (run_session.sh):
- Mỗi lượt: seed lại, xóa Redis, dựng lại backend, chạy MỘT mức tải. Lần cũ chạy nối tiếp
  100 -> 2000 trên cùng một backend nên mức sau chịu ảnh hưởng của mức trước.
- Bật/tắt cache chạy xen kẽ ngay cạnh nhau; đổi thứ tự giữa các mức.
- Ghi thêm cơ chế: số truy vấn DB (pg_stat_statements), kết nối DB, CPU/RAM, lỗi chờ pool
  trong log backend, CPU của chính Locust (máy đo có bị quá tải không).
- Lượt hỏng (Locust không chạy, máy dừng giữa chừng) không được lưu; chạy lại là tiếp tục.

Kế hoạch:
    scan    mỗi mức 1 lần: 500 600 700 800 900 1000 1250 1500 1750 2000
    repeat  lần 2, 3 cho các mức chọn sau khi xem scan (quanh ngưỡng + 2000)
    peak    giờ cao điểm: 1000 người mở app trong 15 s rồi dùng 120 s, 3 lần

Dùng lại phần chuẩn bị môi trường và Locust của thí nghiệm 10 (run_fault.py).
Chỉ chạy trên môi trường đo (docker-compose.bench.yml, Postgres local), không chạm Supabase.
"""
import argparse
import ctypes
import gzip
import json
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "10_health_monitoring"))
import run_fault as rf  # noqa: E402

OUT = HERE / "results" / "repeat"
SCAN_LEVELS = [500, 600, 700, 800, 900, 1000, 1250, 1500, 1750, 2000]
PLANS = {  # tên: (thời gian mở app, tổng thời gian)
    "steady": (60, 300),
    "peak": (15, 135),
}


class LocustCpu:
    """CPU của các tiến trình Locust và của cả máy, mỗi 2 giây."""

    def __init__(self, procs):
        self.procs = [psutil.Process(p.pid) for p in procs]
        self.rows = []  # (t, locust % một nhân, máy %)
        self.stop = threading.Event()

    def _loop(self):
        for p in self.procs:
            p.cpu_percent(None)
        psutil.cpu_percent(None)
        while not self.stop.wait(2):
            total = 0.0
            for p in self.procs:
                try:
                    total += p.cpu_percent(None)
                except psutil.Error:
                    pass
            self.rows.append((round(time.time(), 1), round(total, 1), psutil.cpu_percent(None)))

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()


def pg(sql):
    return rf.sh(["docker", "exec", rf.DB, "psql", "-U", "postgres", "-d", "teamchat_bench", "-qtAc", sql]).stdout.strip()


def run_one(repo: Path, cache: bool, users: int, plan: str, rep: int):
    label = "on" if cache else "off"
    run_id = f"R_{plan}_u{users}_{label}_r{rep}"
    arrival, total = PLANS[plan]
    rf.ARRIVAL_S, rf.TOTAL_S = arrival, total  # run_locust đọc hai biến này
    env = rf.livekit_env()
    env.update({"BENCH_CACHE_ENABLED": "true" if cache else "false", "BENCH_CACHE_BACKEND": "redis",
                "BENCH_CACHE_TTL": "60"})
    print(f"== {run_id} ({time.strftime('%H:%M:%S')}) chuẩn bị...", flush=True)
    rf.prepare(repo, "before", env)  # "before": không bật autoheal
    pg("SELECT pg_stat_statements_reset()")

    tokens_file = repo / "benchmark" / "shared" / "data" / "tokens.csv"
    commit = rf.sh(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"]).stdout.strip()
    samples_dir = tempfile.mkdtemp(prefix="ca_")
    sampler = rf.ResourceSampler()
    sampler.start()
    t0 = time.time()
    OUT.mkdir(parents=True, exist_ok=True)
    master, workers = rf.run_locust(users, tokens_file, samples_dir, OUT / f"{run_id}_locust.log")
    lcpu = LocustCpu([master] + workers)
    lcpu.start()
    try:
        master.wait(timeout=total + 180)
    except Exception:
        master.kill()
    for w in workers:
        try:
            w.wait(timeout=90)
        except Exception:
            w.kill()
    t_end = time.time()
    sampler.stop.set()
    lcpu.stop.set()

    samples = []
    for f in Path(samples_dir).glob("samples_*.json"):
        samples += json.loads(f.read_text(encoding="utf-8"))
    shutil.rmtree(samples_dir, ignore_errors=True)
    # Lượt hỏng: Locust không chạy, hoặc máy dừng giữa chừng (lượt dài bất thường)
    if len(samples) < users or t_end - t0 > total + 120:
        raise RuntimeError(f"lượt hỏng: {len(samples)} request, dài {t_end - t0:.0f} s")

    calls = pg("SELECT coalesce(sum(calls), 0) FROM pg_stat_statements WHERE query NOT ILIKE '%pg_stat%'")
    top = pg("SELECT json_agg(x) FROM (SELECT left(query, 90) q, calls, round(total_exec_time) ms "
             "FROM pg_stat_statements ORDER BY calls DESC LIMIT 8) x")
    _, _, health = rf.http("GET", "/health", timeout=10)
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t0 - 5)) + "Z"
    r = rf.sh(["docker", "logs", "--since", since, rf.BACKEND])
    logs = r.stdout + r.stderr
    log_counts = {
        "pool_timeout": len(re.findall(r"QueuePool limit", logs)),
        "deadlock": len(re.findall(r"DeadlockDetected", logs)),
        "http_500": len(re.findall(r'" 500 ', logs)),
        "http_429": len(re.findall(r'" 429 ', logs)),
    }
    rf.tc(["del", "dev", "eth0", "root"])

    result = {
        "run_id": run_id, "plan": plan, "users": users, "cache": cache, "rep": rep, "commit": commit,
        "marks": {"t0": t0, "t_end": t_end},
        "config": {"arrival_s": arrival, "total_s": total, "db_latency_ms": rf.LATENCY_MS,
                   "active_ratio": rf.ACTIVE_RATIO, "backend_workers": rf.BACKEND_WORKERS,
                   "locust_procs": rf.LOCUST_PROCS, "cache_ttl_s": 60},
        "db_calls": int(calls or 0), "db_top": json.loads(top) if top else [],
        "health": json.loads(health) if health else None, "log_counts": log_counts,
        "resources": {"docker": sampler.docker, "pg": sampler.pg}, "locust_cpu": lcpu.rows,
    }
    with gzip.open(OUT / f"{run_id}_samples.json.gz", "wt", encoding="utf-8") as f:
        json.dump(samples, f)
    (OUT / f"{run_id}.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    print(f"   xong: {len(samples)} request, {int(calls or 0)} truy vấn DB, log {log_counts}", flush=True)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser()
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--plan", choices=["scan", "repeat", "peak"], required=True)
    p.add_argument("--levels", type=int, nargs="*")
    a = p.parse_args()
    try:  # máy không ngủ trong lúc đo
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
    except Exception:
        pass

    todo = []
    if a.plan == "scan":
        for i, u in enumerate(a.levels or SCAN_LEVELS):
            order = (False, True) if i % 2 == 0 else (True, False)
            todo += [("steady", u, c, 1) for c in order]
    elif a.plan == "repeat":
        for rep in (2, 3):
            for i, u in enumerate(a.levels):
                order = (False, True) if (i + rep) % 2 == 0 else (True, False)
                todo += [("steady", u, c, rep) for c in order]
    else:
        for rep in (1, 2, 3):
            order = (False, True) if rep % 2 else (True, False)
            todo += [("peak", 1000, c, rep) for c in order]
    todo = [t for t in todo if not (OUT / f"R_{t[0]}_u{t[1]}_{'on' if t[2] else 'off'}_r{t[3]}.json").exists()]
    print(f"{len(todo)} lượt cần chạy", flush=True)
    for i, (plan, users, cache, rep) in enumerate(todo, 1):
        print(f"[{i}/{len(todo)}]", end=" ", flush=True)
        for attempt in (1, 2):
            try:
                run_one(a.repo.resolve(), cache, users, plan, rep)
                break
            except Exception:
                traceback.print_exc()
                print(f"   lượt lỗi (lần {attempt}), thử lại sau 30 s", flush=True)
                time.sleep(30)
    print(f"XONG ({time.strftime('%H:%M:%S')})", flush=True)


if __name__ == "__main__":
    main()
