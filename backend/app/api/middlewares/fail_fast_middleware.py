"""Fail-fast: thành phần critical (DB) đã được xác nhận hỏng thì trả 503 ngay.

Không có lớp này, mỗi request khi DB treo sẽ chờ tới hết thời gian chờ kết nối, giữ
luồng xử lý, và đến lúc luồng cạn thì cả những request không cần DB cũng nghẽn theo.
Middleware chỉ đọc trạng thái do HealthMonitor đã đo sẵn nên không tốn I/O; khi DB
phục hồi, monitor tự mở lại (giống Circuit Breaker nhưng trạng thái do phép thử
chủ động quyết định, không phải do đếm lỗi của request thật).
"""
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


class FailFastMiddleware:
    def __init__(self, app: ASGIApp, monitor, enabled: bool = True,
                 prefixes: tuple = ("/api/",), retry_after_seconds: int = 5):
        self.app = app
        self.monitor = monitor
        self.enabled = enabled
        self.prefixes = prefixes
        self.retry_after = str(retry_after_seconds)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.enabled and scope["type"] == "http" and scope["path"].startswith(self.prefixes):
            down = self.monitor.critical_down()
            if down:
                response = JSONResponse(
                    status_code=503,
                    content={
                        "detail": "Hệ thống đang mất kết nối tới máy chủ dữ liệu, vui lòng thử lại sau ít phút",
                        "unavailable": down,
                    },
                    headers={"Retry-After": self.retry_after},
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
