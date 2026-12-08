"""Admission Bulkhead: ngân sách chung cho upload/download attachment mỗi worker.

Đặt trước RateLimitMiddleware để từ chối trước buffering body/multipart.
Không dùng ngân sách này cho text, avatar hoặc health probes.
"""
import asyncio
import logging
import re

from anyio import BrokenResourceError, ClosedResourceError
from starlette.requests import ClientDisconnect
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger(__name__)
UPLOAD_PATH = re.compile(r"^/api/rooms/\d+/messages/upload/?$")
DOWNLOAD_PATH = re.compile(r"^/api/attachments/\d+/?$")


class FileBulkheadMiddleware:
    def __init__(self, app: ASGIApp, enabled: bool = True,
                 max_concurrent: int = 16, retry_after_seconds: int = 1):
        if max_concurrent < 1 or retry_after_seconds < 1:
            raise ValueError("File Bulkhead cần giới hạn và Retry-After lớn hơn 0")
        self.app = app
        self.enabled = enabled
        self.max_concurrent = max_concurrent
        self.retry_after = str(retry_after_seconds)
        # Strong references: request bị hủy vẫn phải tính công việc chưa kết thúc.
        self._transfers: set[asyncio.Task] = set()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        kind = None
        if self.enabled and scope["type"] == "http":
            method, path = scope.get("method"), scope.get("path", "")
            if method == "POST" and UPLOAD_PATH.fullmatch(path):
                kind = "upload"
            elif method == "GET" and DOWNLOAD_PATH.fullmatch(path):
                kind = "download"
        if kind is None:
            await self.app(scope, receive, send)
            return

        # Không await giữa kiểm tra và nhận slot: nguyên tử trong event loop này.
        if len(self._transfers) >= self.max_concurrent:
            await JSONResponse(
                status_code=503,
                content={
                    "detail": "Hệ thống đang bận xử lý tệp, vui lòng thử lại sau.",
                    "code": f"{kind}_bulkhead_full",
                },
                headers={"Retry-After": self.retry_after},
            )(scope, receive, send)
            return

        task = asyncio.create_task(self._run_transfer(scope, receive, send))
        self._transfers.add(task)
        task.add_done_callback(self._finished)
        # Hủy phần chờ HTTP không hủy app đang sở hữu file/stream/DB cleanup.
        # Sync thread không dừng theo cancellation; chỉ trả slot khi app kết thúc.
        await asyncio.shield(task)

    async def _run_transfer(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app(scope, receive, send)

    def _finished(self, task: asyncio.Task) -> None:
        self._transfers.discard(task)
        if not task.cancelled():
            exc = task.exception()
            if exc is not None and not isinstance(
                exc, (ClientDisconnect, BrokenResourceError, ClosedResourceError)
            ):
                logger.error("Attachment transfer kết thúc với lỗi %s", type(exc).__name__)
