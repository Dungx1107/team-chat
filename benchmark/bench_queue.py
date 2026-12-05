#!/usr/bin/env python3
"""Đo hiệu năng và độ bền của hàng đợi tin nhắn (Queue-Based Load Leveling), so TRƯỚC / SAU khi dùng queue.

CHỈ chạy trên môi trường đo (docker-compose.bench.yml): công cụ từ chối chạy nếu container hoặc database
không có chữ "bench". Dữ liệu ghi vào Postgres local của môi trường đo (volume bench_pgdata); sau mỗi mức
công cụ tự XÓA các tin nó đã ghi (id > mốc ban đầu) và dọn khóa queue trên Redis đo. Xóa sạch hẳn môi trường:
    docker compose -f docker-compose.bench.yml down -v        # rồi up + seed lại

Mô hình tải (stress, vòng hở: người gửi KHÔNG chờ server nên server chậm không làm tải giảm):
  * Mỗi nhóm 50 user: 1 user "quan sát" (mở WebSocket, nghe cả 10 phòng của nhóm), 49 user còn lại là người gửi.
  * Mỗi người gửi POST /api/rooms/{phòng nhà}/messages theo quá trình Poisson, tốc độ đổi theo các PHA
    (--phases "tên:giây:tin/giây/người,..."). Mặc định base 20s @0.5 -> burst 30s @3 -> recover 20s @0.5.
  * Sau pha cuối công cụ KHÔNG dừng: đợi queue xả hết (tối đa --drain-s) để biết thời gian xả và số tin mất/trùng.

Chỉ số cho mỗi pha: tốc độ gửi/nhận (mẫu số cố định = thời lượng pha), mã trạng thái (201/202/429/503/...),
độ trễ POST, độ trễ đầu-cuối POST -> tin tới người quan sát (đã gồm thời gian chờ trong queue), và tốc độ
GHI VÀO DB (lấy mẫu sequence mỗi giây). Cả lượt: số tin DB đếm chính xác, MẤT (đã nhận mà không có trong DB),
TRÙNG (cùng nội dung ghi nhiều lần), thời gian xả, độ sâu queue đỉnh, kết nối Postgres đỉnh, số job
retry/dead/recovered (từ hash queue:messages:stats), CPU/RAM từng container.

Kiểm thử sự cố (--chaos): kill-worker (SIGKILL một worker uvicorn giữa lúc tải) | redis-restart.

Ví dụ (xem hướng dẫn đầy đủ trong câu trả lời):
  python benchmark/bench_queue.py run --variant A_no_queue --expect-queue off --backend-container teamchat_bench_backend \
      --redis-container teamchat_bench_redis --db-container teamchat_bench_db --users 100 300 500 --out .../A.json
  python benchmark/bench_queue.py compare A.json B.json C.json --out compare.md
Cần: pip install aiohttp psutil (và bench_pubsub.py cùng thư mục).
"""
import argparse
import asyncio
import csv
import json
import multiprocessing as mp
import os
import random
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_pubsub import ResourceMonitor, environment, event_name, run_cmd, stats  # noqa: E402

HERE = Path(__file__).resolve().parent
MARK = re.compile(r"bench\|([0-9a-f]{8})\|(\d+)\|(\d+)\|(\d+)\|(\d+\.\d+)")
OK_STATUS = (200, 201, 202)

DEPTH_LUA = ("local p=0 for _,k in ipairs(redis.call('KEYS',ARGV[1]..':processing*')) do p=p+redis.call('LLEN',k) end "
             "return {redis.call('LLEN',ARGV[1]), p, redis.call('ZCARD',ARGV[1]..':delayed'), redis.call('LLEN',ARGV[1]..':dead')}")
CLEAN_LUA = ("for _,k in ipairs({ARGV[1], ARGV[1]..':delayed', ARGV[1]..':dead', ARGV[1]..':stats'}) do redis.call('DEL',k) end "
             "for _,pat in ipairs({ARGV[1]..':processing*', ARGV[1]..':claim:*', ARGV[1]..':done:*'}) do "
             "for _,k in ipairs(redis.call('KEYS',pat)) do redis.call('DEL',k) end end return 1")


# ----------------------------------------------------------------------------------------
# Truy cập Postgres / Redis của môi trường đo (qua docker exec)
# ----------------------------------------------------------------------------------------
def psql(a, sql, timeout=60):
    return run_cmd(["docker", "exec", a.db_container, "psql", "-U", a.db_user, "-d", a.db_name,
                    "-t", "-A", "-F", ",", "-c", sql], timeout).strip()


def redis_cli(a, *args, timeout=20):
    return run_cmd(["docker", "exec", a.redis_container, "redis-cli", "-n", "1", *args], timeout).strip()

def to_ints(text, n):
    parts = re.findall(r"-?\d+", text or "")
    return [int(x) for x in parts[:n]] if len(parts) >= n else None


def queue_stats(a):
    lines = redis_cli(a, "HGETALL", f"{a.queue_name}:stats").split()
    return {lines[i]: int(lines[i + 1]) for i in range(0, len(lines) - 1, 2) if lines[i + 1].lstrip("-").isdigit()}


def backend_env(a):
    keys = ("ENABLE_MESSAGE_QUEUE", "MESSAGE_CONSUMER_CONCURRENCY", "MAX_QUEUE_SIZE", "RATE_LIMIT_MSG_PER_MINUTE",
            "ENABLE_REDIS_PUBSUB", "DB_POOL_SIZE", "DB_MAX_OVERFLOW", "MESSAGE_QUEUE_LEASE_SECONDS",
            "MESSAGE_QUEUE_MAX_ATTEMPTS", "MESSAGE_QUEUE_RETRY_BASE_SECONDS")
    try:
        envs = json.loads(run_cmd(["docker", "inspect", "-f", "{{json .Config.Env}}", a.backend_container], 20) or "[]")
    except Exception:
        envs = []
    out = {}
    for item in envs:
        k, _, v = item.partition("=")
        if k in keys:
            out[k] = v
    return out


def count_workers(a):
    out = run_cmd(["docker", "top", a.backend_container], 20)
    return sum("spawn_main" in line for line in out.splitlines()) or None


class Sampler(threading.Thread):
    """Mỗi --sample-s giây: độ sâu queue, số job đang xử lý/hẹn giờ/chết, sequence messages, số kết nối Postgres."""

    def __init__(self, a, seq_name):
        super().__init__(daemon=True)
        self.a, self.seq, self.rows, self.level, self.base = a, seq_name, [], None, 0
        self._halt = threading.Event()

    def run(self):
        while not self._halt.is_set():
            t0 = time.time()
            q = to_ints(redis_cli(self.a, "EVAL", DEPTH_LUA, "0", self.a.queue_name), 4)
            d = to_ints(psql(self.a, f"SELECT (SELECT last_value FROM {self.seq}), "
                                     f"(SELECT count(*) FROM pg_stat_activity WHERE datname='{self.a.db_name}')"), 2)
            if q and d:
                self.rows.append(dict(t=t0, level=self.level, queued=q[0], processing=q[1], delayed=q[2], dead=q[3],
                                      persisted_est=d[0] - self.base, db_conns=d[1]))
            self._halt.wait(max(0.0, self.a.sample_s - (time.time() - t0)))

    def stop(self):
        self._halt.set()

    def level_rows(self, level, t_a=None, t_b=None):
        return [r for r in self.rows if r["level"] == level and (t_a is None or r["t"] >= t_a) and (t_b is None or r["t"] <= t_b)]


def interp(rows, t):
    """Nội suy tuyến tính persisted_est tại thời điểm t."""
    if not rows:
        return None
    if t <= rows[0]["t"]:
        return rows[0]["persisted_est"]
    for r0, r1 in zip(rows, rows[1:]):
        if r0["t"] <= t <= r1["t"]:
            w = (t - r0["t"]) / max(1e-9, r1["t"] - r0["t"])
            return r0["persisted_est"] + w * (r1["persisted_est"] - r0["persisted_est"])
    return rows[-1]["persisted_est"]


def cleanup(a, seed_max_id):
    if a.keep_data:
        return
    psql(a, f"DELETE FROM {a.messages_table} WHERE id > {seed_max_id}", 300)
    redis_cli(a, "EVAL", CLEAN_LUA, "0", a.queue_name)


# ----------------------------------------------------------------------------------------
# Shard: một tiến trình giữ trọn một số nhóm (người gửi + người quan sát của nhóm đó)
# ----------------------------------------------------------------------------------------
_STOP = None
_DONE = None


def _init_shard(stop, done):
    global _STOP, _DONE
    _STOP, _DONE = stop, done


async def sleep_until(t):
    await asyncio.sleep(max(0.0, t - time.time()))


async def shard_main(cfg):
    run_id, phases = cfg["run_id"], cfg["phases"]
    sent, recv = {}, {}
    c = dict(obs_ok=0, obs_fail=0, obs_dropped=0, frames_total=0, frames_other=0, out_of_order=0)
    lag, post_tasks = [], []
    session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0))

    def phase_at(t):
        for i, p in enumerate(phases):
            if p["t0"] <= t < p["t1"]:
                return i, p
        return None, None

    async def heartbeat(ws):
        try:
            while True:
                await asyncio.sleep(cfg["ping_s"])
                await ws.send_str('{"action":"ping"}')
        except BaseException:
            return

    async def observer(u, rooms, delay):
        await asyncio.sleep(delay)
        ws = None
        try:
            ws = await asyncio.wait_for(session.ws_connect(cfg["ws_url"].replace("{token}", u["token"]),
                                                           heartbeat=None, max_msg_size=0), 30)
            for r in rooms:
                if cfg["subscribe_msg"]:
                    await ws.send_str(cfg["subscribe_msg"].replace("{room_id}", str(r)))
        except asyncio.CancelledError:
            raise
        except Exception:
            c["obs_fail"] += 1
            return
        c["obs_ok"] += 1
        hb, last = asyncio.create_task(heartbeat(ws)), {}
        try:
            async for msg in ws:
                now = time.time()
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                c["frames_total"] += 1
                m = MARK.search(msg.data)
                if not m or m.group(1) != run_id:
                    c["frames_other"] += 1
                    continue
                if cfg["event_name"] and event_name(msg.data) != cfg["event_name"]:
                    continue
                room, sender, seq = int(m.group(2)), int(m.group(3)), int(m.group(4))
                recv.setdefault((room, sender, seq), []).append(now)
                if seq < last.get((room, sender), 0):
                    c["out_of_order"] += 1
                last[(room, sender)] = max(seq, last.get((room, sender), 0))
            c["obs_dropped"] += 1
        except asyncio.CancelledError:
            raise
        except Exception:
            c["obs_dropped"] += 1
        finally:
            hb.cancel()
            try:
                await asyncio.wait_for(ws.close(), 2)
            except BaseException:
                pass

    async def do_post(rec, token, room, content):
        try:
            async with session.post(f"{cfg['host']}/api/rooms/{room}/messages", json={"content": content},
                                    headers={"Authorization": f"Bearer {token}"},
                                    timeout=aiohttp.ClientTimeout(total=cfg["post_timeout"])) as r:
                await r.read()
                rec["status"] = r.status
        except asyncio.TimeoutError:
            rec["status"] = "timeout"
        except Exception as e:
            rec["status"] = type(e).__name__
        rec["t_ack"] = time.time()

    async def sender(s):
        """Poisson thay đổi theo pha. Hết pha mà chưa tới lượt thì bắt đầu lại ở pha sau (đúng với quá trình không nhớ)."""
        await sleep_until(phases[0]["t0"])
        seq = 0
        while True:
            now = time.time()
            if now < phases[0]["t0"]:
                await sleep_until(phases[0]["t0"])
                continue
            i, p = phase_at(now)
            if p is None:
                return
            gap = random.expovariate(p["rate"]) if p["rate"] > 0 else float("inf")
            if now + gap >= p["t1"]:
                await asyncio.sleep(max(0.0, p["t1"] - now) + 1e-3)
                continue
            await asyncio.sleep(gap)
            now = time.time()
            seq += 1
            key = (s["room"], s["user_id"], seq)
            rec = {"t_send": now, "phase": i, "status": None, "t_ack": None}
            sent[key] = rec
            content = f"bench|{run_id}|{s['room']}|{s['user_id']}|{seq}|{now:.6f}"
            post_tasks.append(asyncio.create_task(do_post(rec, s["token"], s["room"], content)))

    async def lag_probe():
        while True:
            t = time.perf_counter()
            await asyncio.sleep(0.05)
            lag.append((time.perf_counter() - t - 0.05) * 1000)

    probe = asyncio.create_task(lag_probe())
    await sleep_until(cfg["t_connect_start"])
    obs = [asyncio.create_task(observer(g["observer"], g["rooms"], i / cfg["connect_rate"]))
           for i, g in enumerate(g for g in cfg["groups"] if g["observer"])]
    senders = [asyncio.create_task(sender(s)) for g in cfg["groups"] for s in g["senders"]]
    await asyncio.gather(*senders)
    await asyncio.gather(*post_tasks, return_exceptions=True)
    with _DONE.get_lock():
        _DONE.value += 1
    while not _STOP.is_set() and time.time() < cfg["t_obs_end"]:
        await asyncio.sleep(0.2)
    await asyncio.sleep(1.0)                      # chờ nốt vài frame cuối
    for t in obs + [probe]:
        t.cancel()
    await asyncio.gather(*obs, probe, return_exceptions=True)
    await session.close()

    records = []
    for key, rec in sent.items():
        if not phases[rec["phase"]]["counted"]:
            continue
        post_ms = (rec["t_ack"] - rec["t_send"]) * 1000 if rec["t_ack"] else None
        hits = recv.get(key)
        e2e = (min(hits) - rec["t_send"]) * 1000 if hits else None
        records.append((rec["phase"], rec["status"], post_ms, e2e, (len(hits) - 1) if hits else 0))
    return dict(records=records, counters=c, lag_ms=[round(x, 1) for x in lag])


def run_shard(cfg):
    return asyncio.run(shard_main(cfg))


# ----------------------------------------------------------------------------------------
# Kịch bản, sự cố, điều phối
# ----------------------------------------------------------------------------------------
def parse_phases(text):
    out = []
    for item in text.split(","):
        name, secs, rate = item.split(":")
        out.append(dict(name=name.strip(), seconds=float(secs), rate=float(rate)))
    return out


def build_plan(a, users, phases):
    groups = users // a.group_size
    senders = groups * (a.group_size - a.observers_per_group)
    return dict(users=users, groups=groups, senders=senders, observers=groups * a.observers_per_group,
                phases=[dict(name=p["name"], seconds=p["seconds"], rate_per_sender=p["rate"],
                             planned_msgs_per_s=round(senders * p["rate"], 1),
                             avg_msgs_per_user_per_min=round(senders * p["rate"] * 60 / users, 2)) for p in phases])


def chaos_action(a):
    if a.chaos == "kill-worker":
        code = ("import os,signal\nfor p in sorted(int(x) for x in os.listdir('/proc') if x.isdigit()):\n"
                "  try:\n    c=open('/proc/%d/cmdline'%p,'rb').read()\n  except Exception:\n    continue\n"
                "  if b'spawn_main' in c:\n    os.kill(p, signal.SIGKILL)\n    print(p)\n    break\n")
        return "kill-worker", run_cmd(["docker", "exec", a.backend_container, "python", "-c", code], 20)
    return "redis-restart", run_cmd(["docker", "restart", "-t", "0", a.redis_container], 60)


def preflight(a, rows):
    for label, name in (("backend", a.backend_container), ("redis", a.redis_container), ("db", a.db_container)):
        if not name or "bench" not in name:
            sys.exit(f"TỪ CHỐI: --{label}-container '{name}' phải là container môi trường đo (tên có chữ 'bench').")
    db = psql(a, "SELECT current_database()")
    if "bench" not in db:
        sys.exit(f"TỪ CHỐI: không đọc được database đo (psql trả '{db}'). Chỉ chạy trên database có chữ 'bench'.")
    if redis_cli(a, "PING") != "PONG":
        sys.exit("Không nói chuyện được với Redis đo (docker exec redis-cli PING).")
    env = backend_env(a)
    enabled = env.get("ENABLE_MESSAGE_QUEUE", "false").lower() in ("1", "true", "yes")
    if a.expect_queue and (a.expect_queue == "on") != enabled:
        sys.exit(f"TỪ CHỐI: bạn khai --expect-queue {a.expect_queue} nhưng backend đang chạy ENABLE_MESSAGE_QUEUE="
                 f"{env.get('ENABLE_MESSAGE_QUEUE', 'false')}. Dựng lại backend đúng cấu hình rồi chạy lại.")
    return env, enabled


def run_level(a, rows, users, phases_spec, sampler, monitor, seed_max_id, env_info):
    group_size, groups = a.group_size, users // a.group_size
    run_id = os.urandom(4).hex()
    cleanup(a, seed_max_id)
    base = to_ints(psql(a, f"SELECT last_value FROM {sampler.seq}"), 1)[0]
    sampler.level, sampler.base = users, base
    stats0 = queue_stats(a)

    shard_groups = []
    for g in range(groups):
        members = rows[g * group_size:(g + 1) * group_size]
        k = a.observers_per_group
        obs_members, send_members = members[group_size - k:], members[:group_size - k]
        first, last = int(members[0]["room_first"]), int(members[0]["room_last"])
        shard_groups.append(dict(
            rooms=list(range(first, last + 1)),
            observer=dict(user_id=int(obs_members[0]["user_id"]), token=obs_members[0]["token"]) if k else None,
            senders=[dict(user_id=int(m["user_id"]), token=m["token"], room=int(m["room_id"])) for m in send_members]))

    connect_s = groups / a.connect_rate
    t_connect = time.time() + 5
    t_send_start = t_connect + connect_s + 3
    phases, t = [], t_send_start
    for name, secs, rate, counted in [("warmup", a.warmup_s, phases_spec[0]["rate"], False)] + \
            [(p["name"], p["seconds"], p["rate"], True) for p in phases_spec]:
        phases.append(dict(name=name, rate=rate, t0=t, t1=t + secs, counted=counted))
        t += secs
    t_load_start, t_load_end, t_obs_end = phases[1]["t0"], phases[-1]["t1"], phases[-1]["t1"] + a.drain_s

    procs = max(1, min(a.procs, groups))
    cfgs = [dict(groups=shard_groups[i::procs], phases=phases, run_id=run_id, host=a.host, ws_url=a.ws_url,
                 subscribe_msg=a.subscribe_msg, event_name=a.event_name, post_timeout=a.post_timeout, ping_s=a.ping_s,
                 t_connect_start=t_connect, connect_rate=max(1.0, a.connect_rate / procs),
                 t_send_start=t_send_start, t_obs_end=t_obs_end) for i in range(procs)]
    cfgs = [c for c in cfgs if c["groups"]]

    chaos = {}
    if a.chaos != "none":
        def fire():
            kind, out = chaos_action(a)
            chaos.update(type=kind, at_s=round(time.time() - t_load_start, 1), output=(out or "")[:200])
        threading.Timer(max(0.0, t_load_start + a.chaos_at_s - time.time()), fire).start()

    monitor.level = users
    if a.inproc:
        stop, done = threading.Event(), type("C", (), {"value": 0, "get_lock": lambda s: threading.Lock()})()
        _init_shard(stop, done)
        results, threads = [], []
        for cfg in cfgs:
            th = threading.Thread(target=lambda cfg=cfg: results.append(run_shard(cfg)))
            th.start(); threads.append(th)
        ready, get = (lambda: not any(t.is_alive() for t in threads)), (lambda: results)
    else:
        ctx = mp.get_context("spawn")
        stop, done = ctx.Event(), ctx.Value("i", 0)
        pool = ctx.Pool(len(cfgs), initializer=_init_shard, initargs=(stop, done))
        res = pool.map_async(run_shard, cfgs)
        ready, get = res.ready, res.get

    t_drain_done, drained = None, False
    while not ready():
        time.sleep(0.5)
        now = time.time()
        if t_drain_done is None and now > t_load_end and done.value >= len(cfgs):
            tail = sampler.level_rows(users, t_load_end)[-3:]
            if len(tail) == 3 and all(r["queued"] == r["processing"] == r["delayed"] == 0 for r in tail):
                t_drain_done, drained = tail[0]["t"], True
                stop.set()
    parts = get()
    if not a.inproc:
        pool.close(); pool.join()
    if t_drain_done is None:
        t_drain_done = time.time()
    t_end = time.time()

    exact = to_ints(psql(a, f"SELECT count(*), count(DISTINCT content) FROM {a.messages_table} "
                            f"WHERE id > {base} AND content LIKE 'bench|{run_id}|%'", 300), 2) or [0, 0]
    stats1 = queue_stats(a)
    return dict(users=users, run_id=run_id, phases=phases, parts=parts, base=base, t_load_start=t_load_start,
                t_load_end=t_load_end, t_drain_done=t_drain_done, t_end=t_end, drained=drained, exact=exact,
                stats_delta={k: stats1.get(k, 0) - stats0.get(k, 0) for k in stats1}, chaos=chaos, sampler=sampler)


def summarize(a, plan, lv, monitor, env_info):
    phases, parts = lv["phases"], lv["parts"]
    if not parts:
        sys.exit("Không shard nào trả kết quả (tiến trình phát tải lỗi?). Xem thông báo lỗi phía trên.")
    records = [r for p in parts for r in p["records"]]
    counters = {k: sum(p["counters"][k] for p in parts) for k in parts[0]["counters"]}
    lag = stats([x for p in parts for x in p["lag_ms"]])
    rows = lv["sampler"].level_rows(lv["users"])
    out_phases, accepted_total, attempted_total, status_total = [], 0, 0, {}
    for i, ph in enumerate(phases):
        if not ph["counted"]:
            continue
        recs = [r for r in records if r[0] == i]
        secs = ph["t1"] - ph["t0"]
        st = {}
        for r in recs:
            st[str(r[1])] = st.get(str(r[1]), 0) + 1
            status_total[str(r[1])] = status_total.get(str(r[1]), 0) + 1
        ok = [r for r in recs if r[1] in OK_STATUS]
        accepted_total += len(ok); attempted_total += len(recs)
        p0, p1 = interp(rows, ph["t0"]), interp(rows, ph["t1"])
        delivered = [r[3] for r in ok if r[3] is not None]
        out_phases.append(dict(
            name=ph["name"], seconds=secs, rate_per_sender=ph["rate"], offered_per_s=round(len(recs) / secs, 1),
            accepted_per_s=round(len(ok) / secs, 1), error_pct=round(100 * (len(recs) - len(ok)) / len(recs), 2) if recs else 0.0,
            status=st, post_ms=stats([r[2] for r in ok if r[2] is not None]),
            e2e_ms=stats(delivered), observed_pct=round(100 * len(delivered) / len(ok), 1) if ok else None,
            persisted_per_s_est=round((p1 - p0) / secs, 1) if p0 is not None and p1 is not None else None))
    db_rows, db_distinct = lv["exact"]
    drain_s = round(lv["t_drain_done"] - lv["t_load_end"], 1)
    span = max(1e-9, lv["t_drain_done"] - lv["t_load_start"])
    obs_expected = accepted_total if counters["obs_ok"] else 0
    delivered_all = [r[3] for r in records if r[1] in OK_STATUS and r[3] is not None]
    sd = lv["stats_delta"]
    res_load = monitor.window(lv["t_load_start"], lv["t_load_end"])
    res_drain = monitor.window(lv["t_load_end"], lv["t_drain_done"])
    lv_rows_all = lv["sampler"].level_rows(lv["users"])
    result = dict(
        users=lv["users"], plan=plan, phases=out_phases,
        totals=dict(attempted=attempted_total, accepted=accepted_total, status=status_total),
        persistence=dict(db_rows=db_rows, accepted=accepted_total, lost=max(0, accepted_total - db_rows),
                         duplicates=db_rows - db_distinct, persisted_per_s_overall=round(db_rows / span, 1),
                         drained=lv["drained"], drain_s=drain_s),
        queue=dict(peak_queued=max([r["queued"] for r in lv_rows_all] or [0]), peak_processing=max([r["processing"] for r in lv_rows_all] or [0]),
                   peak_delayed=max([r["delayed"] for r in lv_rows_all] or [0]), dead_end=(lv_rows_all[-1]["dead"] if lv_rows_all else None),
                   server_counters=sd,
                   mean_enqueue_to_persist_ms=round(sd["latency_ms_sum"] / sd["latency_count"], 1) if sd.get("latency_count") else None),
        e2e_ms=stats(delivered_all),
        observer=dict(connected=counters["obs_ok"], failed=counters["obs_fail"], dropped=counters["obs_dropped"],
                      expected=obs_expected, received=len(delivered_all),
                      ratio=round(len(delivered_all) / obs_expected, 4) if obs_expected else None,
                      duplicate_frames=sum(r[4] for r in records), out_of_order=counters["out_of_order"],
                      frames_other=counters["frames_other"]),
        db=dict(max_connections=max([r["db_conns"] for r in lv_rows_all] or [0]),
                avg_connections=round(sum(r["db_conns"] for r in lv_rows_all) / len(lv_rows_all), 1) if lv_rows_all else None),
        generator=dict(loop_lag_p99_ms=lag.get("p99", 0), saturated=lag.get("p99", 0) > 100, procs=a.procs),
        resources=dict(load=res_load, drain=res_drain), chaos=lv["chaos"])
    result["diagnosis"] = diagnose(a, result, env_info)
    return result


def diagnose(a, r, env_info):
    h, p = [], r["persistence"]
    rate429 = max((ph["status"].get("429", 0) / max(1, sum(ph["status"].values())) for ph in r["phases"]), default=0)
    if rate429 > 0.01:
        h.append(f"{rate429:.0%} request bị 429: rate limit đang chặn tải thử. Thêm RATE_LIMIT_MSG_PER_MINUTE vào compose "
                 "(vd 100000) và dựng lại backend, nếu không bạn đang đo rate limiter chứ không phải queue.")
    if p["lost"] > 0:
        extra = " Redis không bật AOF nên khởi động lại Redis làm mất queue." if a.chaos == "redis-restart" and env_info.get("redis_appendonly") == "no" else ""
        h.append(f"MẤT {p['lost']} tin đã được server nhận (201/202) nhưng không có trong DB.{extra}")
    if p["duplicates"] > 0:
        h.append(f"TRÙNG {p['duplicates']} tin trong DB (cùng nội dung ghi nhiều lần): job bị xử lý lặp.")
    if not p["drained"]:
        h.append("Queue KHÔNG xả hết trong thời gian chờ: consumer chậm hơn tải, đã chết, hoặc job kẹt trong danh sách xử lý "
                 "(xem docker logs của backend và timeline.csv).")
    if r["queue"]["dead_end"]:
        h.append(f"Có {r['queue']['dead_end']} job trong danh sách chết (queue:messages:dead): xem lý do ở trường last_error.")
    if r["observer"]["out_of_order"] > 0:
        h.append(f"{r['observer']['out_of_order']} frame tới sai thứ tự (cùng người gửi, cùng phòng): consumer song song làm đảo "
                 "thứ tự commit; chỉ tin chỉ số này khi tốc độ mỗi người thấp.")
    if r["generator"]["saturated"]:
        h.append("MÁY PHÁT TẢI bị nghẽn (loop lag p99 > 100 ms): tăng --procs hoặc giảm --users; số liệu độ trễ không đáng tin.")
    if r["observer"]["connected"] == 0:
        h.append("Không WebSocket quan sát nào nối được: kiểm tra --ws-url/--subscribe-msg; chỉ số e2e và 'đã tới' không có.")
    peak = max(r["phases"], key=lambda x: x["rate_per_sender"])
    if peak["post_ms"].get("p95", 0) < 300 and r["e2e_ms"].get("p95", 0) > 3000:
        h.append(f"POST nhanh (p95 {peak['post_ms'].get('p95')} ms) nhưng tin tới người nhận chậm (e2e p95 {r['e2e_ms'].get('p95')} ms): "
                 "queue đang giấu quá tải sau lưng; thông lượng thật là tốc độ GHI DB, không phải tốc độ nhận.")
    return h


def write_md(path, a, env, plans, results):
    L = [f"# Đo queue tin nhắn: {a.variant}", "",
         f"- Ngày đo: {datetime.now(timezone.utc).isoformat(timespec='seconds')} · commit: {env.get('git_commit', '?')} · ghi chú: {a.note or '-'}",
         f"- Queue: **{'BẬT' if env.get('queue_enabled') else 'TẮT'}** · worker backend: **{env.get('workers_detected')}** · "
         f"cấu hình: `{env.get('backend_env')}` · Redis appendonly: `{env.get('redis_appendonly')}`",
         f"- Sự cố: {a.chaos} (tại giây {a.chaos_at_s} của tải)" if a.chaos != "none" else "- Không gây sự cố",
         "", "## Kịch bản (stress, vòng hở, Poisson)",
         f"- 1 người quan sát/nhóm nghe cả phòng, {a.group_size - a.observers_per_group} người gửi/nhóm vào phòng nhà; warmup {a.warmup_s}s không tính; "
         f"chờ xả tối đa {a.drain_s}s; POST timeout {a.post_timeout}s; dọn dữ liệu đo sau mỗi mức: {'không' if a.keep_data else 'có'}", "",
         "| User | Người gửi | Pha | Giây | Tin/giây/người | Tổng tin/giây (kế hoạch) | Tin/người/phút (TB mọi user) |", "|---|---|---|---|---|---|---|"]
    for pl in plans:
        for ph in pl["phases"]:
            L.append(f"| {pl['users']} | {pl['senders']} | {ph['name']} | {ph['seconds']} | {ph['rate_per_sender']} | "
                     f"{ph['planned_msgs_per_s']} | {ph['avg_msgs_per_user_per_min']} |")
    for r in results:
        L += ["", f"## {r['users']} người dùng", "",
              "| Pha | Gửi/s | Nhận(2xx)/s | Lỗi % | POST p50/p95/p99 (ms) | e2e p50/p95/p99 (ms) | Ghi DB/s (ước) | Mã trạng thái |", "|---|---|---|---|---|---|---|---|"]
        for ph in r["phases"]:
            pm, em = ph["post_ms"], ph["e2e_ms"]
            L.append(f"| {ph['name']} | {ph['offered_per_s']} | {ph['accepted_per_s']} | {ph['error_pct']} | "
                     f"{pm.get('p50', '-')}/{pm.get('p95', '-')}/{pm.get('p99', '-')} | {em.get('p50', '-')}/{em.get('p95', '-')}/{em.get('p99', '-')} | "
                     f"{ph['persisted_per_s_est']} | {ph['status']} |")
        p, q, o, d = r["persistence"], r["queue"], r["observer"], r["db"]
        L += ["", f"- **DB**: {p['db_rows']} tin (đã nhận {p['accepted']}) · MẤT {p['lost']} · TRÙNG {p['duplicates']} · ghi trung bình {p['persisted_per_s_overall']}/s",
              f"- **Xả queue**: {'xong' if p['drained'] else 'KHÔNG xong'} sau {p['drain_s']}s kể từ hết tải · độ sâu đỉnh {q['peak_queued']} "
              f"(đang xử lý {q['peak_processing']}, hẹn giờ {q['peak_delayed']}) · danh sách chết {q['dead_end']} · độ trễ enqueue→ghi TB {q['mean_enqueue_to_persist_ms']} ms",
              f"- **Bộ đếm server**: {q['server_counters']}",
              f"- **Người quan sát**: {o['connected']} nối · nhận {o['received']}/{o['expected']} · frame trùng {o['duplicate_frames']} · sai thứ tự {o['out_of_order']}",
              f"- **Postgres**: kết nối đỉnh {d['max_connections']} (TB {d['avg_connections']})",
              f"- **Sự cố**: {r['chaos'] or 'không'}"]
        L += ["", "| Giai đoạn | Nguồn | CPU TB | CPU max | RAM max (MB) |", "|---|---|---|---|---|"]
        for stage in ("load", "drain"):
            for src, v in r["resources"][stage].items():
                L.append(f"| {stage} | {src} | {v['cpu_avg_pct']}% | {v['cpu_max_pct']}% | {v['mem_max_mb']} |")
        for hint in r["diagnosis"]:
            L.append(f"\n> **Chẩn đoán ({r['users']} user):** {hint}")
    Path(path).write_text("\n".join(L) + "\n", encoding="utf-8")


def cmd_run(a):
    a.phases = parse_phases(a.phases_text)
    if not a.ws_url:
        a.ws_url = a.host.replace("http", "ws", 1) + "/ws?token={token}"
    if not a.tokens.exists():
        sys.exit(f"Chưa có {a.tokens} -- chạy seed_data.py trước")
    rows = list(csv.DictReader(open(a.tokens, encoding="utf-8")))
    steps = [u for u in a.users if u % a.group_size == 0 and u <= len(rows)]
    if steps != a.users:
        print(f"-> Bỏ các mức không chia hết cho {a.group_size} hoặc vượt {len(rows)} user: {sorted(set(a.users) - set(steps))}")
    benv, enabled = preflight(a, rows)
    seed_max = to_ints(psql(a, f"SELECT coalesce(max(id),0) FROM {a.messages_table}"), 1)[0]
    seq = psql(a, f"SELECT pg_get_serial_sequence('{a.messages_table}','id')")
    if not seq:
        sys.exit(f"Không tìm thấy sequence của bảng {a.messages_table} (dùng --messages-table nếu tên khác).")
    filters = [x for x in a.containers.split(",") if x]
    env = environment(filters, a.backend_workers)
    env.update(queue_enabled=enabled, backend_env=benv, workers_detected=count_workers(a),
               redis_appendonly=(redis_cli(a, "CONFIG", "GET", "appendonly").split() + ["?", "?"])[1])
    peak_rate = max(p["rate"] for p in a.phases)
    limit = int(benv.get("RATE_LIMIT_MSG_PER_MINUTE", 60))
    if limit < peak_rate * 60:
        print(f"!! Rate limit {limit} tin/phút/user < tốc độ gửi đỉnh {peak_rate * 60:.0f} tin/phút/user: sẽ có nhiều 429. "
              "Thêm RATE_LIMIT_MSG_PER_MINUTE vào environment của backend trong compose rồi dựng lại.", flush=True)
    plans = [build_plan(a, u, a.phases) for u in steps]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    md = a.out.with_suffix(".md")
    write_md(md, a, env, plans, [])
    print(md.read_text(encoding="utf-8"), flush=True)

    monitor = ResourceMonitor(a.res_interval, filters, not a.no_docker_stats)
    monitor.start()
    sampler = Sampler(a, seq)
    sampler.start()
    results, levels = [], []
    for i, (u, plan) in enumerate(zip(steps, plans)):
        if i:
            time.sleep(a.rest_s)
        print(f"\n===== {a.variant}: {u} người dùng =====", flush=True)
        lv = run_level(a, rows, u, a.phases, sampler, monitor, seed_max, env)
        r = summarize(a, plan, lv, monitor, env)
        results.append(r); levels.append(lv)
        for ph in r["phases"]:
            print(f"-> [{ph['name']}] gửi {ph['offered_per_s']}/s nhận {ph['accepted_per_s']}/s lỗi {ph['error_pct']}% | POST p95 {ph['post_ms'].get('p95')} ms | "
                  f"e2e p95 {ph['e2e_ms'].get('p95')} ms | ghi DB ~{ph['persisted_per_s_est']}/s", flush=True)
        p = r["persistence"]
        print(f"-> DB {p['db_rows']}/{p['accepted']} tin · mất {p['lost']} · trùng {p['duplicates']} · xả {'xong' if p['drained'] else 'KHÔNG xong'} sau {p['drain_s']}s · "
              f"queue đỉnh {r['queue']['peak_queued']} · Postgres đỉnh {r['db']['max_connections']} kết nối", flush=True)
        for hint in r["diagnosis"]:
            print(f"   ! {hint}", flush=True)
    monitor.stop(); sampler.stop()
    cleanup(a, seed_max)

    report = dict(variant=a.variant, note=a.note, finished_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  scenario=dict(phases=a.phases, group_size=a.group_size, observers_per_group=a.observers_per_group, warmup_s=a.warmup_s,
                                drain_s=a.drain_s, post_timeout_s=a.post_timeout, arrival_model="poisson, open-loop, tốc độ đổi theo pha",
                                chaos=a.chaos, chaos_at_s=a.chaos_at_s, event_name=a.event_name, procs=a.procs),
                  environment=env, results=results)
    a.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    with open(a.out.with_suffix(".resources.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["t", "level", "source", "cpu_pct", "mem_mb", "net_rx", "net_tx"])
        w.writeheader(); w.writerows(monitor.rows)
    with open(a.out.with_suffix(".timeline.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["users", "t_rel_s", "phase", "queued", "processing", "delayed", "dead", "persisted_est", "db_connections"])
        for lv in levels:
            for row in lv["sampler"].level_rows(lv["users"]):
                ph = next((p["name"] for p in lv["phases"] if p["t0"] <= row["t"] < p["t1"]), "drain" if row["t"] >= lv["t_load_end"] else "pre")
                w.writerow([lv["users"], round(row["t"] - lv["t_load_start"], 1), ph, row["queued"], row["processing"], row["delayed"],
                            row["dead"], row["persisted_est"], row["db_conns"]])
    write_md(md, a, env, plans, results)
    print(f"\n=== XONG! {a.out} | {md} | .resources.csv | .timeline.csv ===")


def cmd_compare(a):
    rows = []
    for f in a.files:
        d = json.loads(Path(f).read_text(encoding="utf-8"))
        for r in d["results"]:
            peak = max(r["phases"], key=lambda x: x["rate_per_sender"])
            cpu = {k: v["cpu_avg_pct"] for k, v in r["resources"]["load"].items() if "backend" in k}
            rows.append((r["users"], d["variant"], peak, r, cpu))
    rows.sort(key=lambda x: (x[0], x[1]))
    L = ["# So sánh các biến thể (pha tải đỉnh)", "",
         "| User | Biến thể | Gửi/s | Nhận 2xx/s | Lỗi % | POST p95 (ms) | e2e p95 (ms) | e2e p99 (ms) | Ghi DB/s (TB) | Xả (s) | Queue đỉnh | Mất | Trùng | Chết | PG đỉnh | CPU backend TB |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for u, v, peak, r, cpu in rows:
        p, q = r["persistence"], r["queue"]
        L.append(f"| {u} | {v} | {peak['offered_per_s']} | {peak['accepted_per_s']} | {peak['error_pct']} | {peak['post_ms'].get('p95', '-')} | "
                 f"{r['e2e_ms'].get('p95', '-')} | {r['e2e_ms'].get('p99', '-')} | {p['persisted_per_s_overall']} | "
                 f"{p['drain_s'] if p['drained'] else 'không xả hết'} | {q['peak_queued']} | {p['lost']} | {p['duplicates']} | {q['dead_end']} | "
                 f"{r['db']['max_connections']} | {', '.join(f'{x}%' for x in cpu.values()) or '-'} |")
    text = "\n".join(L) + "\n"
    print(text)
    if a.out:
        a.out.write_text(text, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="chạy một lượt đo")
    r.add_argument("--variant", required=True); r.add_argument("--out", required=True, type=Path); r.add_argument("--note", default="")
    r.add_argument("--expect-queue", choices=["on", "off"], help="khai bạn nghĩ queue đang bật/tắt; sai với backend thật thì từ chối chạy")
    r.add_argument("--backend-container", default="teamchat_bench_backend"); r.add_argument("--redis-container", default="teamchat_bench_redis")
    r.add_argument("--db-container", default="teamchat_bench_db"); r.add_argument("--db-user", default="postgres")
    r.add_argument("--db-name", default="teamchat_bench"); r.add_argument("--messages-table", default="messages")
    r.add_argument("--queue-name", default="queue:messages"); r.add_argument("--containers", default="bench")
    r.add_argument("--backend-workers", type=int, default=None)
    r.add_argument("--users", type=int, nargs="+", default=[100, 300, 500])
    r.add_argument("--phases", dest="phases_text", default="base:20:0.5,burst:30:3,recover:20:0.5",
                   help='"tên:giây:tin/giây/người,..."; đây là mức STRESS, hạ số xuống để đo mức bình thường')
    r.add_argument("--warmup-s", type=float, default=10); r.add_argument("--drain-s", type=float, default=180)
    r.add_argument("--rest-s", type=float, default=10); r.add_argument("--observers-per-group", type=int, default=1)
    r.add_argument("--group-size", type=int, default=50); r.add_argument("--procs", type=int, default=min(4, os.cpu_count() or 1))
    r.add_argument("--host", default=os.getenv("BENCH_HOST", "http://localhost:8001")); r.add_argument("--ws-url", default=None)
    r.add_argument("--subscribe-msg", default='{"action":"subscribe","room_id":{room_id}}')
    r.add_argument("--event-name", default="message.created"); r.add_argument("--ping-s", type=float, default=30)
    r.add_argument("--connect-rate", type=float, default=100); r.add_argument("--post-timeout", type=float, default=30)
    r.add_argument("--chaos", choices=["none", "kill-worker", "redis-restart"], default="none")
    r.add_argument("--chaos-at-s", type=float, default=25, help="giây tính từ lúc bắt đầu các pha được tính")
    r.add_argument("--sample-s", type=float, default=1.0); r.add_argument("--res-interval", type=float, default=2)
    r.add_argument("--no-docker-stats", action="store_true"); r.add_argument("--keep-data", action="store_true", help="không xóa tin đo sau mỗi mức")
    r.add_argument("--inproc", action="store_true", help=argparse.SUPPRESS)
    r.add_argument("--tokens", type=Path, default=HERE / "shared" / "data" / "tokens.csv")
    c = sub.add_parser("compare", help="so sánh nhiều tệp kết quả"); c.add_argument("files", nargs="+"); c.add_argument("--out", type=Path)
    a = ap.parse_args()
    cmd_run(a) if a.cmd == "run" else cmd_compare(a)


if __name__ == "__main__":
    main()