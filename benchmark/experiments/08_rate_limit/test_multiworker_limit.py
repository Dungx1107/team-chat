#!/usr/bin/env python3
"""Kiểm chứng rate limit khi chạy NHIỀU worker, và các lỗi đã sửa trong rate_limit_middleware.py.

Đặt tại benchmark/experiments/08_rate_limit/. Cần: pip install aiohttp; docker CLI nếu dùng
--redis-container (để đặt lại bộ đếm, đọc TTL). Chạy trên MÔI TRƯỜNG ĐO (docker-compose.bench.yml),
gọi THẲNG backend (mặc định :8001) để các kết nối được chia cho các worker; backend nên chạy >= 2 worker
(4 là tốt nhất), và hạn mức phải là mặc định (60 tin/phút, 50 MB/5 phút) -- khác thì truyền --limit / --upload-limit-mb.

Các ca:
  T1  chat nhiều worker     bắn limit+40 POST đồng thời, mỗi request một kết nối mới -> ĐÚNG `limit` request
                            lọt qua (nếu mỗi worker đếm riêng sẽ lọt tới limit x số worker); bộ đếm Redis = số request
  T2  TTL                   key chat có TTL trong (0, 60]
  T3  khóa vĩnh viễn        PERSIST (giả lập key mất TTL như bản cũ) -> request vẫn bị chặn nhưng key được gắn lại TTL
  T3b hết cửa sổ            EXPIRE 3 giây rồi gửi lại -> hết bị chặn
  T4  race upload           gửi đồng thời nhiều tệp -> số tệp lọt qua = floor(hạn mức / cỡ tệp), không hơn
  T5a chunked hợp lệ        multipart gửi dạng chunked (không Content-Length): router nhận đủ (201), bộ đếm = số byte thật
  T5b chunked quá trần      body 45 MB chunked -> bị cắt (413) thay vì gom hết vào RAM
  T6  Redis sập (tùy chọn)  --with-redis-down: dừng Redis, POST tin nhắn vẫn qua nhanh (fail-open), rồi bật lại

Kết quả: in bảng PASS/FAIL, ghi JSON vào --out, thoát mã khác 0 nếu có ca FAIL.
"""
import argparse
import asyncio
import json
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import aiohttp

MB = 1024 * 1024
HERE = Path(__file__).resolve().parent
RESET_LUA = ("for _,k in ipairs(redis.call('keys','rl:*')) do redis.call('del',k) end "
             "for _,k in ipairs(redis.call('keys','rate_limit:*')) do redis.call('del',k) end return 1")
RESULTS = []


def record(name, passed, detail):
    RESULTS.append(
        {"test": name, "result": "PASS" if passed else ("SKIP" if passed is None else "FAIL"), "detail": detail})
    print(f"[{RESULTS[-1]['result']}] {name}: {detail}", flush=True)


def redis_cli(a, *args):
    if args and args[0].startswith("--"):
        cmd = ["docker", "exec", a.redis_container, "redis-cli", *args, "-n", "1"]
    else:
        cmd = ["docker", "exec", a.redis_container, "redis-cli", "-n", "1", *args]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    return out.stdout.strip()


def reset_limits(a):
    if a.redis_container:
        redis_cli(a, "EVAL", RESET_LUA, "0")
        left = redis_cli(a, "--scan", "--pattern", "rl:*").split() + redis_cli(a, "--scan", "--pattern",
                                                                               "rate_limit:*").split()
        if left:
            print(f"!! Đặt lại bộ đếm không xóa hết key {left}: kết quả các ca sau có thể sai", flush=True)


def find_key(a, pattern):
    keys = redis_cli(a, "--scan", "--pattern", pattern).split()
    return keys[0] if len(keys) == 1 else None


def detect_workers(a):
    if not a.backend_container:
        return None
    out = subprocess.run(["docker", "top", a.backend_container], capture_output=True, text=True, timeout=20).stdout
    spawn = sum("spawn_main" in line for line in out.splitlines())
    return spawn or sum(("uvicorn" in line or "gunicorn" in line) for line in out.splitlines())


def multipart(file_bytes):
    boundary = uuid.uuid4().hex
    head = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="t.bin"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n").encode()
    return head + file_bytes + f"\r\n--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


async def stream(body, piece=64 * 1024):
    for i in range(0, len(body), piece):
        yield body[i:i + piece]


async def login(session, a):
    async with session.post(f"{a.base_url}/api/auth/login", json={"email": a.email, "password": a.password}) as r:
        if r.status != 200:
            sys.exit(f"Đăng nhập thất bại ({r.status}): kiểm tra --base-url/--email/--password")
        return (await r.json())["access_token"]


async def post_msg(session, a, token):
    t = time.time()
    try:
        async with session.post(f"{a.base_url}/api/rooms/{a.room_id}/messages", json={"content": "rate-limit test"},
                                headers={"Authorization": f"Bearer {token}"}) as r:
            await r.read()
            return r.status, r.headers.get("Retry-After"), time.time() - t
    except Exception as e:
        return type(e).__name__, None, time.time() - t


async def post_upload(session, a, token, file_bytes):
    data = aiohttp.FormData()
    data.add_field("file", file_bytes, filename="t.bin", content_type="application/octet-stream")
    try:
        async with session.post(f"{a.base_url}/api/rooms/{a.room_id}/messages/upload", data=data,
                                headers={"Authorization": f"Bearer {token}"}) as r:
            await r.read()
            return r.status
    except Exception as e:
        return type(e).__name__


async def run(a):
    # force_close: mỗi request một kết nối TCP mới để kernel chia đều cho các worker
    conn = aiohttp.TCPConnector(force_close=True, limit=0)
    async with aiohttp.ClientSession(connector=conn, timeout=aiohttp.ClientTimeout(total=180)) as s:
        token = await login(s, a)
        have_redis = bool(a.redis_container)
        if not have_redis:
            print("!! Không có --redis-container: không đặt lại được bộ đếm, T2/T3/T5a sẽ bị bỏ qua. "
                  "Chạy lại sau 5 phút hoặc đổi user nếu T1/T4 báo sai.", flush=True)

        # ---- T1 ----
        reset_limits(a)
        n = a.limit + 40
        res = await asyncio.gather(*[post_msg(s, a, token) for _ in range(n)])
        statuses = [r[0] for r in res]
        blocked = statuses.count(429)
        passed_limiter = n - blocked
        net_err = [x for x in statuses if not isinstance(x, int)]
        retry = [r[1] for r in res if r[0] == 429]
        hint = " (không có 429 nào: hạn mức của môi trường đang cao hơn --limit?)" if blocked == 0 else ""
        record("T1 chat nhiều worker", passed_limiter == a.limit and not net_err,
               f"gửi {n}, lọt qua giới hạn {passed_limiter} (cần đúng {a.limit}), chặn {blocked}, lỗi mạng {len(net_err)}{hint}")
        record("T1b Retry-After", all(x and 1 <= int(x) <= 60 for x in retry) if retry else False,
               f"{len(retry)} phản hồi 429, mẫu: {retry[:3]}")

        if have_redis:
            keys = redis_cli(a, "--scan", "--pattern", "*").split()
            if not any(k.startswith("rl:msg:") for k in keys):
                if any(k.startswith("rate_limit:msg:") for k in keys):
                    print(
                        "!! Redis có key kiểu CŨ rate_limit:msg:* => backend đang chạy middleware CŨ, cần build lại image "
                        "(up -d --build backend). Các ca T1b/T2/T3/T5 chỉ có ý nghĩa với bản mới.", flush=True)
                else:
                    print("!! Không thấy key rate limit nào trong Redis này => backend có thể đang dùng một Redis khác "
                          "(kiểm tra REDIS_URL của backend, và --redis-container).", flush=True)

        # ---- T2, T3 ----
        key = find_key(a, "rl:msg:*") if have_redis else None
        if not key:
            for t in ("T2 TTL + bộ đếm", "T3 key mất TTL", "T3b hết cửa sổ"):
                record(t, None, "bỏ qua (không có --redis-container hoặc không tìm thấy đúng 1 key rl:msg:*)")
        else:
            ttl, count = int(redis_cli(a, "TTL", key)), int(redis_cli(a, "GET", key))
            record("T2 TTL + bộ đếm", 0 < ttl <= 60 and count == n, f"TTL={ttl}s, bộ đếm={count} (cần = {n} request)")
            redis_cli(a, "PERSIST", key)
            st = (await post_msg(s, a, token))[0]
            ttl2 = int(redis_cli(a, "TTL", key))
            record("T3 key mất TTL", st == 429 and ttl2 > 0,
                   f"trạng thái {st}, TTL sau request = {ttl2}s (cần > 0, bản cũ để -1)")
            redis_cli(a, "EXPIRE", key, "3")
            await asyncio.sleep(4)
            st = (await post_msg(s, a, token))[0]
            record("T3b hết cửa sổ", st != 429 and st != "timeout",
                   f"sau khi key hết hạn, trạng thái {st} (cần khác 429)")

        # ---- T4 ----
        reset_limits(a)
        file_bytes = b"\x00" * int(a.file_mb * MB)
        k = int(a.upload_limit_mb // a.file_mb) + 3
        expect = int(a.upload_limit_mb // a.file_mb)
        sts = await asyncio.gather(*[post_upload(s, a, token, file_bytes) for _ in range(k)])
        passed_u = sum(1 for x in sts if x != 429)
        record("T4 race upload", passed_u == expect,
               f"gửi đồng thời {k} tệp {a.file_mb} MB, lọt qua {passed_u} (cần đúng {expect}), trạng thái {sts}")

        # ---- T5 ----
        reset_limits(a)
        body, ctype = multipart(b"\x01" * (5 * MB))
        try:
            async with s.post(f"{a.base_url}/api/rooms/{a.room_id}/messages/upload", data=stream(body),
                              headers={"Authorization": f"Bearer {token}", "Content-Type": ctype}) as r:
                await r.read()
                st5 = r.status
        except Exception as e:
            st5 = type(e).__name__
        ukey = find_key(a, "rl:upload:*") if have_redis else None
        used = int(redis_cli(a, "GET", ukey)) if ukey else None
        if used is None:
            record("T5a chunked hợp lệ", st5 == 201, f"trạng thái {st5} (không đọc được bộ đếm)")
        else:
            record("T5a chunked hợp lệ", st5 == 201 and used == len(body),
                   f"trạng thái {st5} (cần 201 = router nhận đủ body), bộ đếm {used} byte (cần {len(body)})")
        reset_limits(a)
        big, ctype = multipart(b"\x02" * (45 * MB))
        t0 = time.time()
        try:
            async with s.post(f"{a.base_url}/api/rooms/{a.room_id}/messages/upload", data=stream(big),
                              headers={"Authorization": f"Bearer {token}", "Content-Type": ctype}) as r:
                await r.read()
                st5b = r.status
        except Exception as e:
            st5b = type(e).__name__
        record("T5b chunked quá trần",
               st5b in (413, "ServerDisconnectedError", "ClientOSError", "ClientConnectionResetError",
                        "ClientPayloadError"),
               f"trạng thái {st5b} sau {time.time() - t0:.1f}s (cần 413 hoặc server cắt kết nối)")

        # ---- T6 ----
        if a.with_redis_down:
            if not have_redis:
                record("T6 Redis sập", None, "cần --redis-container")
            else:
                print("!! Dừng Redis: Pub/Sub của backend sẽ hỏng tới khi restart backend", flush=True)
                subprocess.run(["docker", "stop", a.redis_container], capture_output=True, timeout=60)
                try:
                    out = [await post_msg(s, a, token) for _ in range(3)]
                finally:
                    subprocess.run(["docker", "start", a.redis_container], capture_output=True, timeout=60)
                    await asyncio.sleep(3)
                slow = max(o[2] for o in out)
                record("T6 Redis sập", all(o[0] == 201 for o in out) and slow < 3,
                       f"trạng thái {[o[0] for o in out]}, chậm nhất {slow:.2f}s (cần 201 và < 3s)")
        else:
            record("T6 Redis sập", None, "bỏ qua (thêm --with-redis-down để chạy)")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base-url", default="http://localhost:8001")
    p.add_argument("--email", default="user1@benchmark.com")
    p.add_argument("--password", default="Bench@12345")
    p.add_argument("--room-id", type=int, default=1)
    p.add_argument("--limit", type=int, default=60, help="RATE_LIMIT_MSG_PER_MINUTE của backend đang chạy")
    p.add_argument("--upload-limit-mb", type=float, default=50.0,
                   help="RATE_LIMIT_UPLOAD_MB_PER_5M của backend đang chạy")
    p.add_argument("--file-mb", type=float, default=15.0)
    p.add_argument("--redis-container", default="")
    p.add_argument("--backend-container", default="", help="để đếm số worker (docker top)")
    p.add_argument("--with-redis-down", action="store_true")
    p.add_argument("--out", type=Path, default=HERE / "results" / "multiworker_limit.json")
    a = p.parse_args()

    workers = detect_workers(a)
    print(f"Số worker phát hiện được: {workers if workers is not None else 'không rõ (thêm --backend-container)'}",
          flush=True)
    if workers is not None and workers < 2:
        print("!! Chỉ có 1 worker: T1 không chứng minh được tính đồng bộ giữa các worker", flush=True)
    asyncio.run(run(a))

    report = {"finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "workers_detected": workers,
              "settings": {k: str(v) if isinstance(v, Path) else v for k, v in vars(a).items() if k != "password"},
              "results": RESULTS}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    failed = [r for r in RESULTS if r["result"] == "FAIL"]
    print(f"\n=== {len(RESULTS) - len(failed)} đạt/bỏ qua, {len(failed)} FAIL -> {a.out} ===")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()

# python benchmark/experiments/08_rate_limit/test_multiworker_limit.py \
#   --base-url http://localhost:8001 \
#   --redis-container teamchat_bench_redis \
#   --backend-container teamchat_bench_backend \
#   --out benchmark/experiments/08_rate_limit/results/multiworker_limit.json