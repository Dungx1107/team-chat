"""Kiểm tra sức khỏe PostgreSQL (Supabase hoặc DB local của môi trường đo)."""
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.domain.interfaces.health import CheckResult, HealthStatus, IHealthCheck
from app.infra.blocking_probe import BlockingProbe


class DatabaseHealthCheck(IHealthCheck):
    """SELECT 1 qua một kết nối riêng, không lấy từ pool của request.

    Dùng chung pool thì khi pool cạn (do tải cao) phép thử cũng thất bại, monitor sẽ
    kết luận nhầm là DB chết và chặn toàn bộ API. Tách ra thì phép thử chỉ trả lời
    câu hỏi "DB có phản hồi không"; còn mức dùng pool được báo kèm để quan sát.
    """

    name = "database"
    critical = True
    slow_ms = 1000.0

    def __init__(self, database_url: str, app_engine: Engine, pool_capacity: int, connect_args: dict):
        self._engine = create_engine(
            database_url,
            pool_size=1,
            max_overflow=0,
            pool_timeout=1,
            pool_pre_ping=False,   # bản thân SELECT 1 đã là phép thử
            pool_recycle=300,
            connect_args=connect_args,
        )
        self._app_engine = app_engine
        self._pool_capacity = pool_capacity
        self._probe = BlockingProbe(self.name)

    def _ping(self) -> None:
        with self._engine.connect() as conn:
            conn.execute(text("SELECT 1"))

    async def check(self) -> CheckResult:
        await self._probe.run(self._ping)
        in_use = self._app_engine.pool.checkedout()
        detail = f"pool {in_use}/{self._pool_capacity}"
        if in_use >= self._pool_capacity:
            # DB vẫn trả lời nhưng request mới sẽ phải xếp hàng chờ kết nối
            return CheckResult(HealthStatus.DEGRADED, detail + " (đã dùng hết)")
        return CheckResult(HealthStatus.UP, detail)
