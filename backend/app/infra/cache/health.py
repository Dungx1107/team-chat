"""Kiểm tra sức khỏe Redis: chỉ PING bằng một kết nối riêng.

Không sửa RedisCache hay rate limiter; chúng đã tự xử lý khi Redis lỗi.
Phép thử này chỉ để biết và báo ra ngoài (Redis hỏng thì realtime giữa các worker
và rate limit bị ảnh hưởng).
"""
import redis.asyncio as redis

from app.domain.interfaces.health import CheckResult, HealthStatus, IHealthCheck


class RedisHealthCheck(IHealthCheck):
    name = "redis"
    critical = False
    slow_ms = 200.0

    def __init__(self, url: str):
        self._client = redis.from_url(url, socket_timeout=1, socket_connect_timeout=1)

    async def check(self) -> CheckResult:
        await self._client.ping()
        return CheckResult(HealthStatus.UP)
