"""Chạy phép thử dùng thư viện đồng bộ (SQLAlchemy, Supabase client) mà không bị kẹt.

asyncio.wait_for hủy được phần chờ nhưng không dừng được luồng đang treo trong I/O.
Vì vậy mỗi phép thử có một luồng riêng, không chiếm threadpool phục vụ request, và
không xếp thêm lượt mới khi lượt trước vẫn đang treo (tránh dồn luồng khi DB treo).
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional, TypeVar

T = TypeVar("T")


class BlockingProbe:
    def __init__(self, name: str):
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"health-{name}")
        self._pending: Optional[asyncio.Future] = None

    async def run(self, fn: Callable[[], T]) -> T:
        if self._pending is not None and not self._pending.done():
            raise TimeoutError("lần kiểm tra trước vẫn đang treo")
        future = asyncio.get_running_loop().run_in_executor(self._executor, fn)
        # Lấy exception ra để không có cảnh báo "never retrieved" khi monitor đã thôi chờ
        future.add_done_callback(lambda f: f.cancelled() or f.exception())
        self._pending = future
        # shield: hết thời gian thì monitor thôi chờ nhưng vẫn theo dõi được lượt đang treo
        return await asyncio.shield(future)
