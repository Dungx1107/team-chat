"""Các endpoint kiểm tra sức khỏe (công khai, không cần đăng nhập).

/health        giữ nguyên như cũ để các bộ đo trước đây vẫn dùng được
/health/live   tiến trình còn sống không: Docker dùng để tự khởi động lại khi treo.
               KHÔNG kiểm tra DB, nếu không DB hỏng sẽ khiến backend bị khởi động lại
               liên tục mà không giải quyết được gì.
/health/ready  hệ thống có phục vụ được không, kèm trạng thái từng thành phần.
               503 khi thành phần critical hỏng (load balancer ngừng chuyển request vào).
"""
from fastapi import APIRouter, Response

from app.api.dependencies import health_monitor, room_cache
from app.config import settings
from app.infra.realtime.connection_manager import connection_manager

router = APIRouter(tags=["Health"])


@router.get("/health")
def health_check():
    return {
        "status": "ok",
        "service": "team-chat-api",
        "version": "2.0.0",
        "online_users": len(connection_manager.online_user_ids()),
        "cache": room_cache.stats() if room_cache else None,
    }


@router.get("/health/live")
async def liveness(response: Response):
    # async và không I/O: nếu event loop bị chặn hay treo, request này không được trả lời
    if not health_monitor.is_alive():
        response.status_code = 503
        return {"status": "down", "reason": "vòng kiểm tra sức khỏe đã ngừng chạy"}
    return {"status": "ok"}


@router.get("/health/ready")
async def readiness(response: Response):
    snapshot = health_monitor.snapshot()
    if snapshot["status"] == "down":
        response.status_code = 503
        response.headers["Retry-After"] = str(int(settings.HEALTH_CHECK_INTERVAL_SECONDS))
    return snapshot
