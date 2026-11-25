"""K4: đo luồng điều khiển cuộc gọi nhóm (backend + reconciler), không đo media.

Mỗi lượt có X cuộc gọi, mỗi cuộc `--size` người. Bot đi đúng luồng của frontend:

    POST /api/calls/group        (bấm "Gọi nhóm"; cuộc đã có thì vào luôn)
    POST /api/calls/{id}/sfu-session   -> token LiveKit
    kết nối LiveKit bằng token đó (không phát media: media đã đo ở K2)
    POST /api/calls/{id}/sfu-sync      -> backend xác nhận JOINED

Ba pha:
  1. Dồn vào gọi ("họp đầu giờ"): X cuộc bắt đầu rải trong `--spread` giây, người trong
     cùng cuộc vào cách nhau 0-10 s. Đo thời gian từng API và thời gian tới JOINED.
  2. Yên lặng `--quiet` giây: không ai gọi API, chỉ reconciler chạy. Đếm truy vấn DB và
     thời gian DB qua pg_stat_statements -> chi phí reconciler mỗi vòng 10 s.
  3. Rớt mạng: ở `--drop-ratio` số cuộc, một người ngắt LiveKit mà không bấm rời. Một
     người khác cùng cuộc hỏi GET /api/calls/{id} mỗi giây để đo bao lâu backend nhận ra
     (JOINED -> RECONNECTING) và bao lâu thì xóa hẳn (-> LEFT). Chỉ reconciler làm việc
     này, vì môi trường đo không bật webhook LiveKit.
Cuối cùng mọi người bấm rời (POST /leave).

Chạy qua run_k4.sh (dựng môi trường, seed, gắn bot vào mạng của container LiveKit).
"""
import argparse
import asyncio
import csv
import json
import logging
import random
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
import psycopg
from livekit import rtc


def pct(values, p):
    if not values:
        return None
    values = sorted(values)
    k = (len(values) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return round(values[lo] + (values[hi] - values[lo]) * (k - lo), 1)


def summarize(values):
    return dict(n=len(values), p50=pct(values, 50), p95=pct(values, 95), max=pct(values, 100),
                mean=round(statistics.fmean(values), 1) if values else None)


class Stats:
    def __init__(self):
        self.lat, self.errors = {}, {}

    def add(self, name, ms, status):
        if 200 <= status < 300:
            self.lat.setdefault(name, []).append(ms)
        else:
            key = f"{name} {status}"
            self.errors[key] = self.errors.get(key, 0) + 1


async def api(session, stats, method, path, token, name, **kw):
    t = time.perf_counter()
    status, body = 0, None
    try:
        async with session.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kw) as r:
            status = r.status
            body = await r.json(content_type=None)
    except Exception as exc:  # timeout, mất kết nối
        body = str(exc)
    stats.add(name, (time.perf_counter() - t) * 1000, status)
    return status, body


def my_state(call, user_id):
    for p in (call or {}).get("participants", []):
        if p["id"] == user_id:
            return p["state"]
    return None


async def participant(ctx, call_no, user_id, start_at, is_dropper, observer_of):
    s, stats, tok = ctx["http"], ctx["stats"], ctx["tokens"][user_id]
    room_id = ctx["rooms"][call_no]
    await asyncio.sleep(max(0, start_at - time.monotonic()))
    t0 = time.perf_counter()
    st, call = await api(s, stats, "POST", "/api/calls/group", tok, "POST group", json={"room_id": room_id, "kind": "VIDEO"})
    if st not in (200, 201):
        ctx["failed"].append(dict(user=user_id, step="group", status=st, body=str(call)[:200]))
        return
    call_id = call["id"]
    ctx["call_ids"][call_no] = call_id
    st, sess = await api(s, stats, "POST", f"/api/calls/{call_id}/sfu-session", tok, "POST sfu-session")
    if st != 200:
        ctx["failed"].append(dict(user=user_id, step="sfu-session", status=st, body=str(sess)[:200]))
        return
    room = rtc.Room()
    t = time.perf_counter()
    try:
        await asyncio.wait_for(room.connect(ctx["lk_url"] or sess["server_url"], sess["participant_token"],
                                            rtc.RoomOptions(auto_subscribe=False)), 30)
        stats.add("LiveKit connect", (time.perf_counter() - t) * 1000, 200)
    except Exception as exc:
        stats.add("LiveKit connect", (time.perf_counter() - t) * 1000, 599)
        ctx["failed"].append(dict(user=user_id, step="livekit", body=str(exc)[:200]))
        return
    st, synced = await api(s, stats, "POST", f"/api/calls/{call_id}/sfu-sync", tok, "POST sfu-sync")
    state = my_state(synced, user_id) if st == 200 else None
    deadline = time.perf_counter() + 30
    while state != "JOINED" and time.perf_counter() < deadline:
        await asyncio.sleep(1)
        st, c = await api(s, stats, "GET", f"/api/calls/{call_id}", tok, "GET call")
        state = my_state(c, user_id) if st == 200 else None
    if state == "JOINED":
        ctx["joined_ms"].append((time.perf_counter() - t0) * 1000)
    else:
        ctx["failed"].append(dict(user=user_id, step="joined", state=state))

    await ctx["drop_event"].wait()
    if is_dropper:
        # Rớt mạng: ngắt LiveKit, không gọi /leave
        ctx["drop_started"][call_no] = time.perf_counter()
        await room.disconnect()
        await ctx["leave_event"].wait()
        return
    if observer_of is not None:
        await observe(ctx, call_no, call_id, tok, observer_of)
    await ctx["leave_event"].wait()
    await api(s, stats, "POST", f"/api/calls/{call_id}/leave", tok, "POST leave")
    await room.disconnect()


async def observe(ctx, call_no, call_id, tok, dropped_user):
    """Hỏi trạng thái mỗi giây tới khi người rớt mạng bị xóa khỏi cuộc gọi."""
    s, stats = ctx["http"], ctx["stats"]
    detected = None
    end = time.perf_counter() + ctx["drop_watch"]
    while time.perf_counter() < end:
        await asyncio.sleep(1)
        start = ctx["drop_started"].get(call_no)
        if start is None:
            continue
        st, c = await api(s, stats, "GET", f"/api/calls/{call_id}", tok, "GET call (theo dõi)")
        state = my_state(c, dropped_user) if st == 200 else "?"
        if detected is None and state not in ("JOINED", "?"):
            detected = time.perf_counter() - start
            ctx["detect_s"].append(detected)
        if state in ("LEFT", None):
            ctx["remove_s"].append(time.perf_counter() - start)
            return
    ctx["not_removed"] += 1


def pg_snapshot(dsn):
    with psycopg.connect(dsn, autocommit=True) as conn:
        row = conn.execute("SELECT coalesce(sum(calls),0), coalesce(sum(total_exec_time),0) FROM pg_stat_statements "
                           "WHERE query NOT ILIKE '%pg_stat_statements%'").fetchone()
        return int(row[0]), float(row[1])


async def run(args):
    tokens = {}
    with open(args.tokens, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            tokens[int(r["user_id"])] = r["token"]
    groups, rpg, gsize = 40, 10, 50
    rooms, members = [], []
    for i in range(args.calls):
        g, k = i % groups + 1, i // groups      # rải đều các nhóm, mỗi cuộc một phòng riêng
        rooms.append((g - 1) * rpg + k + 1)
        members.append([(g - 1) * gsize + k * args.size + j + 1 for j in range(args.size)])
    rng = random.Random(42)
    n_drop = round(args.calls * args.drop_ratio)
    drop_calls = set(rng.sample(range(args.calls), n_drop))

    ctx = dict(tokens=tokens, rooms=rooms, stats=Stats(), joined_ms=[], failed=[], call_ids={},
               drop_event=asyncio.Event(), leave_event=asyncio.Event(), drop_started={},
               detect_s=[], remove_s=[], not_removed=0, drop_watch=args.drop_watch, lk_url=args.livekit_url)
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession(args.base, timeout=timeout,
                                     connector=aiohttp.TCPConnector(limit=0)) as http:
        ctx["http"] = http
        now = time.monotonic()
        tasks = []
        for i, users in enumerate(members):
            call_start = now + rng.uniform(0, args.spread)
            for j, u in enumerate(users):
                start = call_start if j == 0 else call_start + rng.uniform(0, 10)
                dropper = i in drop_calls and j == len(users) - 1
                observer = users[-1] if (i in drop_calls and j == 0) else None
                tasks.append(asyncio.create_task(participant(ctx, i, u, start, dropper, observer)))

        # Pha 1 kết thúc khi mọi người đã vào (hoặc thất bại)
        storm_end = time.monotonic() + args.spread + 50
        while time.monotonic() < storm_end and len(ctx["joined_ms"]) + len(ctx["failed"]) < len(tasks):
            await asyncio.sleep(1)
        storm = dict(joined=len(ctx["joined_ms"]), expected=len(tasks), failed=len(ctx["failed"]))
        print(f"   pha 1: {storm['joined']}/{storm['expected']} người JOINED, lỗi {storm['failed']}", flush=True)

        # Pha 2: yên lặng, chỉ reconciler chạy
        q0, t0 = pg_snapshot(args.pg)
        await asyncio.sleep(args.quiet)
        q1, t1 = pg_snapshot(args.pg)
        rounds = args.quiet / args.sync_seconds
        quiet = dict(seconds=args.quiet, queries=q1 - q0, db_ms=round(t1 - t0, 1),
                     queries_per_round=round((q1 - q0) / rounds, 1),
                     queries_per_call_per_round=round((q1 - q0) / rounds / max(1, len(ctx["call_ids"])), 2))
        print(f"   pha 2: {quiet['queries_per_round']} truy vấn mỗi vòng 10 s "
              f"({quiet['queries_per_call_per_round']} mỗi cuộc)", flush=True)

        # Pha 3: rớt mạng
        ctx["drop_event"].set()
        await asyncio.sleep(1)
        watch_end = time.monotonic() + args.drop_watch + 5
        while time.monotonic() < watch_end and len(ctx["remove_s"]) + ctx["not_removed"] < n_drop:
            await asyncio.sleep(1)
        ctx["leave_event"].set()
        await asyncio.gather(*tasks, return_exceptions=True)

    stats = ctx["stats"]
    return dict(
        calls=args.calls, size=args.size, participants=len(tasks), spread_s=args.spread,
        storm=storm, joined_ms=summarize(ctx["joined_ms"]),
        api={k: summarize(v) for k, v in stats.lat.items()}, errors=stats.errors,
        quiet=quiet,
        drop=dict(calls=n_drop, detect_s=summarize([x * 1000 for x in ctx["detect_s"]]),
                  remove_s=summarize([x * 1000 for x in ctx["remove_s"]]), not_removed=ctx["not_removed"]),
        failed_samples=ctx["failed"][:20],
    )


def main():
    # Log nội bộ của libwebrtc khi bot rời phòng rất nhiều và vô hại
    logging.basicConfig(level=logging.ERROR)
    logging.getLogger("livekit").setLevel(logging.CRITICAL)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--calls", type=int, required=True)
    ap.add_argument("--size", type=int, default=4)
    ap.add_argument("--spread", type=int, default=60, help="các cuộc bắt đầu rải trong bấy nhiêu giây")
    ap.add_argument("--quiet", type=int, default=60)
    ap.add_argument("--drop-ratio", type=float, default=0.2)
    ap.add_argument("--drop-watch", type=int, default=90)
    ap.add_argument("--sync-seconds", type=int, default=10, help="GROUP_CALL_SYNC_SECONDS của backend")
    ap.add_argument("--base", default="http://host.docker.internal:8001")
    ap.add_argument("--livekit-url", default="ws://127.0.0.1:7880")
    ap.add_argument("--tokens", default="/benchmark/shared/data/tokens.csv")
    ap.add_argument("--pg", default="postgresql://postgres:postgres@host.docker.internal:5433/teamchat_bench")
    ap.add_argument("--note", default="")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    res = asyncio.run(run(args))
    res.update(note=args.note, finished=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    Path(args.out).write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    a = res["api"]
    print("   API p95 (ms): " + ", ".join(f"{k} {v['p95']}" for k, v in a.items()))
    print(f"   tới JOINED p95 {res['joined_ms']['p95']} ms; lỗi {res['errors']}")
    print(f"   rớt mạng: phát hiện p95 {res['drop']['detect_s']['p95']} ms, xóa p95 {res['drop']['remove_s']['p95']} ms, "
          f"chưa xóa {res['drop']['not_removed']}")


if __name__ == "__main__":
    main()
