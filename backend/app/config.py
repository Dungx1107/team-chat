import json
import logging
from typing import Literal
from pydantic import Field

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    PROJECT_NAME: str = "Team Chat API"
    # Supabase Storage Config
    DATABASE_URL: str = ""
    SUPABASE_URL: str = ""
    SUPABASE_SERVICE_ROLE_KEY: str = ""
    SUPABASE_STORAGE_BUCKET: str = "teamchat-files"
    # "supabase" khi chạy thật; "local" chỉ cho môi trường đo (docker-compose.bench.yml),
    # để tệp thử tải lên nằm trong volume thay vì đổ vào bucket thật
    STORAGE_BACKEND: str = "supabase"

    # Bể kết nối SQLAlchemy cho MỖI worker. Supabase gói miễn phí chỉ cho ~15 kết nối
    # qua session pooler, nên tổng (pool + overflow) x số worker phải nằm trong giới hạn đó.
    DB_POOL_SIZE: int = 20
    DB_MAX_OVERFLOW: int = 30
    # Giới hạn thời gian chờ DB để request không treo lâu khi DB có sự cố:
    #   POOL_TIMEOUT: chờ lấy kết nối từ pool (trước đây cố định 30 giây)
    #   CONNECT_TIMEOUT: chờ mở kết nối mới
    #   TCP_USER_TIMEOUT_MS: dữ liệu gửi đi không được xác nhận quá lâu thì coi như
    #   đường mạng tới DB đã đứt (0 = tắt)
    DB_POOL_TIMEOUT_SECONDS: int = 10
    DB_CONNECT_TIMEOUT_SECONDS: int = 5
    DB_TCP_USER_TIMEOUT_MS: int = 10000

    # Health Endpoint Monitoring: thử các thành phần phụ thuộc mỗi INTERVAL giây,
    # mỗi lần tối đa TIMEOUT giây; đổi trạng thái sau THRESHOLD lần liên tiếp.
    HEALTH_CHECK_INTERVAL_SECONDS: float = 5.0
    HEALTH_CHECK_TIMEOUT_SECONDS: float = 2.0
    HEALTH_FAILURE_THRESHOLD: int = 2
    # Bật fail-fast (DB hỏng thì trả 503 ngay) và graceful degradation (LiveKit/Storage
    # hỏng thì chỉ tắt chức năng liên quan). Tắt để đo so sánh trước/sau.
    HEALTH_GUARDS_ENABLED: bool = True

    # Cấu hình Redis cho Pub/Sub (WebSocket đa worker)
    REDIS_URL: str = "redis://localhost:6379/0"
    ENABLE_REDIS_PUBSUB: bool = True

    # Cấu hình Rate Limit (Chống spam)
    RATE_LIMIT_MSG_PER_MINUTE: int = 60  # Số tin nhắn tối đa / 1 phút
    RATE_LIMIT_UPLOAD_MB_PER_5M: float = 50.0  # Số MB tối đa upload / 5 phút

    # Upload và download attachment dùng chung slot, tính trên MỖI worker.
    # 8 là mức khởi đầu, cần đo mixed workload trước khi chọn ngưỡng triển khai.
    FILE_BULKHEAD_ENABLED: bool = True
    FILE_BULKHEAD_MAX_CONCURRENT: int = Field(default=8, ge=1)
    FILE_BULKHEAD_RETRY_AFTER_SECONDS: int = Field(default=1, ge=1)

    # Cấu hình Message Queue (Queue-Based Load Leveling cho gửi tin nhắn)
    ENABLE_MESSAGE_QUEUE: bool = False
    MESSAGE_QUEUE_NAME: str = "queue:messages"
    MESSAGE_PROCESSING_QUEUE_NAME: str = "queue:messages:processing"
    MAX_QUEUE_SIZE: int = 10000
    MESSAGE_CONSUMER_CONCURRENCY: int = 8
    MESSAGE_CONSUMER_BATCH_SIZE: int = Field(default=50, ge=1, le=500)

    # Cache-Aside cho đường đọc danh sách phòng (app/queries).
    # CACHE_BACKEND: "memory" (RAM của tiến trình, chỉ đúng khi chạy MỘT worker)
    #                hoặc "redis" (dùng chung REDIS_URL, đúng với nhiều worker).
    CACHE_ENABLED: bool = True
    CACHE_BACKEND: str = "memory"
    CACHE_TTL_SECONDS: int = 60
    JWT_SECRET_KEY: str = "super-secret-key-change-it-in-production-min-32-chars"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440
    GOOGLE_CLIENT_ID: str = (
        "869671892121-o2un8vci63vtdpio7rgv5spdv525vo1u.apps.googleusercontent.com"
    )

    # Nơi lưu tệp đính kèm và ảnh đại diện (gắn Docker volume)
    UPLOAD_DIR: str = "/app/uploads"
    MAX_UPLOAD_BYTES: int = 25 * 1024 * 1024

    # Danh sách origin được phép gọi API; "*" chỉ dùng khi phát triển
    CORS_ORIGINS: str = "*"

    # Quá bao lâu không nhận được gì từ một client thì coi như kết nối đã chết.
    # Client gửi ping mỗi 30 giây, nên 90 giây cho phép lỡ 3 nhịp mới cắt --
    # đủ rộng cho tab chạy nền bị trình duyệt làm chậm bộ đếm thời gian.
    WS_IDLE_TIMEOUT_SECONDS: int = 90

    # Máy chủ giúp hai trình duyệt tìm đường kết nối khi gọi.
    #
    #   STUN chỉ giúp mỗi bên biết địa chỉ công khai của mình để nối thẳng.
    #   Đủ dùng trong cùng mạng LAN và phần lớn mạng gia đình.
    #
    #   TURN là máy chủ trung gian chuyển tiếp âm thanh/hình ảnh, cần khi hai bên
    #   ở hai mạng khác nhau mà không nối thẳng được (4G, mạng công ty, trường học).
    #   TURN bắt buộc có tài khoản, nên khai báo theo một trong hai cách:
    #
    #     Cách ngắn (khuyên dùng trong .env), các mục cách nhau bằng dấu phẩy:
    #       ICE_SERVERS=stun:stun.l.google.com:19302,turn:vd.com:3478|user|pass
    #
    #     Cách JSON, khi cần nhiều url cho cùng một máy chủ:
    #       ICE_SERVERS=[{"urls":["turn:vd.com:3478","turn:vd.com:3478?transport=tcp"],
    #                     "username":"user","credential":"pass"}]
    ICE_SERVERS: str = "stun:stun.l.google.com:19302"

    # DIRECT giữ ICE_SERVERS; GROUP dùng cùng SDK với hai deployment LiveKit.
    LIVEKIT_DEPLOYMENT: Literal["self-hosted", "cloud"] = "self-hosted"
    LIVEKIT_URL: str = ""  # URL public cho browser, ws:// (local) hoặc wss://
    LIVEKIT_API_URL: str = ""  # URL backend truy cập được, có thể là http://livekit:7880
    LIVEKIT_API_KEY: str = ""
    LIVEKIT_API_SECRET: str = ""
    LIVEKIT_ROOM_PREFIX: str = "teamchat-call-"
    LIVEKIT_TOKEN_TTL_SECONDS: int = Field(default=120, ge=30, le=600)
    GROUP_CALL_MAX_PARTICIPANTS: int = Field(default=0, ge=0)  # 0: không đặt trần số người
    GROUP_CALL_ADMISSION_SECONDS: int = Field(default=60, ge=15, le=300)
    GROUP_CALL_RECONNECT_SECONDS: int = Field(default=30, ge=10, le=120)
    GROUP_CALL_SYNC_SECONDS: int = Field(default=10, ge=3, le=60)

    @property
    def livekit_configured(self) -> bool:
        return bool(self.LIVEKIT_URL and self.LIVEKIT_API_KEY and self.LIVEKIT_API_SECRET)

    @property
    def ice_server_list(self) -> list:
        raw = (self.ICE_SERVERS or "").strip()
        if not raw:
            return []

        if raw.startswith("["):
            return self._parse_ice_json(raw)
        return self._parse_ice_shorthand(raw)

    @staticmethod
    def _parse_ice_json(raw: str) -> list:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            logging.warning("ICE_SERVERS không phải JSON hợp lệ, bỏ qua: %s", exc)
            return []
        if not isinstance(data, list):
            logging.warning("ICE_SERVERS dạng JSON phải là một danh sách, bỏ qua")
            return []

        servers = []
        for item in data:
            if isinstance(item, dict) and item.get("urls"):
                servers.append(item)
            else:
                logging.warning("Bỏ qua mục ICE thiếu trường urls: %r", item)
        return servers

    @staticmethod
    def _parse_ice_shorthand(raw: str) -> list:
        """Mỗi mục là 'url' hoặc 'url|username|credential'."""
        servers = []
        for entry in raw.split(","):
            entry = entry.strip()
            if not entry:
                continue
            parts = [p.strip() for p in entry.split("|")]
            server = {"urls": parts[0]}
            if len(parts) >= 3:
                server["username"] = parts[1]
                server["credential"] = parts[2]
            elif len(parts) == 2:
                logging.warning(
                    "Mục ICE %r thiếu mật khẩu, TURN cần đủ 'url|username|credential'",
                    entry,
                )
            servers.append(server)
        return servers

    class Config:
        env_file = ".env"
        extra = "ignore"

    @property
    def cors_origin_list(self) -> list:
        if self.CORS_ORIGINS.strip() == "*":
            return ["*"]
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


settings = Settings()
