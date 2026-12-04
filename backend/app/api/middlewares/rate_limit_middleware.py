"""Rate limit tầng ứng dụng (theo user_id), Redis làm bộ đếm chung cho mọi worker.

Thay đổi so với bản cũ:
  * Chat: INCR + EXPIRE gộp thành MỘT script Lua nguyên tử; key nào lỡ mất TTL (bản cũ để lại)
    được tự gắn lại TTL, không còn bị khóa vĩnh viễn. Trả thêm header Retry-After.
  * Upload: "kiểm tra rồi mới cộng" cũng thành một script nguyên tử -> nhiều upload đồng thời
    của cùng một user không thể cùng lọt qua. Đếm theo BYTE (số nguyên), không dùng float MB.
  * Upload không có Content-Length (chunked): đọc theo luồng, dừng NGAY khi vượt trần một request
    (413) hoặc vượt hạn mức còn lại (429), không gom cả body rồi mới kiểm tra.
  * Client Redis có timeout 0.5 s + ngắt mạch 5 s (giống RedisCache): Redis treo/sập thì cho qua
    (fail-open) chứ không làm treo mọi POST tin nhắn.
  * Khớp đường dẫn bằng regex đầy đủ, không còn `"/messages" in path` (từng bắt nhầm
    POST /api/messages/{id}/reactions) hay `"upload" in path`.
  * Tên key mới: rl:msg:<uid>, rl:upload:<uid> (đơn vị byte). Key cũ rate_limit:* tự hết hạn.

Cần redis-py >= 4.5 (redis.asyncio + register_script). Chữ ký hàm tạo giữ nguyên nên main.py
không phải sửa; max_request_mb là tham số tùy chọn (mặc định 30 MB, khớp client_max_body_size của nginx).
"""
import json
import logging
import re
import time
from typing import List, Optional, Tuple

import redis.asyncio as redis
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)

CHAT_WINDOW_S = 60
UPLOAD_WINDOW_S = 300
BREAK_SECONDS = 5.0

# Thêm regex vào đây nếu còn route khác cần giới hạn (vd ảnh đại diện).
MESSAGE_PATTERNS = (re.compile(r"^/api/rooms/\d+/messages/?$"),)
UPLOAD_PATTERNS = (re.compile(r"^/api/rooms/\d+/messages/upload/?$"),)

# KEYS[1]=key, ARGV[1]=cửa sổ (giây). Trả {số lần, TTL còn lại}.
_CHAT_LUA = """
local c = redis.call('INCR', KEYS[1])
local ttl = redis.call('TTL', KEYS[1])
if ttl < 0 then
  redis.call('EXPIRE', KEYS[1], ARGV[1])
  ttl = tonumber(ARGV[1])
end
return {c, ttl}
"""

# KEYS[1]=key, ARGV[1]=byte muốn thêm, ARGV[2]=hạn mức byte, ARGV[3]=cửa sổ (giây).
# Trả {1 nếu được cộng / 0 nếu vượt, tổng byte đã dùng, TTL còn lại}.
_UPLOAD_LUA = """
local cur = tonumber(redis.call('GET', KEYS[1]) or '0')
local add = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local win = tonumber(ARGV[3])
if cur + add > limit then
  local t = redis.call('TTL', KEYS[1])
  if t == -1 then
    redis.call('EXPIRE', KEYS[1], win)
    t = win
  end
  return {0, cur, t}
end
cur = redis.call('INCRBY', KEYS[1], add)
local t = redis.call('TTL', KEYS[1])
if t < 0 then
  redis.call('EXPIRE', KEYS[1], win)
  t = win
end
return {1, cur, t}
"""


async def _reject(send: Send, status: int, detail: str, retry_after: Optional[int] = None) -> None:
    body = json.dumps({"detail": detail}, ensure_ascii=False).encode()
    headers = [(b"content-type", b"application/json; charset=utf-8"),
               (b"content-length", str(len(body)).encode())]
    if retry_after:
        headers.append((b"retry-after", str(max(1, int(retry_after))).encode()))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def _content_length(scope: Scope) -> Optional[int]:
    for name, value in scope.get("headers", []):
        if name == b"content-length":
            try:
                return max(0, int(value))
            except ValueError:
                return None
    return None


def _replay(chunks: List[bytes], receive: Receive) -> Receive:
    """Phát lại phần body đã đọc cho router; hết thì trả về receive thật (để nhận http.disconnect)."""
    queue = list(chunks) or [b""]

    async def replay():
        if queue:
            body = queue.pop(0)
            return {"type": "http.request", "body": body, "more_body": bool(queue)}
        return await receive()

    return replay


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp, redis_url: str, max_msg_per_minute: int, max_upload_mb: float,
                 max_request_mb: float = 30.0):
        self.app = app
        self.redis = redis.from_url(redis_url, decode_responses=True,
                                    socket_timeout=0.5, socket_connect_timeout=0.5)
        self.max_msg = int(max_msg_per_minute)
        self.max_upload_bytes = int(max_upload_mb * 1024 * 1024)
        self.max_request_bytes = int(max_request_mb * 1024 * 1024)
        self._chat = self.redis.register_script(_CHAT_LUA)
        self._upload = self.redis.register_script(_UPLOAD_LUA)
        self._open_until = 0.0
        self._last_log = 0.0

    # ---------- ngắt mạch: Redis lỗi thì cho qua và ngừng gọi Redis một lúc ----------
    def _available(self) -> bool:
        return time.monotonic() >= self._open_until

    def _failed(self, action: str, exc: Exception) -> None:
        now = time.monotonic()
        self._open_until = now + BREAK_SECONDS
        if now - self._last_log > 30:
            self._last_log = now
            logger.warning("Rate limit: Redis lỗi khi %s, cho request đi qua và ngừng gọi Redis %.0f s: %s",
                           action, BREAK_SECONDS, exc)

    # ---------- ASGI ----------
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") != "POST":
            await self.app(scope, receive, send)
            return
        user_id = (scope.get("state") or {}).get("user_id")
        path = scope.get("path", "")
        if user_id:
            if any(p.match(path) for p in UPLOAD_PATTERNS):
                await self._handle_upload(scope, receive, send, user_id)
                return
            if any(p.match(path) for p in MESSAGE_PATTERNS):
                await self._handle_chat(scope, receive, send, user_id)
                return
        await self.app(scope, receive, send)

    async def _handle_chat(self, scope, receive, send, user_id) -> None:
        blocked_ttl = None
        if self._available():
            try:
                count, ttl = await self._chat(keys=[f"rl:msg:{user_id}"], args=[CHAT_WINDOW_S])
                if int(count) > self.max_msg:
                    blocked_ttl = int(ttl)
            except Exception as exc:
                self._failed("đếm tin nhắn", exc)
        if blocked_ttl is not None:
            await _reject(send, 429, f"Bạn đang gửi tin nhắn quá nhanh (tối đa {self.max_msg} tin/phút).",
                          retry_after=blocked_ttl)
            return
        await self.app(scope, receive, send)

    async def _peek(self, key: str) -> Tuple[int, int]:
        """(byte đã dùng, TTL) chỉ để dừng sớm; quyết định cuối cùng do script nguyên tử."""
        if not self._available():
            return 0, 0
        try:
            used = int(await self.redis.get(key) or 0)
            return used, int(await self.redis.ttl(key))
        except Exception as exc:
            self._failed("đọc hạn mức upload", exc)
            return 0, 0

    async def _reserve(self, key: str, size: int) -> Tuple[bool, int]:
        if not self._available():
            return True, 0
        try:
            ok, _used, ttl = await self._upload(keys=[key], args=[size, self.max_upload_bytes, UPLOAD_WINDOW_S])
            return bool(int(ok)), int(ttl)
        except Exception as exc:
            self._failed("cộng dồn upload", exc)
            return True, 0

    async def _handle_upload(self, scope, receive, send, user_id) -> None:
        key = f"rl:upload:{user_id}"
        declared = _content_length(scope)
        max_mb = self.max_upload_bytes // (1024 * 1024)

        if declared is not None and declared > self.max_request_bytes:
            await _reject(send, 413, "Tệp quá lớn.")
            return

        if declared is None:
            # Không có Content-Length (chunked): đọc theo luồng, dừng ngay khi vượt ngưỡng
            used, ttl = await self._peek(key)
            chunks: List[bytes] = []
            total = 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                body = message.get("body", b"")
                total += len(body)
                if total > self.max_request_bytes:
                    await _reject(send, 413, "Tệp quá lớn.")
                    return
                if used + total > self.max_upload_bytes:
                    await _reject(send, 429, f"Vượt giới hạn upload. Tối đa {max_mb}MB / 5 phút.",
                                  retry_after=ttl or UPLOAD_WINDOW_S)
                    return
                chunks.append(body)
                if not message.get("more_body", False):
                    break
            size = total
            receive = _replay(chunks, receive)
        else:
            size = declared

        allowed, ttl = await self._reserve(key, size)
        if not allowed:
            await _reject(send, 429, f"Vượt giới hạn upload. Tối đa {max_mb}MB / 5 phút.",
                          retry_after=ttl or UPLOAD_WINDOW_S)
            return
        await self.app(scope, receive, send)