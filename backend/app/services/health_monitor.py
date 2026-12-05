"""Health Endpoint Monitoring: thử định kỳ các thành phần phụ thuộc ở nền.

- Mọi phép thử chạy song song, mỗi phép có giới hạn thời gian, nên một thành phần
  treo không làm chậm việc kiểm tra các thành phần khác.
- Kết quả được lưu lại; endpoint /health/ready, middleware fail-fast và các guard chỉ
  ĐỌC trạng thái này (không tốn I/O), nên dù bị gọi nhiều cũng không tạo tải lên DB.
- Trạng thái chỉ đổi khi thấy cùng một kết quả mới `failure_threshold` lần liên tiếp
  (hysteresis), tránh bật/tắt liên tục khi thành phần chập chờn.
"""
import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional

from app.domain.interfaces.health import CheckResult, HealthStatus, IHealthCheck

logger = logging.getLogger("app.health")


@dataclass
class ComponentState:
    critical: bool
    status: HealthStatus = HealthStatus.UNKNOWN      # trạng thái đã xác nhận
    last_result: HealthStatus = HealthStatus.UNKNOWN  # kết quả lần thử gần nhất
    latency_ms: Optional[float] = None
    detail: Optional[str] = None
    since: Optional[datetime] = None
    checked_at: Optional[datetime] = None
    pending: Optional[HealthStatus] = None
    streak: int = 0


class HealthMonitor:
    def __init__(self, checks: List[IHealthCheck], interval_seconds: float = 5.0,
                 timeout_seconds: float = 2.0, failure_threshold: int = 2):
        self.interval = interval_seconds
        self.timeout = timeout_seconds
        self.threshold = max(1, failure_threshold)
        self._checks: List[IHealthCheck] = []
        self._states: Dict[str, ComponentState] = {}
        self._task: Optional[asyncio.Task] = None
        self._last_cycle: Optional[float] = None
        for check in checks:
            self.register(check)

    def register(self, check: IHealthCheck) -> None:
        self._checks.append(check)
        self._states[check.name] = ComponentState(critical=check.critical)

    # ---------- Vòng chạy nền ----------

    async def start(self) -> None:
        await self.run_once()  # có trạng thái ngay khi nhận request đầu tiên
        self._task = asyncio.create_task(self._loop(), name="health-monitor")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            try:
                await self.run_once()
            except Exception:  # monitor không được chết vì một lỗi lạ
                logger.exception("Health monitor gặp lỗi")

    async def run_once(self) -> None:
        results = await asyncio.gather(*(self._probe(c) for c in self._checks))
        now = datetime.now(timezone.utc)
        for check, (result, latency) in zip(self._checks, results):
            self._apply(check.name, self._states[check.name], result, latency, now)
        self._last_cycle = time.monotonic()

    async def _probe(self, check: IHealthCheck):
        started = time.perf_counter()
        try:
            result = await asyncio.wait_for(check.check(), timeout=self.timeout)
        except asyncio.TimeoutError:
            result = CheckResult(HealthStatus.DOWN, f"quá {self.timeout:g}s không phản hồi")
        except Exception as exc:
            # Chỉ ghi tên lỗi: endpoint health công khai, không để lộ địa chỉ hay thông tin kết nối
            result = CheckResult(HealthStatus.DOWN, type(exc).__name__)
        latency = (time.perf_counter() - started) * 1000
        if result.status == HealthStatus.UP and latency > check.slow_ms:
            result = CheckResult(HealthStatus.DEGRADED, f"chậm ({latency:.0f} ms)")
        return result, latency

    def _apply(self, name: str, state: ComponentState, result: CheckResult,
               latency: float, now: datetime) -> None:
        state.last_result = result.status
        state.latency_ms = round(latency, 1)
        state.detail = result.detail
        state.checked_at = now

        if state.status == HealthStatus.UNKNOWN and result.status == HealthStatus.UP:
            self._confirm(name, state, result.status, now)
        elif result.status == state.status:
            state.pending, state.streak = None, 0
        else:
            if result.status == state.pending:
                state.streak += 1
            else:
                state.pending, state.streak = result.status, 1
            if state.streak >= self.threshold:
                self._confirm(name, state, result.status, now)

    def _confirm(self, name: str, state: ComponentState, status: HealthStatus, now: datetime) -> None:
        old = state.status
        state.status, state.since = status, now
        state.pending, state.streak = None, 0
        if old == HealthStatus.UNKNOWN and status == HealthStatus.UP:
            return
        log = logger.warning if status != HealthStatus.UP else logger.info
        # Dòng log này cũng là mốc thời gian để đo MTTD/MTTR
        log("health: %s %s -> %s (%s)", name, old.value, status.value, state.detail or "")

    # ---------- Đọc trạng thái (không I/O) ----------

    def is_available(self, name: str) -> bool:
        state = self._states.get(name)
        return state is None or state.status != HealthStatus.DOWN

    def critical_down(self) -> List[str]:
        return [n for n, s in self._states.items() if s.critical and s.status == HealthStatus.DOWN]

    def is_alive(self) -> bool:
        """Vòng monitor còn chạy đều: dùng cho liveness của chính tiến trình."""
        if self._task is None or self._task.done() or self._last_cycle is None:
            return False
        return time.monotonic() - self._last_cycle < self.interval * 3 + self.timeout

    def overall(self) -> str:
        if self.critical_down():
            return "down"
        if any(s.status in (HealthStatus.DOWN, HealthStatus.DEGRADED) for s in self._states.values()):
            return "degraded"
        return "ok"

    def snapshot(self) -> dict:
        def iso(dt):
            return dt.isoformat() if dt else None

        return {
            "status": self.overall(),
            "components": {
                name: {
                    "status": s.status.value,
                    "critical": s.critical,
                    "last_result": s.last_result.value,
                    "latency_ms": s.latency_ms,
                    "detail": s.detail,
                    "since": iso(s.since),
                    "checked_at": iso(s.checked_at),
                }
                for name, s in self._states.items()
            },
        }


class BackgroundTaskHealthCheck(IHealthCheck):
    """Phát hiện tác vụ nền đã chết âm thầm (ví dụ vòng đối soát cuộc gọi nhóm).

    Chỉ đọc trạng thái task, không can thiệp vào logic của tác vụ.
    """

    critical = False
    slow_ms = 1000.0

    def __init__(self, name: str, get_task: Callable[[], Optional[asyncio.Task]]):
        self.name = name
        self._get_task = get_task

    async def check(self) -> CheckResult:
        task = self._get_task()
        if task is None:
            return CheckResult(HealthStatus.UP, "không bật")
        if task.done():
            exc = None if task.cancelled() else task.exception()
            return CheckResult(HealthStatus.DOWN, f"đã dừng ({type(exc).__name__ if exc else 'cancelled'})")
        return CheckResult(HealthStatus.UP)
