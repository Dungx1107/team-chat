"""Kiểm tra sức khỏe nơi lưu tệp, mỗi adapter Storage có một phép thử tương ứng."""
import os
import shutil
from pathlib import Path

from app.domain.interfaces.health import CheckResult, HealthStatus, IHealthCheck
from app.infra.blocking_probe import BlockingProbe
from app.infra.storage.supabase_storage import SupabaseFileStorage


class SupabaseStorageHealthCheck(IHealthCheck):
    name = "storage"
    critical = False  # Storage hỏng chỉ mất gửi/tải tệp; tin nhắn chữ vẫn gửi được
    slow_ms = 2000.0

    def __init__(self, storage: SupabaseFileStorage):
        self._storage = storage
        self._probe = BlockingProbe(self.name)

    def _ping(self) -> None:
        # Đọc thông tin bucket: nhẹ, không tạo hay xóa tệp nào
        self._storage.client.storage.get_bucket(self._storage.bucket_name)

    async def check(self) -> CheckResult:
        await self._probe.run(self._ping)
        return CheckResult(HealthStatus.UP)


class LocalStorageHealthCheck(IHealthCheck):
    name = "storage"
    critical = False
    slow_ms = 500.0

    def __init__(self, base_dir: str, min_free_mb: int = 100):
        self._dir = Path(base_dir)
        self._min_free = min_free_mb * 1024 * 1024

    async def check(self) -> CheckResult:
        if not self._dir.is_dir() or not os.access(self._dir, os.W_OK):
            return CheckResult(HealthStatus.DOWN, "thư mục lưu tệp không ghi được")
        free = shutil.disk_usage(self._dir).free
        detail = f"còn trống {free // (1024 * 1024)} MB"
        if free < self._min_free:
            return CheckResult(HealthStatus.DEGRADED, detail)
        return CheckResult(HealthStatus.UP, detail)
