"""Cổng kiểm tra sức khỏe (Health Endpoint Monitoring).

Mỗi thành phần hạ tầng (DB, LiveKit, Storage, Redis...) có một lớp cài đặt riêng
nằm cạnh adapter của nó trong app/infra. Tầng điều phối (HealthMonitor) chỉ biết
interface này, nên thêm thành phần mới không phải sửa monitor (Open/Closed).
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Optional


class HealthStatus(str, Enum):
    UNKNOWN = "unknown"    # chưa kiểm tra lần nào
    UP = "up"              # hoạt động bình thường
    DEGRADED = "degraded"  # vẫn chạy nhưng chậm hoặc sắp cạn tài nguyên
    DOWN = "down"          # không dùng được


@dataclass(frozen=True)
class CheckResult:
    status: HealthStatus = HealthStatus.UP
    detail: Optional[str] = None


class IHealthCheck(ABC):
    """Một phép thử nhẹ cho một thành phần.

    critical=True: thành phần hỏng thì gần như mọi API đều hỏng theo (ví dụ DB),
    hệ thống trả 503 ngay thay vì để request chờ. critical=False: chỉ tắt các chức
    năng phụ thuộc nó (gọi nhóm, gửi tệp), phần còn lại vẫn chạy.
    """

    name: str
    critical: bool = False
    # Thành công nhưng chậm hơn ngưỡng này thì coi là DEGRADED
    slow_ms: float = 1000.0

    @abstractmethod
    async def check(self) -> CheckResult:
        """Ném exception hoặc trả DOWN khi hỏng. Monitor tự giới hạn thời gian."""
