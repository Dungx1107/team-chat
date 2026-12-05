from fastapi import Depends, Request, HTTPException, status
from sqlalchemy.orm import Session
from app.config import settings
from app.infra.db.session import get_db, engine, db_connect_args
from app.infra.db.unit_of_work import SqlAlchemyUnitOfWork

# Repositories
from app.repositories.user_repo import UserRepository
from app.repositories.refresh_token_repo import RefreshTokenRepository
from app.repositories.room_repo import RoomRepository
from app.repositories.message_repo import (
    MessageRepository,
    AttachmentRepository,
    ReactionRepository,
)

# Infrastructure adapters
from app.infra.storage.supabase_storage import SupabaseFileStorage
from app.infra.storage.local_storage import LocalFileStorage
from app.infra.realtime.connection_manager import connection_manager
from app.infra.cache.memory_cache import InMemoryCache
from app.infra.cache.redis_cache import RedisCache

# Đường đọc (CQRS mức nhẹ) và Cache-Aside
from app.queries.room_queries import IRoomQueries, RoomQueries, CachedRoomQueries
from app.queries.cache_invalidation import RoomCacheInvalidator

# Services
from app.services.auth_service import AuthService
from app.services.room_service import RoomService
from app.services.message_service import MessageService
from app.services.user_service import UserService
from app.services.call_service import CallService
from app.repositories.call_repo import CallRepository
from app.infra.media.livekit_gateway import LiveKitGateway
from app.services.group_media_service import GroupMediaService

# Health Endpoint Monitoring
from app.services.health_monitor import HealthMonitor
from app.infra.db.health import DatabaseHealthCheck
from app.infra.cache.health import RedisHealthCheck
from app.infra.storage.health import LocalStorageHealthCheck, SupabaseStorageHealthCheck
from app.infra.media.health import LiveKitHealthCheck

livekit_gateway = LiveKitGateway(settings)


# Bộ nhớ lưu trữ dùng chung, khởi tạo một lần
if settings.STORAGE_BACKEND == "local":
    file_storage = LocalFileStorage(settings.UPLOAD_DIR)
else:
    file_storage = SupabaseFileStorage(
        supabase_url=settings.SUPABASE_URL,
        supabase_key=settings.SUPABASE_SERVICE_ROLE_KEY,
        bucket_name=settings.SUPABASE_STORAGE_BUCKET,
    )

# Cache dùng chung cho cả tiến trình. Bật cache thì mọi Service phát sự kiện qua
# RoomCacheInvalidator: nó xóa key liên quan rồi chuyển tiếp cho WebSocket.
# Nhiều worker thì bắt buộc CACHE_BACKEND=redis: bản trong RAM mỗi worker một bản,
# worker này xóa cache thì worker kia vẫn trả dữ liệu cũ.
if not settings.CACHE_ENABLED:
    room_cache = None
elif settings.CACHE_BACKEND == "redis":
    room_cache = RedisCache(settings.REDIS_URL)
else:
    room_cache = InMemoryCache()
event_publisher = (
    RoomCacheInvalidator(connection_manager, room_cache) if room_cache else connection_manager
)

# Health Endpoint Monitoring: mỗi adapter hạ tầng có một phép thử nằm cạnh nó.
# Monitor chỉ biết IHealthCheck; đổi Storage hay thêm thành phần chỉ sửa ở đây.
health_checks = [
    DatabaseHealthCheck(
        settings.DATABASE_URL,
        app_engine=engine,
        pool_capacity=settings.DB_POOL_SIZE + settings.DB_MAX_OVERFLOW,
        connect_args=db_connect_args(),
    ),
    RedisHealthCheck(settings.REDIS_URL),
    LocalStorageHealthCheck(settings.UPLOAD_DIR)
    if isinstance(file_storage, LocalFileStorage)
    else SupabaseStorageHealthCheck(file_storage),
]
if settings.livekit_configured:
    health_checks.append(LiveKitHealthCheck(settings.LIVEKIT_API_URL or settings.LIVEKIT_URL))

health_monitor = HealthMonitor(
    health_checks,
    interval_seconds=settings.HEALTH_CHECK_INTERVAL_SECONDS,
    timeout_seconds=settings.HEALTH_CHECK_TIMEOUT_SECONDS,
    failure_threshold=settings.HEALTH_FAILURE_THRESHOLD,
)


def require_available(component: str, message: str):
    """Graceful degradation: chặn ngay chức năng phụ thuộc thành phần đang hỏng.

    Dùng trong `dependencies=[...]` của route. Không có guard này, request phải chờ
    thành phần hỏng tới hết thời gian chờ (LiveKit 8 giây) rồi mới báo lỗi.
    """
    def guard():
        if settings.HEALTH_GUARDS_ENABLED and not health_monitor.is_available(component):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=message,
                headers={"Retry-After": str(int(settings.HEALTH_CHECK_INTERVAL_SECONDS))},
            )
    return Depends(guard)

# Lấy User ID đã được Auth Middleware xác thực sẵn
def get_current_user_id(request: Request) -> int:
    user_id = getattr(request.state, "user_id", None)
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Người dùng chưa được xác thực"
        )
    return user_id


# --- Dependency Injection cho Tầng Service ---
# Service chỉ nhận các interface, không biết gì về SQLAlchemy hay WebSocket.

def get_auth_service(db: Session = Depends(get_db)) -> AuthService:
    return AuthService(
        UserRepository(db), RefreshTokenRepository(db),
        unit_of_work_factory=SqlAlchemyUnitOfWork,
    )


def get_room_service(db: Session = Depends(get_db)) -> RoomService:
    return RoomService(
        room_repo=RoomRepository(db),
        user_repo=UserRepository(db),
        event_publisher=event_publisher,
        file_storage=file_storage,
        unit_of_work_factory=SqlAlchemyUnitOfWork,
    )


def get_message_service(db: Session = Depends(get_db)) -> MessageService:
    return MessageService(
        message_repo=MessageRepository(db),
        room_repo=RoomRepository(db),
        attachment_repo=AttachmentRepository(db),
        reaction_repo=ReactionRepository(db),
        file_storage=file_storage,
        event_publisher=event_publisher,
        unit_of_work_factory=SqlAlchemyUnitOfWork,
    )


def get_user_service(db: Session = Depends(get_db)) -> UserService:
    return UserService(UserRepository(db), file_storage=file_storage, event_publisher=event_publisher)


def get_call_service(db: Session = Depends(get_db)) -> CallService:
    return CallService(
        call_repo=CallRepository(db),
        room_repo=RoomRepository(db),
        user_repo=UserRepository(db),
        event_publisher=event_publisher,
        max_group_participants=settings.GROUP_CALL_MAX_PARTICIPANTS,
        admission_seconds=settings.GROUP_CALL_ADMISSION_SECONDS,
        reconnect_seconds=settings.GROUP_CALL_RECONNECT_SECONDS,
    )


def get_group_media_service(calls: CallService = Depends(get_call_service)) -> GroupMediaService:
    return GroupMediaService(calls, livekit_gateway)


# --- Đường đọc ---

def get_room_queries(db: Session = Depends(get_db)) -> IRoomQueries:
    queries = RoomQueries(RoomRepository(db))
    if room_cache:
        return CachedRoomQueries(queries, room_cache, settings.CACHE_TTL_SECONDS)
    return queries
