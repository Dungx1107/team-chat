import asyncio
import logging
from contextlib import suppress
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.config import settings
from app.infra.db.session import engine, Base
import app.infra.db.models  # noqa: F401  -- nạp bảng vào metadata

from app.api.middlewares.auth_middleware import AuthenticationMiddleware
from app.api.middlewares.rate_limit_middleware import RateLimitMiddleware
from app.api.routers import (
    auth_router,
    rooms_router,
    messages_router,
    users_router,
    ws_router,
    calls_router,
)
from app.infra.realtime.connection_manager import connection_manager
from app.api.dependencies import room_cache
from app.infra.realtime.connection_manager import connection_manager
from app.infra.queue.message_queue import message_queue
from app.services.message_consumer import run_message_consumer_worker
from app.api.dependencies import room_cache

logging.basicConfig(level=logging.INFO)

Base.metadata.create_all(bind=engine)
# Keep existing PostgreSQL installations compatible with OAuth-only accounts.
# create_all() does not alter constraints on tables that already exist.
with engine.begin() as connection:
    connection.execute(text("ALTER TABLE users ALTER COLUMN password_hash DROP NOT NULL"))
    connection.execute(text("ALTER TABLE rooms ADD COLUMN IF NOT EXISTS theme_color VARCHAR(20)"))
    connection.execute(text("ALTER TABLE room_members ADD COLUMN IF NOT EXISTS nickname VARCHAR(100)"))
    connection.execute(text("ALTER TABLE room_members ALTER COLUMN nickname TYPE VARCHAR(100)"))
    connection.execute(text("ALTER TABLE call_participants ADD COLUMN IF NOT EXISTS connection_deadline TIMESTAMP"))
    connection.execute(text("ALTER TABLE call_participants ADD COLUMN IF NOT EXISTS session_id VARCHAR(100)"))
    connection.execute(text("ALTER TABLE calls ADD COLUMN IF NOT EXISTS media_cleanup_pending BOOLEAN NOT NULL DEFAULT FALSE"))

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

# 2. Xác thực tập trung
app.add_middleware(AuthenticationMiddleware)

# 3. CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)

# 3. Routers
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

    app.state.group_reconciler = None
    if settings.livekit_configured:
        from app.infra.media.reconciler import reconcile_groups
        app.state.group_reconciler = asyncio.create_task(reconcile_groups())
    logging.info("Team Chat API đã sẵn sàng, realtime đang bật (queue=%s)", settings.ENABLE_MESSAGE_QUEUE)
    logging.info("CORS origins cho phép: %s", settings.cors_origin_list)


@app.on_event("shutdown")
async def on_shutdown():
    """Đóng kết nối Redis và dừng các worker ngầm khi tắt app."""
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

@app.get("/health", tags=["Health"])
def health_check():
    return {
        "status": "ok",
        "service": "team-chat-api",
        "version": "2.0.0",
        "online_users": len(connection_manager.online_user_ids()),
        "cache": room_cache.stats() if room_cache else None,
    }
