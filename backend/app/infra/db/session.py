from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from app.config import settings


def db_connect_args() -> dict:
    """Thời hạn ở tầng kết nối/mạng, dùng chung cho pool chính và phép thử sức khỏe.

    Không có các giới hạn này thì khi đường mạng tới DB đứt (gói tin đi mà không có
    phản hồi), một truy vấn có thể treo rất lâu và giữ luôn luồng xử lý request.
    """
    if not settings.DATABASE_URL.startswith("postgres"):
        return {}
    args = {"connect_timeout": settings.DB_CONNECT_TIMEOUT_SECONDS}
    if settings.DB_TCP_USER_TIMEOUT_MS > 0:
        args["tcp_user_timeout"] = settings.DB_TCP_USER_TIMEOUT_MS
    return args


engine = create_engine(
    settings.DATABASE_URL,
    echo=False,
    pool_size=settings.DB_POOL_SIZE,        # mặc định 20/worker (4 workers = 80)
    max_overflow=settings.DB_MAX_OVERFLOW,  # mặc định thêm 30/worker khi cao điểm (4 workers = 120)
    pool_timeout=settings.DB_POOL_TIMEOUT_SECONDS,  # Thời gian tối đa chờ lấy kết nối từ pool
    pool_pre_ping=True,    # Kiểm tra kết nối còn sống trước khi dùng
    pool_recycle=3600,     # Tái tạo kết nối sau 1 giờ
    connect_args=db_connect_args(),
)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)

Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
