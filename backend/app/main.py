import asyncio
import logging
from contextlib import suppress
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.infra.db.session import engine, Base
from app.infra.db.startup_migrations import apply_startup_migrations
import app.infra.db.models  # noqa: F401  -- nạp bảng vào metadata

from app.api.middlewares.auth_middleware import AuthenticationMiddleware
from app.api.middlewares.rate_limit_middleware import RateLimitMiddleware
from app.api.middlewares.file_bulkhead_middleware import FileBulkheadMiddleware
from app.api.middlewares.fail_fast_middleware import FailFastMiddleware
from app.api.routers import (
    auth_router,
    rooms_router,
    messages_router,
    users_router,
    ws_router,
    calls_router,
    health_router,
)
from app.infra.realtime.connection_manager import connection_manager
from app.api.dependencies import health_monitor
from app.services.health_monitor import BackgroundTaskHealthCheck
from app.api.dependencies import room_cache
from app.infra.realtime.connection_manager import connection_manager
from app.infra.queue.message_queue import message_queue
from app.services.message_consumer import run_message_consumer_worker

logging.basicConfig(level=logging.INFO)

Base.metadata.create_all(bind=engine)
# Keep existing PostgreSQL installations compatible with OAuth-only accounts.
# create_all() does not alter constraints on tables that already exist.
# Thêm lệnh mới vào cuối danh sách; mỗi lệnh chỉ chạy một lần (xem startup_migrations.py).
apply_startup_migrations(engine, [
    "ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL",
    "ALTER TABLE rooms ADD COLUMN IF NOT EXISTS theme_color VARCHAR(20)",
    "ALTER TABLE room_members ADD COLUMN IF NOT EXISTS nickname VARCHAR(100)",
    "ALTER TABLE room_members ALTER COLUMN nickname TYPE VARCHAR(100)",
    "ALTER TABLE call_participants ADD COLUMN IF NOT EXISTS connection_deadline TIMESTAMP",
    "ALTER TABLE call_participants ADD COLUMN IF NOT EXISTS session_id VARCHAR(100)",
    "ALTER TABLE calls ADD COLUMN IF NOT EXISTS media_cleanup_pending BOOLEAN NOT NULL DEFAULT FALSE",
    # Hàng đợi tin nhắn: chống ghi trùng khi xử lý lại job (INSERT ... ON CONFLICT (client_job_id)).
    # create_all chỉ tạo cột cho bảng mới; DB đã có bảng messages cần thêm bằng tay.
    # Tên index trùng tên ràng buộc unique mà create_all tạo, nên DB mới sẽ bỏ qua lệnh thứ hai.
    "ALTER TABLE messages ADD COLUMN IF NOT EXISTS client_job_id VARCHAR(64)",
    "CREATE UNIQUE INDEX IF NOT EXISTS messages_client_job_id_key ON messages (client_job_id)",
])

# Thư mục lưu tệp tải lên, gắn với Docker volume
Path(settings.UPLOAD_DIR).mkdir(parents=True, exist_ok=True)

app = FastAPI(
    title=settings.PROJECT_NAME,
    description="API dịch vụ chat nội bộ: phòng công khai/riêng tư, phân quyền, tệp đính kèm, biểu cảm và realtime qua WebSocket.",
    version="2.0.0",
    openapi_url="/api/openapi.json",
    docs_url="/docs",
    redoc_url="/redoc",
)

# 1. Rate Limit (Chạy ngay sau khi xác thực để có user_id)
app.add_middleware(
    RateLimitMiddleware,
    redis_url=settings.REDIS_URL,
    max_msg_per_minute=settings.RATE_LIMIT_MSG_PER_MINUTE,
    max_upload_mb=settings.RATE_LIMIT_UPLOAD_MB_PER_5M
)

# Đăng ký sau Rate Limit để chạy TRƯỚC nó, trước khi body được buffer/parse.
# Authentication, FailFast và CORS bên ngoài vẫn chạy trước admission.
app.add_middleware(
    FileBulkheadMiddleware,
    enabled=settings.FILE_BULKHEAD_ENABLED,
    max_concurrent=settings.FILE_BULKHEAD_MAX_CONCURRENT,
    retry_after_seconds=settings.FILE_BULKHEAD_RETRY_AFTER_SECONDS,
)

# 2. Xác thực tập trung
app.add_middleware(AuthenticationMiddleware)

# 3. Fail-fast: DB đã xác nhận hỏng thì trả 503 ngay, không để request treo.
#    Đặt ngoài xác thực/rate limit (không tốn thêm việc cho request chắc chắn lỗi),
#    nhưng trong CORS để trình duyệt vẫn đọc được phản hồi 503.
app.add_middleware(
    FailFastMiddleware,
    monitor=health_monitor,
    enabled=settings.HEALTH_GUARDS_ENABLED,
    retry_after_seconds=int(settings.HEALTH_CHECK_INTERVAL_SECONDS),
)

# 4. CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)

# 5. Routers
app.include_router(health_router)
app.include_router(auth_router, prefix="/api")
app.include_router(rooms_router, prefix="/api")
app.include_router(messages_router, prefix="/api")
app.include_router(users_router, prefix="/api")
app.include_router(calls_router, prefix="/api")
app.include_router(ws_router)  # /ws không nằm dưới /api

@app.on_event("startup")
async def on_startup():
    """Gắn event loop chính và khởi tạo kết nối Redis."""
    connection_manager.bind_loop(asyncio.get_running_loop())
    if settings.ENABLE_REDIS_PUBSUB:
        await connection_manager.startup()

    app.state.message_consumer_task = None
    if settings.ENABLE_MESSAGE_QUEUE:
        await message_queue.startup()
        app.state.message_consumer_task = asyncio.create_task(run_message_consumer_worker())
        # Chỉ theo dõi worker hàng đợi có còn chạy không, không đụng vào logic tiêu thụ
        health_monitor.register(BackgroundTaskHealthCheck(
            "message_consumer", lambda: app.state.message_consumer_task))

    app.state.group_reconciler = None
    if settings.livekit_configured:
        from app.infra.media.reconciler import reconcile_groups
        app.state.group_reconciler = asyncio.create_task(reconcile_groups())
        # Chỉ theo dõi task có còn chạy không, không đụng vào logic đối soát
        health_monitor.register(BackgroundTaskHealthCheck(
            "group_reconciler", lambda: app.state.group_reconciler))
    await health_monitor.start()
    logging.info("Team Chat API đã sẵn sàng, realtime đang bật (queue=%s)", settings.ENABLE_MESSAGE_QUEUE)
    logging.info("CORS origins cho phép: %s", settings.cors_origin_list)


@app.on_event("shutdown")
async def on_shutdown():
    """Đóng kết nối Redis và dừng các worker ngầm khi tắt app."""
    await health_monitor.stop()
    consumer_task = getattr(app.state, "message_consumer_task", None)
    if consumer_task:
        consumer_task.cancel()
        with suppress(asyncio.CancelledError):
            await consumer_task
    if settings.ENABLE_MESSAGE_QUEUE:
        await message_queue.shutdown()

    task = getattr(app.state, "group_reconciler", None)
    if task:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
    await connection_manager.shutdown()
