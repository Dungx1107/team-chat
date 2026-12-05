"""Chạy các lệnh sửa cấu trúc bảng lúc khởi động, an toàn khi nhiều worker và khi đang có tải.

Trước đây mỗi worker chạy lại toàn bộ ALTER TABLE trong MỘT giao dịch mỗi lần khởi động.
ALTER TABLE (kể cả ADD COLUMN IF NOT EXISTS) luôn xin khóa độc quyền bảng, nên khi backend
khởi động lại lúc đang có người dùng (deploy, autoheal), worker lên sau giữ khóa bảng này
trong khi chờ bảng khác mà request của worker lên trước đang đọc -> DeadlockDetected.

Ở đây:
- Chỉ một worker chạy tại một thời điểm (pg_advisory_lock), các worker khác chờ.
- Lệnh đã chạy thành công được ghi lại theo mã băm nội dung; lần khởi động sau bỏ qua,
  nên khởi động bình thường không khóa bảng nào. Thêm lệnh mới vào danh sách là đủ,
  không cần khai báo gì thêm.
- Mỗi lệnh một giao dịch riêng, có lock_timeout: không giữ khóa nhiều bảng cùng lúc.
"""
import hashlib
import logging
import time
from typing import Iterable

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError

logger = logging.getLogger("app.db.migrations")

_ADVISORY_LOCK_ID = 7_362_211_001  # số cố định bất kỳ, chỉ dùng cho việc này
_LOCK_TIMEOUT = "5s"
_ATTEMPTS = 5


def apply_startup_migrations(engine: Engine, statements: Iterable[str]) -> None:
    statements = list(statements)
    if engine.dialect.name != "postgresql":
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(text(statement))
        return

    with engine.connect() as connection:
        connection.execute(text("SELECT pg_advisory_lock(:id)"), {"id": _ADVISORY_LOCK_ID})
        connection.commit()
        try:
            connection.execute(text(
                "CREATE TABLE IF NOT EXISTS startup_migrations ("
                " id VARCHAR(64) PRIMARY KEY,"
                " statement TEXT NOT NULL,"
                " applied_at TIMESTAMP NOT NULL DEFAULT now())"
            ))
            done = {row[0] for row in connection.execute(text("SELECT id FROM startup_migrations"))}
            connection.commit()
            for statement in statements:
                key = hashlib.sha256(statement.encode("utf-8")).hexdigest()
                if key not in done:
                    _apply(connection, key, statement)
        finally:
            connection.rollback()
            connection.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": _ADVISORY_LOCK_ID})
            connection.commit()


def _apply(connection, key: str, statement: str) -> None:
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            connection.execute(text(f"SET LOCAL lock_timeout = '{_LOCK_TIMEOUT}'"))
            connection.execute(text(statement))
            connection.execute(
                text("INSERT INTO startup_migrations (id, statement) VALUES (:id, :statement)"),
                {"id": key, "statement": statement},
            )
            connection.commit()
            return
        except OperationalError:
            # Hết lock_timeout hoặc bị chọn làm nạn nhân deadlock: thử lại sau một lúc
            connection.rollback()
            if attempt == _ATTEMPTS:
                raise
            logger.warning("migration chờ khóa quá lâu, thử lại (%d/%d): %s", attempt, _ATTEMPTS, statement)
            time.sleep(attempt)
