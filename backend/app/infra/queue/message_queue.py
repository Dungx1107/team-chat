"""Hàng đợi tin nhắn trên Redis (Queue-Based Load Leveling), bản có phục hồi sự cố.

So với bản cũ:
  * Mỗi consumer (mỗi worker) có danh sách xử lý RIÊNG  queue:messages:processing:<consumer_id>  và
    gửi nhịp tim (heartbeat) vào ZSET queue:messages:consumers. Consumer nào quá MESSAGE_QUEUE_LEASE_SECONDS
    không có nhịp tim bị coi là đã chết; job trong danh sách của nó được đẩy lại hàng chính (reap_expired).
  * Chống ghi trùng: mỗi job có job_id. begin() cấp "claim" cho consumer, mark_done() ghi dấu đã xong;
    job đã xong thì bỏ qua, job đang do consumer còn sống xử lý thì hoãn. Đảm bảo "ít nhất một lần",
    chỉ trùng nếu worker chết đúng giữa lúc DB commit và mark_done (cửa sổ rất hẹp).
  * Lỗi hạ tầng: thử lại có backoff mũ qua ZSET queue:messages:delayed, quá MESSAGE_QUEUE_MAX_ATTEMPTS thì
    vào danh sách chết queue:messages:dead (không lặp vô hạn).
  * Thống kê trong hash queue:messages:stats (enqueued, rejected_full, processed, retried, dead, recovered,
    duplicates_skipped, dropped_business, latency_ms_sum, latency_count) để /health và bench_queue.py đọc.
  * enqueue() bọc lỗi Redis thành QueueUnavailable để router có thể ghi thẳng DB thay vì trả 500.
  * Consumer dùng socket_timeout 5 s (lớn hơn timeout BLMOVE) và health_check_interval: kết nối nửa chết không treo mãi.

Cần Redis >= 6.2 (LMOVE/BLMOVE) và redis-py >= 5.0.1 (aclose; có fallback sang close).
Tham số đọc từ biến môi trường (hoặc settings nếu bạn khai báo): MESSAGE_QUEUE_LEASE_SECONDS (30),
MESSAGE_QUEUE_MAX_ATTEMPTS (5), MESSAGE_QUEUE_RETRY_BASE_SECONDS (1.0), MESSAGE_QUEUE_DEAD_NAME.
"""
import json
import logging
import os
import random
import time
import uuid
from typing import Any, Dict, List, Optional

import redis.asyncio as redis
from app.config import settings

logger = logging.getLogger(__name__)


def _cfg(name: str, default, cast=str):
    return cast(os.environ.get(name, getattr(settings, name, default)))


class QueueUnavailable(Exception):
    """Redis không nhận được job (lỗi mạng/timeout). Router nên ghi thẳng DB hoặc trả 503."""


_ENQUEUE_LUA = """-- enqueue
local current = redis.call('LLEN', KEYS[1])
if current >= tonumber(ARGV[1]) then
  redis.call('HINCRBY', KEYS[2], 'rejected_full', 1)
  return -1
end
redis.call('HINCRBY', KEYS[2], 'enqueued', 1)
return redis.call('LPUSH', KEYS[1], ARGV[2])
"""

# KEYS[1]=consumers ZSET, ARGV[1]=consumer_id
_HEARTBEAT_LUA = """-- heartbeat
local t = redis.call('TIME')
redis.call('ZADD', KEYS[1], tonumber(t[1]), ARGV[1])
return tonumber(t[1])
"""

# KEYS[1]=consumers, KEYS[2]=queue, KEYS[3]=stats; ARGV[1]=lease, ARGV[2]=tiền tố danh sách xử lý
_REAP_LUA = """-- reap
local t = redis.call('TIME')
local cutoff = tonumber(t[1]) - tonumber(ARGV[1])
local dead = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', cutoff)
local moved = 0
for _, cid in ipairs(dead) do
  local plist = ARGV[2] .. cid
  while moved < 5000 do
    local v = redis.call('LMOVE', plist, KEYS[2], 'RIGHT', 'RIGHT')
    if not v then break end
    moved = moved + 1
  end
  if redis.call('LLEN', plist) == 0 then redis.call('ZREM', KEYS[1], cid) end
end
if moved > 0 then redis.call('HINCRBY', KEYS[3], 'recovered', moved) end
return moved
"""

# KEYS[1]=delayed ZSET, KEYS[2]=queue; ARGV[1]=số job tối đa mỗi lần
_PROMOTE_LUA = """-- promote
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
local ready = redis.call('ZRANGEBYSCORE', KEYS[1], '-inf', now, 'LIMIT', 0, tonumber(ARGV[1]))
for _, v in ipairs(ready) do
  redis.call('ZREM', KEYS[1], v)
  redis.call('RPUSH', KEYS[2], v)
end
return #ready
"""

# KEYS[1]=claim, KEYS[2]=done, KEYS[3]=consumers; ARGV[1]=id mình, ARGV[2]=lease, ARGV[3]=TTL của claim
_BEGIN_LUA = """-- begin
if redis.call('EXISTS', KEYS[2]) == 1 then return 'done' end
local t = redis.call('TIME')
local now = tonumber(t[1])
local owner = redis.call('GET', KEYS[1])
if owner and owner ~= ARGV[1] then
  local hb = redis.call('ZSCORE', KEYS[3], owner)
  if hb and tonumber(hb) >= now - tonumber(ARGV[2]) then return 'busy' end
end
redis.call('SET', KEYS[1], ARGV[1], 'EX', tonumber(ARGV[3]))
return 'ok'
"""

# KEYS[1]=danh sách xử lý của mình, KEYS[2]=delayed, KEYS[3]=stats
# ARGV[1]=payload cũ, ARGV[2]=payload mới, ARGV[3]=trễ (giây), ARGV[4]=tên bộ đếm
_RETRY_LUA = """-- retry
redis.call('LREM', KEYS[1], 1, ARGV[1])
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
redis.call('ZADD', KEYS[2], now + tonumber(ARGV[3]), ARGV[2])
redis.call('HINCRBY', KEYS[3], ARGV[4], 1)
return 1
"""

# KEYS[1]=danh sách xử lý của mình, KEYS[2]=queue, KEYS[3]=consumers; ARGV[1]=id mình
_RELEASE_LUA = """-- release
local moved = 0
while true do
  local v = redis.call('LMOVE', KEYS[1], KEYS[2], 'RIGHT', 'RIGHT')
  if not v then break end
  moved = moved + 1
end
redis.call('ZREM', KEYS[3], ARGV[1])
return moved
"""

# KEYS[1]=queue, KEYS[2]=danh sách xử lý của mình; ARGV[1]=số job tối đa rút thêm (không block)
_DEQUEUE_BATCH_LUA = """-- dequeue_batch
local items = {}
local limit = tonumber(ARGV[1])
for i = 1, limit do
  local v = redis.call('LMOVE', KEYS[1], KEYS[2], 'RIGHT', 'LEFT')
  if not v then break end
  items[#items + 1] = v
end
return items
"""


async def _close(client) -> None:
    closer = getattr(client, "aclose", None) or client.close
    await closer()


class RedisMessageQueue:
    """Hàng đợi tin nhắn trên Redis theo mô hình Reliable Queue (BLMOVE) có lease."""

    def __init__(self, redis_url: str, queue_name: str, processing_queue_name: str, max_size: int,
                 dead_queue_name: Optional[str] = None, lease_seconds: Optional[float] = None,
                 max_attempts: Optional[int] = None, retry_base_seconds: Optional[float] = None):
        self.redis_url = redis_url
        self.queue_name = queue_name
        self.max_size = max_size
        self.processing_prefix = f"{processing_queue_name}:"
        self.delayed_name = f"{queue_name}:delayed"
        self.dead_name = dead_queue_name or _cfg("MESSAGE_QUEUE_DEAD_NAME", f"{queue_name}:dead")
        self.stats_name = f"{queue_name}:stats"
        self.consumers_name = f"{queue_name}:consumers"
        self.claim_prefix = f"{queue_name}:claim:"
        self.done_prefix = f"{queue_name}:done:"
        self.lease_seconds = float(
            lease_seconds if lease_seconds is not None else _cfg("MESSAGE_QUEUE_LEASE_SECONDS", 30, float))
        self.max_attempts = int(
            max_attempts if max_attempts is not None else _cfg("MESSAGE_QUEUE_MAX_ATTEMPTS", 5, int))
        self.retry_base = float(
            retry_base_seconds if retry_base_seconds is not None else _cfg("MESSAGE_QUEUE_RETRY_BASE_SECONDS", 1.0,
                                                                           float))
        self.consumer_id = ""
        self.processing_name = ""
        self._producer: Optional[redis.Redis] = None
        self._consumer: Optional[redis.Redis] = None

    async def startup(self) -> None:
        # consumer_id tạo ở đây (sau khi uvicorn đã tách worker) để mỗi tiến trình có id riêng
        self.consumer_id = f"{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.processing_name = self.processing_prefix + self.consumer_id
        self._producer = redis.from_url(self.redis_url, decode_responses=True,
                                        socket_timeout=1.0, socket_connect_timeout=1.0)
        # consumer chỉ dùng cho BLMOVE (timeout 1 s): socket_timeout 5 s để kết nối nửa chết không treo mãi
        self._consumer = redis.from_url(self.redis_url, decode_responses=True, socket_timeout=5.0,
                                        socket_connect_timeout=2.0, health_check_interval=30)
        p = self._producer
        self._enqueue_s = p.register_script(_ENQUEUE_LUA)
        self._heartbeat_s = p.register_script(_HEARTBEAT_LUA)
        self._reap_s = p.register_script(_REAP_LUA)
        self._promote_s = p.register_script(_PROMOTE_LUA)
        self._begin_s = p.register_script(_BEGIN_LUA)
        self._retry_s = p.register_script(_RETRY_LUA)
        self._release_s = p.register_script(_RELEASE_LUA)
        self._dequeue_batch_s = p.register_script(_DEQUEUE_BATCH_LUA)
        await self.heartbeat()
        logger.info("RedisMessageQueue sẵn sàng (consumer=%s, lease=%.0fs, tối đa %d lần thử)",
                    self.consumer_id, self.lease_seconds, self.max_attempts)

    async def shutdown(self) -> None:
        for client in (self._consumer, self._producer):
            if client:
                await _close(client)
        self._consumer = self._producer = None

    def _require(self) -> redis.Redis:
        if not self._producer:
            raise RuntimeError("RedisMessageQueue chưa được khởi tạo")
        return self._producer

    # ---------- Producer ----------
    async def enqueue(self, job_data: Dict[str, Any]) -> bool:
        """Đẩy job vào hàng đợi. False nếu hàng đợi đầy; QueueUnavailable nếu Redis lỗi."""
        self._require()
        job = dict(job_data)
        job.setdefault("job_id", uuid.uuid4().hex)
        job.setdefault("enqueued_at", time.time())
        job.setdefault("attempts", 0)
        payload = json.dumps(job, ensure_ascii=False)
        try:
            res = await self._enqueue_s(keys=[self.queue_name, self.stats_name], args=[self.max_size, payload])
        except Exception as exc:  # redis.RedisError, OSError, TimeoutError
            raise QueueUnavailable(str(exc)) from exc
        return int(res) != -1

    # ---------- Consumer ----------
    async def dequeue_for_processing(self, timeout: int = 1) -> Optional[str]:
        if not self._consumer:
            raise RuntimeError("RedisMessageQueue chưa được khởi tạo")
        return await self._consumer.blmove(first_list=self.queue_name, second_list=self.processing_name,
                                           timeout=timeout, src="RIGHT", dest="LEFT")

    async def ack(self, raw_payload: str) -> None:
        await self._require().lrem(self.processing_name, 1, raw_payload)

    async def begin(self, job_id: str) -> str:
        """'ok' xử lý được | 'done' đã xong rồi | 'busy' consumer khác còn sống đang xử lý."""
        return await self._begin_s(keys=[self.claim_prefix + job_id, self.done_prefix + job_id, self.consumers_name],
                                   args=[self.consumer_id, self.lease_seconds, 300])

    async def mark_done(self, job_id: str) -> None:
        pipe = self._require().pipeline()
        pipe.set(self.done_prefix + job_id, "1", ex=3600)
        pipe.delete(self.claim_prefix + job_id)
        await pipe.execute()

    async def defer(self, raw_payload: str, delay: float, stat: str = "deferred") -> None:
        """Hoãn job (không tính là lần thử lỗi)."""
        await self._retry_s(keys=[self.processing_name, self.delayed_name, self.stats_name],
                            args=[raw_payload, raw_payload, delay, stat])

    async def fail(self, raw_payload: str, job: Dict[str, Any], exc: Exception) -> str:
        """Lỗi hạ tầng: hẹn thử lại với backoff mũ, hoặc đưa vào danh sách chết. Trả 'retry' | 'dead'."""
        job = dict(job)
        attempts = int(job.get("attempts", 0)) + 1
        job["attempts"], job["last_error"] = attempts, f"{type(exc).__name__}: {str(exc)[:150]}"
        new_raw = json.dumps(job, ensure_ascii=False)
        if attempts >= self.max_attempts:
            await self.dead_letter(raw_payload, new_raw)
            return "dead"
        delay = min(30.0, self.retry_base * (2 ** (attempts - 1))) * random.uniform(0.8, 1.2)
        await self._retry_s(keys=[self.processing_name, self.delayed_name, self.stats_name],
                            args=[raw_payload, new_raw, delay, "retried"])
        return "retry"

    async def dead_letter(self, raw_payload: str, dead_payload: Optional[str] = None) -> None:
        pipe = self._require().pipeline()
        pipe.lrem(self.processing_name, 1, raw_payload)
        pipe.lpush(self.dead_name, dead_payload or raw_payload)
        pipe.hincrby(self.stats_name, "dead", 1)
        await pipe.execute()

    async def requeue(self, raw_payload: str) -> None:
        """Tương thích bản cũ: thử lại ngay (không tăng số lần thử)."""
        await self.defer(raw_payload, 0.0, "requeued")

    async def record_processed(self, latency_ms: float) -> None:
        pipe = self._require().pipeline()
        pipe.hincrby(self.stats_name, "processed", 1)
        pipe.hincrby(self.stats_name, "latency_ms_sum", int(max(0.0, latency_ms)))
        pipe.hincrby(self.stats_name, "latency_count", 1)
        await pipe.execute()

    async def incr_stat(self, name: str, n: int = 1) -> None:
        await self._require().hincrby(self.stats_name, name, n)

    async def dequeue_batch(self, max_batch: int = 50, timeout: int = 1) -> List[str]:
        """Chờ tin đầu tiên bằng BLMOVE (0ms trễ khi vắng), sau đó vét thêm tối đa max_batch - 1 tin."""
        first = await self.dequeue_for_processing(timeout=timeout)
        if not first:
            return []
        if max_batch <= 1:
            return [first]
        rest = await self._dequeue_batch_s(
            keys=[self.queue_name, self.processing_name],
            args=[max_batch - 1],
        )
        return [first, *rest]

    async def begin_batch(self, job_ids: List[str]) -> List[str]:
        """Kiểm tra chống trùng & cấp claim cho cả lô trong 1 vòng gọi Redis."""
        if not job_ids:
            return []
        pipe = self._require().pipeline(transaction=False)
        for jid in job_ids:
            await self._begin_s(
                keys=[self.claim_prefix + jid, self.done_prefix + jid, self.consumers_name],
                args=[self.consumer_id, self.lease_seconds, 300],
                client=pipe,
            )
        states = await pipe.execute()
        assert len(states) == len(job_ids), "begin_batch: pipeline không trả đủ kết quả"
        return states

    async def complete_batch(
            self,
            raw_payloads: List[str],
            job_ids: List[Optional[str]],
            latencies_ms: List[float],
    ) -> None:
        """Đánh dấu done + xóa claim + ack + cộng thống kê cả lô trong 1 pipeline duy nhất."""
        if not raw_payloads:
            return
        pipe = self._require().pipeline(transaction=False)
        for jid in job_ids:
            if jid:
                pipe.set(self.done_prefix + jid, "1", ex=3600)
                pipe.delete(self.claim_prefix + jid)
        for raw in raw_payloads:
            pipe.lrem(self.processing_name, 1, raw)
        pipe.hincrby(self.stats_name, "processed", len(raw_payloads))
        if latencies_ms:
            total_latency = int(sum(max(0.0, ms) for ms in latencies_ms))
            pipe.hincrby(self.stats_name, "latency_ms_sum", total_latency)
            pipe.hincrby(self.stats_name, "latency_count", len(latencies_ms))
        await pipe.execute()

    # ---------- Bảo trì: nhịp tim, thu hồi job của consumer chết, đưa job hẹn giờ về hàng chính ----------
    async def heartbeat(self) -> None:
        await self._heartbeat_s(keys=[self.consumers_name], args=[self.consumer_id])

    async def reap_expired(self) -> int:
        return int(await self._reap_s(keys=[self.consumers_name, self.queue_name, self.stats_name],
                                      args=[self.lease_seconds, self.processing_prefix]))

    async def promote_delayed(self, limit: int = 200) -> int:
        return int(await self._promote_s(keys=[self.delayed_name, self.queue_name], args=[limit]))

    async def release_own(self) -> int:
        """Tắt êm: trả các job còn nằm trong danh sách của mình về hàng chính."""
        return int(await self._release_s(keys=[self.processing_name, self.queue_name, self.consumers_name],
                                         args=[self.consumer_id]))

    # ---------- Quan sát ----------
    async def stats(self) -> Dict[str, Any]:
        """Cho /health: độ dài hàng đợi, số job đang xử lý, tuổi job cũ nhất, bộ đếm tích lũy."""
        p = self._require().pipeline(transaction=False)
        p.llen(self.queue_name)
        p.zcard(self.delayed_name)
        p.llen(self.dead_name)
        p.hgetall(self.stats_name)
        p.zrange(self.consumers_name, 0, -1)
        p.lindex(self.queue_name, -1)
        queued, delayed, dead, counters, consumers, tail = await p.execute()
        processing = 0
        if consumers:
            p2 = self._require().pipeline(transaction=False)
            for cid in consumers:
                p2.llen(self.processing_prefix + cid)
            processing = sum(await p2.execute())
        oldest_age = None
        if tail:
            try:
                oldest_age = round(time.time() - float(json.loads(tail).get("enqueued_at")), 2)
            except Exception:
                pass
        counters = {k: int(v) for k, v in counters.items()}
        mean_latency = (counters.get("latency_ms_sum", 0) / counters["latency_count"]) if counters.get(
            "latency_count") else None
        return {"queued": queued, "processing": processing, "delayed": delayed, "dead": dead,
                "consumers": len(consumers), "oldest_job_age_s": oldest_age,
                "mean_enqueue_to_persist_ms": round(mean_latency, 1) if mean_latency is not None else None,
                "counters": counters}


message_queue = RedisMessageQueue(
    redis_url=settings.REDIS_URL,
    queue_name=settings.MESSAGE_QUEUE_NAME,
    processing_queue_name=settings.MESSAGE_PROCESSING_QUEUE_NAME,
    max_size=settings.MAX_QUEUE_SIZE,
)
