#!/usr/bin/env python3
"""Đo hiệu quả đẩy sự kiện realtime (WebSocket fan-out + Redis Pub/Sub) của team-chat.

Khác run_load.py (Locust, chỉ HTTP, KHÔNG mở WebSocket nên không ai nhận tin), công cụ này
mở THẬT mỗi user một WebSocket, subscribe phòng, rồi cho một số user gửi tin bằng
POST /api/rooms/{id}/messages. Trong nội dung tin có "dấu" (run, phòng, người gửi, số thứ tự,
giờ gửi); mọi WebSocket nhận được tin sẽ tìm dấu đó trong frame -> không cần biết tên event.

Chỉ số chính cho mỗi mức người dùng:
  - delivery.ratio     tỉ lệ (tin, người nhận) thực sự nhận được / kỳ vọng   (code cũ + nhiều worker -> ~1/W)
  - delivery.dup_ratio tỉ lệ frame trùng                                    (lộ lỗi gửi 2 lần)
  - e2e_ms             từ lúc gửi POST đến lúc từng người nhận thấy frame
  - fanout_spread_ms   người nhận đầu -> người nhận cuối của cùng một tin
  - post               độ trễ/lỗi của chính request POST (tách khỏi pub/sub)
  - resources          CPU/RAM/mạng từng container + máy host, trong đúng cửa sổ đo
  - redis              số lệnh, byte vào/ra của Redis trong cửa sổ đo (nếu --redis-container)

Mô hình tải (vòng hở): người gửi gửi theo quá trình Poisson với tốc độ cố định, KHÔNG chờ
server trả lời -> server chậm không làm tải giảm theo (tránh coordinated omission).
Tin gửi trong warmup không tính; tin gửi trong cửa sổ đo được chờ thêm --drain-s để nhận nốt,
tin chưa nhận sau đó tính là mất (không bị bỏ sót như request treo của Locust).

Ví dụ:
  # 0) thử nhanh 1 nhóm, xem công cụ nói gì (đọc phần 'chẩn đoán')
  python benchmark/bench_pubsub.py --variant smoke --steps 50 --hold-s 15 --out /tmp/smoke.json
  # 1) code cũ (không Redis), 1 rồi 4 worker
  python benchmark/bench_pubsub.py --variant old-no-redis --backend-workers 4 --out .../old_w4.json
  # 2) code mới (Redis), 1/2/4/8 worker, ghi cả tài nguyên Redis
  python benchmark/bench_pubsub.py --variant redis-pubsub --backend-workers 4 \
      --redis-container team-chat-redis-1 --containers backend,redis,db --out .../redis_w4.json

Cần: pip install aiohttp psutil.  Linux/macOS: ulimit -n 65535 trước khi đo 1000+ người.
"""
import argparse
import asyncio
import csv
import json
import multiprocessing as mp
import os
import platform
import random
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import aiohttp

try:
    import psutil
except ImportError:  # vẫn chạy được, chỉ thiếu CPU/RAM của host
    psutil = None

HERE = Path(__file__).resolve().parent

# ----------------------------------------------------------------------------------------
# Kịch bản mẫu. Mọi số đều ghi vào tệp kết quả; sửa bằng --rooms-per-group, --senders-per-room,
# --msgs-per-sender-min.  Mỗi nhóm = 50 user; TẤT CẢ thành viên của nhóm subscribe TẤT CẢ phòng
# đang hoạt động của nhóm (fan-out 50 người/tin), senders_per_room người gửi vào mỗi phòng.
# ----------------------------------------------------------------------------------------
PRESETS = {
    "chat": dict(rooms_per_group=1, senders_per_room=5, msgs_per_sender_min=8,
                 desc="đời thực: mỗi nhóm 1 phòng, 5 người gửi, ~8 tin/60 giây/người (~7.5s/tin)"),
    "busy": dict(rooms_per_group=3, senders_per_room=5, msgs_per_sender_min=10,
                 desc="giờ cao điểm: 3 phòng/nhóm, 5 người gửi/phòng, 10 tin/60 giây/người"),
    "stress": dict(rooms_per_group=1, senders_per_room=5, msgs_per_sender_min=60,
                   desc="ép tải: 5 người gửi/phòng, 1 tin/giây/người (như kịch bản send cũ, nhưng có nhận qua WS)"),
}
DEFAULT_STEPS = [100, 300, 600, 1000, 2000]
MARK = re.compile(r"bench\|([0-9a-f]{8})\|(\d+)\|(\d+)\|(\d+)\|(\d+\.\d+)")


# ----------------------------------------------------------------------------------------
# Tiện ích số liệu
# ----------------------------------------------------------------------------------------
def pctl(sorted_values, pct):
    if not sorted_values:
        return 0
    k = max(0, min(len(sorted_values) - 1, round(pct / 100 * len(sorted_values)) - 1))
    return sorted_values[k]


def stats(values):
    if not values:
        return {"n": 0}
    v = sorted(values)
    return {"n": len(v), "mean": round(sum(v) / len(v), 1), "p50": round(pctl(v, 50), 1),
            "p95": round(pctl(v, 95), 1), "p99": round(pctl(v, 99), 1), "max": round(v[-1], 1)}


_UNITS = {"b": 1, "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12,
          "kib": 1024, "mib": 1024 ** 2, "gib": 1024 ** 3, "tib": 1024 ** 4}


def to_bytes(text):
    m = re.match(r"\s*([\d.]+)\s*([A-Za-z]+)", text or "")
    return float(m.group(1)) * _UNITS.get(m.group(2).lower(), 1) if m else 0.0


def event_name(text):
    try:
        return json.loads(text).get("event") or "?"
    except Exception:
        return "?"


def run_cmd(cmd, timeout=30):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return out.stdout if out.returncode == 0 else ""
    except Exception:
        return ""


# ----------------------------------------------------------------------------------------
# Tài nguyên: lấy mẫu nền mỗi vài giây (docker stats + CPU/RAM host)
# ----------------------------------------------------------------------------------------
class ResourceMonitor(threading.Thread):
    """CPU% của docker tính theo 1 nhân (200% = 2 nhân); CPU% của host tính trên toàn bộ nhân."""

    def __init__(self, interval, name_filters, use_docker):
        super().__init__(daemon=True)
        self.interval, self.filters, self.use_docker = interval, name_filters, use_docker
        self.rows, self.level = [], None
        self._halt = threading.Event()

    def run(self):
        if psutil:
            psutil.cpu_percent(None)
        while not self._halt.is_set():
            t0 = time.time()
            if psutil:
                self.rows.append(dict(t=t0, level=self.level, source="host", cpu_pct=psutil.cpu_percent(None),
                                      mem_mb=psutil.virtual_memory().used / 1e6, net_rx=0, net_tx=0))
            if self.use_docker:
                self._docker()
            self._halt.wait(max(0.0, self.interval - (time.time() - t0)))

    def _docker(self):
        text = run_cmd(["docker", "stats", "--no-stream", "--format", "{{json .}}"])
        if not text:
            self.use_docker = False
            print("   (không đọc được `docker stats` -> bỏ qua tài nguyên container)", flush=True)
            return
        now = time.time()
        for line in text.splitlines():
            try:
                d = json.loads(line)
                if self.filters and not any(f in d["Name"] for f in self.filters):
                    continue
                rx, tx = d["NetIO"].split("/")
                self.rows.append(dict(t=now, level=self.level, source=d["Name"],
                                      cpu_pct=float(d["CPUPerc"].strip("% \n") or 0),
                                      mem_mb=to_bytes(d["MemUsage"].split("/")[0]) / 1e6,
                                      net_rx=to_bytes(rx), net_tx=to_bytes(tx)))
            except Exception:
                continue

    def stop(self):
        self._halt.set()

    def window(self, t_a, t_b):
        by = {}
        for r in self.rows:
            if t_a <= r["t"] <= t_b:
                by.setdefault(r["source"], []).append(r)
        out = {}
        for src, rows in by.items():
            cpu, mem = [r["cpu_pct"] for r in rows], [r["mem_mb"] for r in rows]
            out[src] = {"samples": len(rows), "cpu_avg_pct": round(sum(cpu) / len(cpu), 1),
                        "cpu_max_pct": round(max(cpu), 1),
                        "mem_avg_mb": round(sum(mem) / len(mem), 1), "mem_max_mb": round(max(mem), 1),
                        "net_rx_mb": round((rows[-1]["net_rx"] - rows[0]["net_rx"]) / 1e6, 2),
                        "net_tx_mb": round((rows[-1]["net_tx"] - rows[0]["net_tx"]) / 1e6, 2)}
        return out


def environment(name_filters, backend_workers):
    """Máy và mức tài nguyên ĐÃ CẤP: để biết tăng tài nguyên có giúp được không."""
    env = {"host_os": platform.platform(), "host_cpu_count": os.cpu_count(),
           "host_mem_gb": round(psutil.virtual_memory().total / 1e9, 1) if psutil else None,
           "python": platform.python_version(), "backend_workers_declared": backend_workers}
    info = run_cmd(["docker", "info", "--format", "{{json .}}"])
    if info:
        try:
            d = json.loads(info)
            env["docker_ncpu"], env["docker_mem_gb"] = d.get("NCPU"), round(d.get("MemTotal", 0) / 1e9, 1)
        except Exception:
            pass
    containers = {}
    for name in run_cmd(["docker", "ps", "--format", "{{.Names}}"]).split():
        if name_filters and not any(f in name for f in name_filters):
            continue
        try:
            d = json.loads(run_cmd(["docker", "inspect", name]))[0]
            # Chỉ giữ biến môi trường liên quan hiệu năng, tránh lộ mật khẩu/khóa
            envs = [e for e in d["Config"].get("Env") or [] if
                    re.search(r"WORKER|POOL|CONCURRENCY|OVERFLOW|CACHE|STORAGE_BACKEND", e, re.I)]
            containers[name] = {"image": d["Config"].get("Image"), "cmd": d["Config"].get("Cmd"),
                                "entrypoint": d["Config"].get("Entrypoint"), "env_perf": envs,
                                "cpu_limit": (d["HostConfig"].get("NanoCpus") or 0) / 1e9 or None,
                                "mem_limit_mb": round(d["HostConfig"].get("Memory", 0) / 1e6) or None}
        except Exception:
            continue
    env["containers"] = containers
    commit = run_cmd(["git", "rev-parse", "--short", "HEAD"], 5).strip()
    if commit:
        env["git_commit"] = commit + ("+dirty" if run_cmd(["git", "status", "--porcelain"], 5).strip() else "")
    return env


def redis_counters(container):
    if not container:
        return None
    d = {}
    for line in run_cmd(["docker", "exec", container, "redis-cli", "INFO", "stats"], 10).splitlines():
        if ":" in line and not line.startswith("#"):
            k, v = line.strip().split(":", 1)
            d[k] = v
    keys = ("total_commands_processed", "total_net_input_bytes", "total_net_output_bytes", "total_connections_received")
    return {k: int(d[k]) for k in keys if k in d} or None


def db_connections(container, db_user, db_name):
    """Số kết nối PostgreSQL đang mở tới DB đo (pg_stat_activity); None nếu không đọc được."""
    if not container:
        return None
    sql = f"SELECT count(*) FROM pg_stat_activity WHERE datname = '{db_name}';"
    out = run_cmd(["docker", "exec", container, "psql", "-U", db_user, "-d", db_name, "-t", "-A", "-c", sql],
                  10).strip()
    return int(out) if out.isdigit() else None


def health_snapshot(host):
    import urllib.request
    try:
        with urllib.request.urlopen(f"{host}/health", timeout=5) as r:
            return json.loads(r.read())
    except Exception:
        return None


# ----------------------------------------------------------------------------------------
# Một "shard" = một tiến trình giữ trọn vẹn một số nhóm (người gửi và người nhận cùng shard,
# nên tự tính được delivery mà không cần gộp dữ liệu thô giữa các tiến trình)
# ----------------------------------------------------------------------------------------
async def sleep_until(t):
    await asyncio.sleep(max(0.0, t - time.time()))


async def shard_main(cfg):
    run_id = cfg["run_id"]
    sent = {}  # (phòng, người gửi, seq) -> bản ghi POST
    recv = {}  # (phòng, người gửi, seq) -> [(user_id, giờ nhận)]
    alive = {}  # user_id -> WebSocket đang sống
    c = dict(connect_ok=0, connect_fail=0, dropped=0, frames_total=0, frames_other=0, out_of_order=0)
    connect_errors, lag, events = {}, [], {}
    room_group = {r: gi for gi, g in enumerate(cfg["groups"]) for r in g["rooms"]}
    tokens = {u["user_id"]: u["token"] for g in cfg["groups"] for u in g["users"]}
    post_tasks = []

    session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0))

    async def heartbeat(ws):
        """Giống frontend/js/ws.js: ping mỗi 30 s, nếu không server cắt sau WS_IDLE_TIMEOUT_SECONDS (90 s)."""
        try:
            while True:
                await asyncio.sleep(cfg["ping_s"])
                await ws.send_str('{"action":"ping"}')
        except BaseException:
            return

    async def user_task(u, rooms, delay):
        await asyncio.sleep(delay)
        uid, ws = u["user_id"], None
        try:
            url = cfg["ws_url"].replace("{token}", u["token"])
            ws = await asyncio.wait_for(session.ws_connect(url, heartbeat=None, max_msg_size=0), 30)
            if cfg["subscribe_msg"]:
                for r in rooms:
                    await ws.send_str(cfg["subscribe_msg"].replace("{room_id}", str(r)))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            c["connect_fail"] += 1
            key = type(e).__name__ + ": " + str(e)[:60]
            connect_errors[key] = connect_errors.get(key, 0) + 1
            return
        c["connect_ok"] += 1
        alive[uid] = True
        last_seq = {}
        hb = asyncio.create_task(heartbeat(ws))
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
                room, sender, seq = int(m.group(2)), int(m.group(3)), int(m.group(4))
                ev = event_name(msg.data)
                events[ev] = events.get(ev, 0) + 1
                if cfg["event_name"] and ev != cfg["event_name"]:
                    continue
                recv.setdefault((room, sender, seq), []).append((uid, now, ev))
                lk = (room, sender)
                if seq < last_seq.get(lk, 0):
                    c["out_of_order"] += 1
                last_seq[lk] = max(seq, last_seq.get(lk, 0))
            alive[uid] = False
            if time.time() < cfg["t_drain_end"]:
                c["dropped"] += 1  # server đóng kết nối giữa chừng
        except asyncio.CancelledError:
            raise
        except Exception:
            alive[uid] = False
            c["dropped"] += 1
        finally:
            hb.cancel()
            try:
                await asyncio.wait_for(ws.close(), 2)
            except BaseException:
                pass

    async def do_post(key, rec, token, room, content):
        try:
            async with session.post(f"{cfg['host']}/api/rooms/{room}/messages", json={"content": content},
                                    headers={"Authorization": f"Bearer {token}"},
                                    timeout=aiohttp.ClientTimeout(total=cfg["post_timeout"])) as r:
                await r.read()
                rec["status"] = r.status
        except asyncio.TimeoutError:
            rec["status"] = "timeout"
        except Exception as e:
            rec["status"] = f"{type(e).__name__}: {str(e)[:80]}"  # In rõ lỗi ra
        rec["t_ack"] = time.time()

    async def sender_task(uid, room):
        """Quá trình Poisson, vòng hở: không chờ POST trước xong mới gửi tiếp."""
        await sleep_until(cfg["t_send_start"])
        seq = 0
        while True:
            await asyncio.sleep(random.expovariate(cfg["rate_per_sender"]))
            now = time.time()
            if now >= cfg["t_measure_end"]:
                return
            seq += 1
            key = (room, uid, seq)
            rec = {"t_send": now, "status": None, "t_ack": None}
            sent[key] = rec
            content = f"bench|{run_id}|{room}|{uid}|{seq}|{now:.6f}"
            post_tasks.append(asyncio.create_task(do_post(key, rec, tokens[uid], room, content)))

    async def lag_probe():
        while True:
            t = time.perf_counter()
            await asyncio.sleep(0.05)
            if cfg["t_measure_start"] <= time.time() <= cfg["t_drain_end"]:
                lag.append((time.perf_counter() - t - 0.05) * 1000)

    probe = asyncio.create_task(lag_probe())
    await sleep_until(cfg["t_connect_start"])
    users = [(g["rooms"], u) for g in cfg["groups"] for u in g["users"]]
    user_tasks = [asyncio.create_task(user_task(u, rooms, i / cfg["connect_rate"])) for i, (rooms, u) in
                  enumerate(users)]
    senders = [asyncio.create_task(sender_task(uid, room))
               for g in cfg["groups"] for room, uids in g["senders"].items() for uid in uids]

    await sleep_until(cfg["t_measure_start"])
    members_alive = [{u["user_id"] for u in g["users"] if alive.get(u["user_id"])} for g in cfg["groups"]]
    await asyncio.gather(*senders)
    await asyncio.gather(*post_tasks, return_exceptions=True)
    await sleep_until(cfg["t_drain_end"])
    for t in user_tasks + [probe]:
        t.cancel()
    await asyncio.gather(*user_tasks, probe, return_exceptions=True)
    await session.close()

    # ---- tính chỉ số trên các tin gửi TRONG cửa sổ đo ----
    t0 = cfg["t_measure_start"]
    post_ok_ms, post_err_ms, post_errors = [], [], {}
    lat, spread, gaps = [], [], []
    expected = delivered = dup = undelivered = self_got = self_exp = measured_ok = 0
    for key, rec in sent.items():
        if rec["t_send"] < t0:
            continue
        ms = ((rec["t_ack"] or time.time()) - rec["t_send"]) * 1000
        if not (isinstance(rec["status"], int) and rec["status"] < 300):
            post_err_ms.append(ms)
            status_str = str(rec["status"])
            post_errors[status_str] = post_errors.get(status_str, 0) + 1
            continue
        post_ok_ms.append(ms)
        measured_ok += 1
        room, sender, _ = key
        exp = set(members_alive[room_group[room]])
        if cfg["exclude_sender"]:
            exp.discard(sender)
        hits = recv.get(key, [])
        first, seen = {}, {}
        for uid, t, ev in hits:
            first[uid] = min(t, first.get(uid, t))
            seen.setdefault((uid, ev), []).append(t)
        for ts in seen.values():  # trùng = CÙNG một event tới nhiều hơn một lần
            if len(ts) > 1:
                ts.sort()
                dup += len(ts) - 1
                gaps.append((ts[1] - ts[0]) * 1000)
        got = {uid: t for uid, t in first.items() if uid in exp}
        expected += len(exp)
        delivered += len(got)
        undelivered += 0 if got else 1
        if sender in exp:
            self_exp += 1
            self_got += sender in got
        lat += [(t - rec["t_send"]) * 1000 for t in got.values()]
        if len(got) > 1:
            spread.append((max(got.values()) - min(got.values())) * 1000)
    c.update(posts_ok=measured_ok, posts_failed=len(post_err_ms), expected_deliveries=expected,
             delivered=delivered, duplicates=dup, msgs_with_zero_delivery=undelivered,
             sender_self_expected=self_exp, sender_self_received=self_got)
    return dict(counters=c, post_errors=post_errors, connect_errors=connect_errors, events=events,
                dup_gap_ms=[round(x, 1) for x in gaps],
                lat_ms=[round(x, 1) for x in lat], spread_ms=[round(x, 1) for x in spread],
                post_ok_ms=[round(x, 1) for x in post_ok_ms], post_err_ms=[round(x, 1) for x in post_err_ms],
                lag_ms=[round(x, 1) for x in lag])


def run_shard(cfg):
    return asyncio.run(shard_main(cfg))


# ----------------------------------------------------------------------------------------
# Phần điều phối
# ----------------------------------------------------------------------------------------
def build_plan(a, users, group_size):
    groups = users // group_size
    senders = groups * a.rooms_per_group * a.senders_per_room
    msgs_s = senders * a.msgs_per_sender_min / 60
    recipients = group_size - (1 if a.exclude_sender else 0)
    return dict(users=users, groups=groups, ws_connections=users, active_rooms=groups * a.rooms_per_group,
                subscribers_per_room=group_size, senders=senders,
                sends_per_sender_per_min=a.msgs_per_sender_min,
                avg_sends_per_user_per_min=round(senders * a.msgs_per_sender_min / users, 3),
                frames_received_per_user_per_min=round(a.rooms_per_group * a.senders_per_room * a.msgs_per_sender_min,
                                                       2),
                planned_post_per_s=round(msgs_s, 2), planned_deliveries_per_s=round(msgs_s * recipients, 1))


def build_shards(a, rows, users, group_size, procs, times, run_id):
    shards = [[] for _ in range(procs)]
    for g in range(users // group_size):
        members = rows[g * group_size:(g + 1) * group_size]
        first = int(members[0]["room_first"])
        if a.rooms_per_group > int(members[0]["room_last"]) - first + 1:
            sys.exit("--rooms-per-group lớn hơn số phòng mỗi nhóm trong tokens.csv")
        rooms = list(range(first, first + a.rooms_per_group))
        # người gửi của phòng j: S người liên tiếp, lệch nhau giữa các phòng
        senders = {
            r: [int(members[(j * a.senders_per_room + k) % group_size]["user_id"]) for k in range(a.senders_per_room)]
            for j, r in enumerate(rooms)}
        shards[g % procs].append(dict(rooms=rooms, senders=senders,
                                      users=[dict(user_id=int(m["user_id"]), token=m["token"]) for m in members]))
    return [dict(times, groups=gs, run_id=run_id, host=a.host, ws_url=a.ws_url, subscribe_msg=a.subscribe_msg,
                 exclude_sender=a.exclude_sender, post_timeout=a.post_timeout, event_name=a.event_name, ping_s=a.ping_s,
                 rate_per_sender=a.msgs_per_sender_min / 60,
                 connect_rate=max(1.0, a.connect_rate / procs)) for gs in shards if gs]


def merge(parts):
    out = dict(c={}, post_errors={}, raw_errors={}, connect_errors={}, events={}, gap=[], lat=[], spread=[], post_ok=[],
               post_err=[], lag=[])
    for p in parts:
        for k, v in p["counters"].items():
            out["c"][k] = out["c"].get(k, 0) + v
        for name in ("post_errors", "raw_errors", "connect_errors", "events"):
            for k, v in p.get(name, {}).items():
                out[name][k] = out[name].get(k, 0) + v
        out["gap"] += p["dup_gap_ms"];
        out["lat"] += p["lat_ms"];
        out["spread"] += p["spread_ms"];
        out["post_ok"] += p["post_ok_ms"]
        out["post_err"] += p["post_err_ms"];
        out["lag"] += p["lag_ms"]
    out["c"]["raw_errors"] = out["raw_errors"]
    return out


def level_result(a, plan, m, hold_s, res, redis_delta, db_conns=None):
    c = m["c"]
    posts_total = c.get("posts_ok", 0) + c.get("posts_failed", 0)
    delivered, expected = c.get("delivered", 0), c.get("expected_deliveries", 0)
    missing = max(0, expected - delivered)
    out_of_order = c.get("out_of_order", 0)
    lag = stats(m["lag"])
    r = dict(
        users=plan["users"], plan=plan,
        post=dict(attempted=posts_total, ok=c.get("posts_ok", 0),
                  error_pct=round(100 * c.get("posts_failed", 0) / posts_total, 2) if posts_total else 100.0,
                  offered_per_s=round(posts_total / hold_s, 2), ok_per_s=round(c.get("posts_ok", 0) / hold_s, 2),
                  ok_ms=stats(m["post_ok"]), err_ms=stats(m["post_err"]), errors=m["post_errors"],
                  raw_errors=m.get("raw_errors", {})),
        delivery=dict(expected=expected, delivered=delivered, missing=missing,
                      ratio=round(delivered / expected, 4) if expected else 0.0,
                      loss_ratio=round(missing / expected, 4) if expected else 0.0,
                      duplicates=c.get("duplicates", 0),
                      dup_ratio=round(c.get("duplicates", 0) / delivered, 4) if delivered else 0.0,
                      msgs_with_zero_delivery=c.get("msgs_with_zero_delivery", 0), out_of_order=out_of_order,
                      ordering_accuracy=round(max(0, delivered - out_of_order) / delivered, 4) if delivered else 0.0,
                      delivered_per_s=round(delivered / hold_s, 1),
                      events=m["events"], dup_gap_ms=stats(m["gap"]),
                      sender_got_own=f"{c.get('sender_self_received', 0)}/{c.get('sender_self_expected', 0)}"),
        e2e_ms=stats(m["lat"]), fanout_spread_ms=stats(m["spread"]),
        ws=dict(target=plan["ws_connections"], connected=c.get("connect_ok", 0),
                connect_failed=c.get("connect_fail", 0),
                dropped=c.get("dropped", 0), frames_total=c.get("frames_total", 0),
                frames_other=c.get("frames_other", 0),
                connect_errors=m["connect_errors"]),
        generator=dict(procs=a.procs, loop_lag_p99_ms=lag.get("p99", 0), loop_lag_max_ms=lag.get("max", 0),
                       generator_saturated=lag.get("p99", 0) > 100),
        resources=res, redis=redis_delta, db_connections=db_conns)
    why = []
    if r["post"]["error_pct"] > a.max_post_error_pct:
        why.append(f"POST lỗi {r['post']['error_pct']}% > {a.max_post_error_pct}%")
    if r["delivery"]["ratio"] < a.min_delivery:
        why.append(f"nhận được {r['delivery']['ratio']:.1%} < {a.min_delivery:.0%}")
    if r["e2e_ms"].get("p95", 0) > a.p95_limit_ms:
        why.append(f"e2e p95 {r['e2e_ms']['p95']} ms > {a.p95_limit_ms} ms")
    if r["ws"]["connect_failed"] or r["ws"]["dropped"]:
        why.append(f"WS lỗi: {r['ws']['connect_failed']} không nối được, {r['ws']['dropped']} bị ngắt")
    r["saturated"], r["saturated_reasons"] = bool(why), why
    r["diagnosis"] = diagnose(r)
    return r


def diagnose(r):
    d, hints = r["delivery"], []
    if r["ws"]["connected"] == 0:
        hints.append("Không WebSocket nào nối được: kiểm tra --ws-url (xem routers/ws.py) và token.")
    elif d["delivered"] == 0 and r["post"]["ok"]:
        hints.append(
            "POST thành công nhưng không ai nhận frame chứa dấu: kiểm tra --subscribe-msg (định dạng subscribe "
            "trong frontend/js/ws.js) và xem server có phát nội dung tin qua WS không.")
    own = d["sender_got_own"].split("/")
    if len(own) == 2 and int(own[1]) >= 5 and int(own[0]) == 0 and d["delivered"]:
        hints.append(
            "Người gửi không nhận lại tin của chính mình (server loại trừ người gửi): chạy lại với --exclude-sender, "
            "nếu không delivery.ratio bị tính thấp giả tạo.")
    if len(d["events"]) > 1:
        hints.append(
            f"Nội dung tin xuất hiện trong {len(d['events'])} loại event {d['events']}: đây là các event KHÁC nhau cùng mang "
            "nội dung (vd tin mới + cập nhật phòng), không phải trùng. Dùng --event-name để chỉ đo đúng event tin nhắn.")
    if d["dup_ratio"] > 0.05:
        hints.append(
            f"{d['dup_ratio']:.0%} frame bị gửi LẠI CÙNG một event (cách nhau trung bình {d['dup_gap_ms'].get('mean', '?')} ms). "
            "Nếu ~1-5 ms và ~100% với 1 worker: nghi worker nhận lại chính sự kiện của mình qua Redis -> kiểm tra container có "
            "đang chạy code có origin_id không (log khởi động phải có '(origin=...)'), hoặc tắt ENABLE_REDIS_PUBSUB để loại trừ.")
    if 0.05 < d["ratio"] < 0.9 and not r["ws"]["connect_failed"]:
        hints.append(
            "Tỉ lệ nhận thấp ổn định: nếu chạy nhiều worker mà không có Redis, mỗi tin chỉ tới người cùng worker (~1/số worker).")
    if r["generator"]["generator_saturated"]:
        hints.append(
            "MÁY PHÁT TẢI bị nghẽn (loop lag p99 > 100 ms): tăng --procs hoặc chạy trên máy khác; số liệu e2e không đáng tin.")
    return hints


def write_scenario_md(path, args, env, steps_plans):
    spec = [f"# Kịch bản & môi trường đo: {args.variant}", "",
            f"- Ngày đo: {datetime.now(timezone.utc).isoformat(timespec='seconds')} · commit: {env.get('git_commit', '?')}",
            f"- Biến thể: **{args.variant}** · worker backend (khai báo): **{args.backend_workers}** · ghi chú: {args.note or '-'}",
            "",
            "## Mô hình tải",
            f"- Preset: `{args.preset}` — {PRESETS[args.preset]['desc']}" if args.preset else "- Preset: tùy chỉnh",
            f"- Mỗi user mở **1 WebSocket** và subscribe **{args.rooms_per_group} phòng** của nhóm; nhóm {args.group_size} người ⇒ mỗi tin tới "
            f"{args.group_size - (1 if args.exclude_sender else 0)} người nhận",
            f"- Mỗi phòng có **{args.senders_per_room} người gửi**, mỗi người **{args.msgs_per_sender_min} tin/phút** "
            f"(Poisson, vòng hở = không chờ server trả lời); người còn lại chỉ nhận",
            f"- Thời gian: kết nối {args.connect_rate}/s → warmup {args.warmup_s}s (không tính) → đo {args.hold_s}s → chờ nhận nốt {args.drain_s}s; nghỉ {args.rest_s}s giữa các mức",
            f"- Tin nhắn có dấu `bench|run|phòng|người gửi|seq|giờ` để dò trong frame WS; POST timeout {args.post_timeout}s",
            f"- Ngưỡng 'nghẽn': e2e p95 > {args.p95_limit_ms} ms, hoặc nhận < {args.min_delivery:.0%}, hoặc POST lỗi > {args.max_post_error_pct}%, hoặc WS lỗi/ngắt",
            "",
            "## Tải kế hoạch theo mức", "",
            "| User | WS | Phòng hoạt động | Người gửi | POST/s | Frame nhận/s | Tin gửi/người/phút (TB mọi user) | Frame nhận/user/phút |",
            "|---|---|---|---|---|---|---|---|"]
    for p in steps_plans:
        spec.append(
            f"| {p['users']} | {p['ws_connections']} | {p['active_rooms']} | {p['senders']} | {p['planned_post_per_s']} | "
            f"{p['planned_deliveries_per_s']} | {p['avg_sends_per_user_per_min']} | {p['frames_received_per_user_per_min']} |")
    spec += ["", "## Tài nguyên đã cấp",
             f"- Host: {env.get('host_os')} · {env.get('host_cpu_count')} nhân logic · {env.get('host_mem_gb')} GB RAM",
             f"- Docker: {env.get('docker_ncpu')} CPU · {env.get('docker_mem_gb')} GB RAM · Locust/máy phát tải: {args.procs} tiến trình (chung máy)"]
    for name, c in env.get("containers", {}).items():
        spec.append(
            f"- `{name}`: cpu_limit={c['cpu_limit']} mem_limit_mb={c['mem_limit_mb']} cmd={c['cmd']} env={c['env_perf']}")
    Path(path).write_text("\n".join(spec) + "\n", encoding="utf-8")


def write_results_md(path, results):
    lines = ["", "## Kết quả theo mức", "",
             "| User | POST/s ok | POST p95 | POST lỗi | Nhận % | Mất % | Trùng % | Đúng thứ tự % | e2e p50 | e2e p95 | e2e p99 | Trải fan-out p95 | WS lỗi/ngắt | Trạng thái |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        lines.append(
            f"| {r['users']} | {r['post']['ok_per_s']} | {r['post']['ok_ms'].get('p95', '-')} ms | {r['post']['error_pct']}% | "
            f"{r['delivery']['ratio']:.1%} | {r['delivery']['loss_ratio']:.1%} | {r['delivery']['dup_ratio']:.1%} | "
            f"{r['delivery']['ordering_accuracy']:.1%} | {r['e2e_ms'].get('p50', '-')} | "
            f"{r['e2e_ms'].get('p95', '-')} | {r['e2e_ms'].get('p99', '-')} | {r['fanout_spread_ms'].get('p95', '-')} | "
            f"{r['ws']['connect_failed']}/{r['ws']['dropped']} | {'NGHẼN' if r['saturated'] else 'ổn'} |")
    lines += ["", "## Tài nguyên trong cửa sổ đo (CPU docker: 100% = 1 nhân)", "",
              "| User | Nguồn | CPU TB | CPU max | RAM TB (MB) | RAM max (MB) | Mạng vào (MB) | Mạng ra (MB) |",
              "|---|---|---|---|---|---|---|---|"]
    for r in results:
        for src, v in r["resources"].items():
            lines.append(
                f"| {r['users']} | {src} | {v['cpu_avg_pct']}% | {v['cpu_max_pct']}% | {v['mem_avg_mb']} | {v['mem_max_mb']} | "
                f"{v['net_rx_mb']} | {v['net_tx_mb']} |")
    redis_rows = [r for r in results if r.get("redis")]
    if redis_rows:
        lines += ["", "## Redis trong cửa sổ đo", "", "| User | Lệnh | Byte vào (MB) | Byte ra (MB) |",
                  "|---|---|---|---|"]
        for r in redis_rows:
            d = r["redis"]
            lines.append(
                f"| {r['users']} | {d.get('total_commands_processed', '-')} | {round(d.get('total_net_input_bytes', 0) / 1e6, 2)} | "
                f"{round(d.get('total_net_output_bytes', 0) / 1e6, 2)} |")
    db_rows = [r for r in results if r.get("db_connections")]
    if db_rows:
        lines += ["", "## Kết nối PostgreSQL (pg_stat_activity)", "", "| User | Trước mức | Sau mức |", "|---|---|---|"]
        for r in db_rows:
            lines.append(f"| {r['users']} | {r['db_connections']['before']} | {r['db_connections']['after']} |")
    for r in results:
        for h in r["diagnosis"]:
            lines.append(f"\n> **Chẩn đoán ({r['users']} user):** {h}")
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--variant", required=True, help="nhãn bản đang đo, vd old-no-redis | redis-pubsub")
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--backend-workers", type=int, default=None, help="số worker uvicorn (khai báo để ghi vào báo cáo)")
    p.add_argument("--note", default="")
    p.add_argument("--steps", type=int, nargs="+", default=DEFAULT_STEPS)
    p.add_argument("--preset", choices=list(PRESETS), default="chat")
    p.add_argument("--rooms-per-group", type=int);
    p.add_argument("--senders-per-room", type=int)
    p.add_argument("--msgs-per-sender-min", type=float)
    p.add_argument("--group-size", type=int, default=None, help="mặc định đọc seed_info.json, nếu không có thì 50")
    p.add_argument("--host", default=os.getenv("BENCH_HOST", "http://localhost:8001"))
    p.add_argument("--ws-url", default=None, help="mặc định ws://<host>/ws?token={token}  (KIỂM TRA routers/ws.py)")
    p.add_argument("--event-name", default="",
                   help="chỉ tính frame có event này (vd message.created); trống = mọi event mang dấu")
    p.add_argument("--ping-s", type=float, default=30, help="chu kỳ ping giữ kết nối, như ws.js")
    p.add_argument("--subscribe-msg", default='{"action":"subscribe","room_id":{room_id}}',
                   help='JSON gửi sau khi nối cho mỗi phòng, vd \'{"type":"subscribe","room_id":{room_id}}\'; '
                        "để trống nếu server tự subscribe theo thành viên")
    p.add_argument("--exclude-sender", action="store_true", help="server không gửi tin lại cho chính người gửi")
    p.add_argument("--warmup-s", type=float, default=5);
    p.add_argument("--hold-s", type=float, default=30)
    p.add_argument("--drain-s", type=float, default=5);
    p.add_argument("--rest-s", type=float, default=10)
    p.add_argument("--connect-rate", type=float, default=100, help="WebSocket mở mỗi giây (tổng)")
    p.add_argument("--post-timeout", type=float, default=30)
    p.add_argument("--procs", type=int, default=min(4, os.cpu_count() or 1))
    p.add_argument("--containers", default="", help="lọc theo tên container, vd backend,redis,db (trống = tất cả)")
    p.add_argument("--redis-container", default="")
    p.add_argument("--db-container", default="", help="container Postgres, để ghi số kết nối trước/sau mỗi mức")
    p.add_argument("--db-user", default="postgres");
    p.add_argument("--db-name", default="teamchat_bench")
    p.add_argument("--res-interval", type=float, default=2);
    p.add_argument("--no-docker-stats", action="store_true")
    p.add_argument("--before-level-cmd", default="", help="lệnh shell chạy trước mỗi mức (vd seed lại DB cho sạch)")
    p.add_argument("--tokens", type=Path, default=HERE / "shared" / "data" / "tokens.csv")
    p.add_argument("--seed-info", type=Path, default=HERE / "shared" / "data" / "seed_info.json")
    p.add_argument("--p95-limit-ms", type=float, default=1000);
    p.add_argument("--min-delivery", type=float, default=0.99)
    p.add_argument("--max-post-error-pct", type=float, default=1.0)
    a = p.parse_args()

    for k, v in PRESETS[a.preset].items():
        if k != "desc" and getattr(a, k, None) is None:
            setattr(a, k, v)
    if a.group_size is None:
        try:
            a.group_size = json.loads(a.seed_info.read_text(encoding="utf-8"))["layout"]["group_size"]
        except Exception:
            a.group_size = 50
    a.ws_url = a.ws_url or a.host.replace("http", "ws", 1) + "/ws?token={token}"
    if not a.tokens.exists():
        sys.exit(f"Chưa có {a.tokens} -- chạy seed_data.py trước")
    rows = list(csv.DictReader(open(a.tokens, encoding="utf-8")))
    steps = [u for u in a.steps if u % a.group_size == 0 and u <= len(rows)]
    if steps != a.steps:
        print(
            f"-> Bỏ các mức không chia hết cho {a.group_size} hoặc vượt {len(rows)} user: {sorted(set(a.steps) - set(steps))}")
    try:
        import resource
        need = max(steps) // a.procs + 200
        if resource.getrlimit(resource.RLIMIT_NOFILE)[0] < need:
            print(f"!! ulimit -n thấp hơn ~{need}: chạy `ulimit -n 65535` trước, kẻo lỗi 'Too many open files'")
    except ImportError:
        pass

    filters = [x for x in a.containers.split(",") if x]
    env = environment(filters, a.backend_workers)
    plans = [build_plan(a, u, a.group_size) for u in steps]
    md = a.out.with_suffix(".md")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    write_scenario_md(md, a, env, plans)
    print(Path(md).read_text(encoding="utf-8"), flush=True)

    monitor = ResourceMonitor(a.res_interval, filters, not a.no_docker_stats)
    monitor.start()
    ctx = mp.get_context("spawn")
    results = []
    for i, (u, plan) in enumerate(zip(steps, plans)):
        if i:
            time.sleep(a.rest_s)
        if a.before_level_cmd:
            print(f"-> chạy: {a.before_level_cmd}", flush=True)
            subprocess.run(a.before_level_cmd, shell=True)
        print(f"\n===== {a.variant}: {u} người dùng ({plan['planned_post_per_s']} POST/s, "
              f"{plan['planned_deliveries_per_s']} frame/s kế hoạch) =====", flush=True)
        procs = max(1, min(a.procs, plan["groups"]))
        connect_s = u / a.connect_rate
        t_connect = time.time() + 5
        times = dict(t_connect_start=t_connect, connect_rate=a.connect_rate)
        times["t_send_start"] = t_connect + connect_s + 3
        times["t_measure_start"] = times["t_send_start"] + a.warmup_s
        times["t_measure_end"] = times["t_measure_start"] + a.hold_s
        times["t_drain_end"] = times["t_measure_end"] + a.drain_s
        shards = build_shards(a, rows, u, a.group_size, procs, times, os.urandom(4).hex())
        monitor.level = u
        health0, redis0 = health_snapshot(a.host), redis_counters(a.redis_container)
        db0 = db_connections(a.db_container, a.db_user, a.db_name)
        with ctx.Pool(len(shards)) as pool:
            parts = pool.map(run_shard, shards)
        health1, redis1 = health_snapshot(a.host), redis_counters(a.redis_container)
        db1 = db_connections(a.db_container, a.db_user, a.db_name)
        db_conns = {"before": db0, "after": db1} if (db0 is not None or db1 is not None) else None
        redis_delta = {k: redis1[k] - redis0[k] for k in redis1 if
                       redis0 and k in redis0} if redis0 and redis1 else None
        res = monitor.window(times["t_measure_start"], times["t_measure_end"])
        r = level_result(a, plan, merge(parts), a.hold_s, res, redis_delta, db_conns)
        r["server_health"] = {"before": health0, "after": health1}
        results.append(r)
        print(
            f"-> POST {r['post']['ok_per_s']}/s lỗi {r['post']['error_pct']}% p95 {r['post']['ok_ms'].get('p95')} ms | "
            f"nhận {r['delivery']['ratio']:.1%} trùng {r['delivery']['dup_ratio']:.1%} | "
            f"e2e p50/p95/p99 {r['e2e_ms'].get('p50')}/{r['e2e_ms'].get('p95')}/{r['e2e_ms'].get('p99')} ms | "
            f"WS {r['ws']['connected']}/{r['ws']['target']} | {'NGHẼN' if r['saturated'] else 'ổn'}", flush=True)
        print(f"   Chi tiết lỗi POST: {r['post']['errors']}", flush=True)
        for src, v in res.items():
            print(f"   {src}: CPU {v['cpu_avg_pct']}% (max {v['cpu_max_pct']}%), RAM max {v['mem_max_mb']} MB",
                  flush=True)
        for w in r["saturated_reasons"] + r["diagnosis"]:
            print(f"   ! {w}", flush=True)
        if r["post"]["error_pct"] > 50:
            print("-> POST lỗi > 50%, dừng")
            break
    monitor.stop()

    report = dict(variant=a.variant, note=a.note, finished_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  scenario=dict(preset=a.preset, rooms_per_group=a.rooms_per_group, senders_per_room=a.senders_per_room,
                                msgs_per_sender_min=a.msgs_per_sender_min, group_size=a.group_size,
                                exclude_sender=a.exclude_sender,
                                arrival_model="poisson, open-loop", ws_url=a.ws_url, subscribe_msg=a.subscribe_msg,
                                warmup_s=a.warmup_s, hold_s=a.hold_s, drain_s=a.drain_s, connect_rate=a.connect_rate,
                                post_timeout_s=a.post_timeout,
                                thresholds=dict(p95_ms=a.p95_limit_ms, min_delivery=a.min_delivery,
                                                max_post_error_pct=a.max_post_error_pct)),
                  environment=env, generator_procs=a.procs,
                  seed=json.loads(a.seed_info.read_text(encoding="utf-8")) if a.seed_info.exists() else None,
                  results=results)
    a.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    with open(a.out.with_suffix(".resources.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["t", "level", "source", "cpu_pct", "mem_mb", "net_rx", "net_tx"])
        w.writeheader();
        w.writerows(monitor.rows)
    write_results_md(md, results)
    print(f"\n=== XONG! {a.out} | {md} | {a.out.with_suffix('.resources.csv')} ===")


if __name__ == "__main__":
    main()
