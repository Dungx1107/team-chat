"""Kiểm tra sức khỏe máy chủ LiveKit (SFU cho cuộc gọi nhóm).

Chỉ đọc cấu hình, không dùng LiveKitGateway nên không ảnh hưởng luồng gọi nhóm.
"""
import aiohttp

from app.domain.interfaces.health import CheckResult, HealthStatus, IHealthCheck


class LiveKitHealthCheck(IHealthCheck):
    name = "livekit"
    critical = False  # LiveKit hỏng chỉ mất gọi nhóm; chat và gọi 1-1 vẫn chạy
    slow_ms = 1000.0

    def __init__(self, api_url: str):
        # LiveKit trả "OK" ở đường dẫn gốc của cổng HTTP/signal
        url = api_url.rstrip("/")
        if url.startswith("ws://"):
            url = "http://" + url[5:]
        elif url.startswith("wss://"):
            url = "https://" + url[6:]
        self._url = url + "/"

    async def check(self) -> CheckResult:
        timeout = aiohttp.ClientTimeout(total=5)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(self._url) as response:
                if response.status >= 500:
                    return CheckResult(HealthStatus.DOWN, f"HTTP {response.status}")
        return CheckResult(HealthStatus.UP)
