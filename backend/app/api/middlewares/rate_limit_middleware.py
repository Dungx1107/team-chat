import time
import logging
import redis.asyncio as redis
from starlette.types import ASGIApp, Scope, Receive, Send
from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)


class RateLimitMiddleware:
    def __init__(self, app: ASGIApp, redis_url: str, max_msg_per_minute: int, max_upload_mb: float):
        self.app = app
        self.redis = redis.from_url(redis_url, decode_responses=True)
        self.max_msg = max_msg_per_minute
        self.max_upload = max_upload_mb

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = scope.get("method", "")

        if method == "POST":
            state = scope.get("state", {})
            user_id = state.get("user_id")

            if user_id:
                # 1. XỬ LÝ UPLOAD FILE (Kiểm tra chữ "upload" trong path)
                if "upload" in path:
                    # Đọc header content-length trước (nếu có)
                    headers = dict(scope.get("headers", []))
                    content_length = int(headers.get(b"content-length", 0))

                    # Nếu không có content-length (do chunked), ta phải đọc body
                    if content_length == 0:
                        body_chunks = []
                        while True:
                            message = await receive()
                            if message["type"] == "http.request":
                                body_chunks.append(message.get("body", b""))
                                if not message.get("more_body", False):
                                    break
                            elif message["type"] == "http.disconnect":
                                break
                        content_length = sum(len(chunk) for chunk in body_chunks)

                        # Hàm giả lập để chuyển dữ liệu đã đọc cho Router
                        async def receive_replay():
                            if body_chunks:
                                return {"type": "http.request", "body": body_chunks.pop(0),
                                        "more_body": bool(body_chunks)}
                            return await receive()

                        # Gán lại receive để dùng ở dưới
                        receive = receive_replay

                    file_size_mb = content_length / (1024 * 1024)
                    key = f"rate_limit:upload:{user_id}"

                    try:
                        current_mb = float(await self.redis.get(key) or 0)
                        logger.warning(
                            f"=== UPLOAD === User {user_id} | Đã up: {current_mb:.2f}MB | Chuẩn bị up: {file_size_mb:.2f}MB")

                        if current_mb + file_size_mb > self.max_upload:
                            logger.warning(f"=== CHẶN UPLOAD === Vượt quá {self.max_upload}MB")
                            response = JSONResponse(
                                status_code=429,
                                content={"detail": f"Vượt giới hạn upload. Tối đa {self.max_upload}MB / 5 phút."}
                            )
                            await response(scope, receive, send)
                            return

                        # Cộng dồn dung lượng mới và đặt TTL 300s
                        pipe = self.redis.pipeline()
                        pipe.incrbyfloat(key, file_size_mb)
                        if current_mb == 0:
                            pipe.expire(key, 300)
                        await pipe.execute()
                    except Exception as e:
                        logger.error(f"Lỗi Redis upload rate limit: {e}")

                    # Cho request đi tiếp với receive đã được xử lý
                    await self.app(scope, receive, send)
                    return

                # 2. XỬ LÝ CHAT (Gửi tin nhắn)
                elif "/messages" in path:
                    key = f"rate_limit:msg:{user_id}"
                    try:
                        count = await self.redis.incr(key)
                        if count == 1:
                            await self.redis.expire(key, 60)

                        if count > self.max_msg:
                            response = JSONResponse(
                                status_code=429,
                                content={"detail": f"Bạn đang gửi tin nhắn quá nhanh (Tối đa {self.max_msg} tin/phút)."}
                            )
                            await response(scope, receive, send)
                            return
                    except Exception as e:
                        logger.error(f"Lỗi RateLimit Chat Redis: {e}")

        await self.app(scope, receive, send)