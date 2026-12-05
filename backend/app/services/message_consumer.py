"""Consumer rút job theo lô từ Redis Queue và ghi tin nhắn vào DB. Bản tự hồi phục.

So với bản cũ:
  * Rút và xử lý theo lô (batch) thay vì từng tin lẻ: 1 transaction DB + 1 round-trip Redis cho cả lô.
  * Vòng lặp KHÔNG chết khi Redis lỗi: bắt lỗi, chờ backoff (0,5 -> 5 s) rồi thử lại.
  * Lấy semaphore TRƯỚC khi rút lô: không rút thêm job mà mình chưa có chỗ chạy.
  * Ghi DB xong thì KHÔNG bao giờ requeue nữa. Lỗi ở complete_batch chỉ ghi log; job còn trong
    danh sách xử lý sẽ được thu hồi và bị bỏ qua nhờ dấu "done" hoặc UNIQUE(client_job_id) trong DB.
  * Lỗi hạ tầng: cô lập từng job để cứu các tin hợp lệ; tin lỗi thử lại có backoff, quá số lần vào DLQ.
  * Lỗi nghiệp vụ (bị kick khỏi phòng...): bỏ job và BÁO cho người gửi qua WebSocket (event "message.failed").
  * Nhịp tim + bảo trì: gửi heartbeat, thu hồi job của consumer đã chết, đưa job hẹn giờ về hàng chính.
  * Tắt êm: chờ lô đang chạy (tối đa 20 s) rồi trả phần còn lại về hàng chính.
"""
import asyncio
import json
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from app.config import settings
from app.infra.db.session import SessionLocal
from app.infra.db.unit_of_work import SqlAlchemyUnitOfWork
from app.infra.queue.message_queue import message_queue
from app.repositories.message_repo import MessageRepository
from app.repositories.room_repo import RoomRepository
from app.services.message_service import MessageService
from app.api.dependencies import event_publisher

logger = logging.getLogger(__name__)


def _persist_and_publish_batch_sync(
    items: List[Dict[str, Any]],
) -> Tuple[int, List[Tuple[Dict[str, Any], Exception]]]:
    """Chạy trên threadpool: ghi cả lô vào PostgreSQL và phát sự kiện realtime."""
    db = SessionLocal()
    try:
        service = MessageService(
            message_repo=MessageRepository(db),
            room_repo=RoomRepository(db),
            event_publisher=event_publisher,
            unit_of_work_factory=SqlAlchemyUnitOfWork,
        )
        created, rejected = service.send_messages_batch(items)
        return len(created), rejected
    finally:
        db.close()


async def _best_effort(coro, what: str) -> None:
    try:
        await coro
    except Exception as exc:
        logger.warning("Bỏ qua lỗi Redis khi %s: %s", what, exc)


async def _complete_batch_with_retry(
    raw_payloads: List[str],
    job_ids: List[Optional[str]],
    latencies_ms: List[float],
) -> None:
    for attempt in range(3):
        try:
            await message_queue.complete_batch(raw_payloads, job_ids, latencies_ms)
            return
        except Exception as exc:
            if attempt == 2:
                logger.warning(
                    "Không hoàn tất lô trên Redis sau 3 lần (%d job), reaper sẽ thu hồi và bỏ qua nhờ dấu done/DB: %s",
                    len(raw_payloads),
                    exc,
                )
                return
            await asyncio.sleep(0.1)


def _notify_failed(job: Any, reason: str) -> None:
    if not isinstance(job, dict):
        return
    user_id = job.get("user_id")
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        return
    try:
        event_publisher.publish_to_user(user_id, "message.failed", {
            "room_id": job.get("room_id"),
            "content": job.get("content"),
            "reply_to_id": job.get("reply_to_id"),
            "reason": reason,
            "job_id": job.get("job_id"),
        })
    except Exception as exc:
        logger.debug("Không báo được lỗi cho người gửi: %s", exc)


def _is_valid_job_schema(job: Any) -> bool:
    if not isinstance(job, dict):
        return False
    room_id = job.get("room_id")
    user_id = job.get("user_id")
    content = job.get("content", "")
    if not isinstance(room_id, int) or isinstance(room_id, bool):
        return False
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        return False
    if not isinstance(content, str):
        return False
    return True


async def _process_batch(raw_payloads: List[str]) -> None:
    q = message_queue
    parsed_entries: List[Dict[str, Any]] = []
    seen_in_batch: set = set()

    # 1. Giải mã JSON & lọc payload sai schema (poison pill) ngay từ đầu
    for raw in raw_payloads:
        try:
            job = json.loads(raw)
        except json.JSONDecodeError:
            logger.error("Payload không phải JSON hợp lệ, chuyển vào danh sách chết: %r", raw[:200])
            await q.dead_letter(raw)
            continue

        if not _is_valid_job_schema(job):
            logger.error("Payload sai schema trong queue, chuyển vào danh sách chết: %r", raw[:200])
            await q.dead_letter(raw)
            continue

        raw_jid = job.get("job_id")
        job_id = raw_jid if isinstance(raw_jid, str) and raw_jid else None
        if job_id:
            if job_id in seen_in_batch:
                await q.ack(raw)
                await _best_effort(q.incr_stat("duplicates_skipped"), "đếm trùng")
                continue
            seen_in_batch.add(job_id)

        parsed_entries.append({"raw": raw, "job": job, "job_id": job_id})

    if not parsed_entries:
        return

    # 2. Kiểm tra trùng & xin lease cho cả lô trong 1 vòng gọi Redis
    with_id = [e for e in parsed_entries if e["job_id"]]
    states = await q.begin_batch([e["job_id"] for e in with_id]) if with_id else []
    state_by_id = {e["job_id"]: st for e, st in zip(with_id, states)}

    ready_entries: List[Dict[str, Any]] = []
    for entry in parsed_entries:
        jid = entry["job_id"]
        if jid:
            state = state_by_id.get(jid)
            if state == "done":
                await q.ack(entry["raw"])
                await _best_effort(q.incr_stat("duplicates_skipped"), "đếm trùng")
                continue
            if state == "busy":
                await q.defer(entry["raw"], max(1.0, q.lease_seconds / 2))
                continue
        ready_entries.append(entry)

    if not ready_entries:
        return

    # 3. Ghi cả lô vào DB; nếu cả lô lỗi hạ tầng/constraint thì cô lập từng job
    batch_items = [{**e["job"], "client_job_id": e["job_id"]} for e in ready_entries]
    try:
        _, rejected = await asyncio.to_thread(_persist_and_publish_batch_sync, batch_items)
    except Exception as exc:
        logger.warning(
            "Lô %d tin gặp lỗi DB (%s), chuyển sang cô lập từng job để cứu các tin hợp lệ",
            len(ready_entries),
            exc,
        )
        for entry in ready_entries:
            single_item = {**entry["job"], "client_job_id": entry["job_id"]}
            try:
                _, single_rejected = await asyncio.to_thread(
                    _persist_and_publish_batch_sync, [single_item]
                )
            except (ValueError, PermissionError) as biz_exc:
                await q.ack(entry["raw"])
                await _best_effort(q.incr_stat("dropped_business"), "đếm tin bị bỏ")
                _notify_failed(entry["job"], str(biz_exc))
                continue
            except Exception as single_exc:
                outcome = await q.fail(entry["raw"], entry["job"], single_exc)
                log = logger.error if outcome == "dead" else logger.warning
                log("Lỗi ghi DB khi cô lập job từ queue (%s): %s", outcome, single_exc)
                continue

            if single_rejected:
                _, biz_exc = single_rejected[0]
                await q.ack(entry["raw"])
                await _best_effort(q.incr_stat("dropped_business"), "đếm tin bị bỏ")
                _notify_failed(entry["job"], str(biz_exc))
            else:
                enqueued_at = entry["job"].get("enqueued_at")
                lat = (time.time() - float(enqueued_at)) * 1000 if enqueued_at else 0.0
                await _complete_batch_with_retry([entry["raw"]], [entry["job_id"]], [lat])
        return

    # 4. Xử lý các tin bị loại do lỗi nghiệp vụ (mất quyền, phòng không tồn tại...)
    rejected_by_id: Dict[str, Exception] = {}
    rejected_no_id: List[Tuple[Dict[str, Any], Exception]] = []
    for item, biz_exc in rejected:
        cid = item.get("client_job_id")
        if cid:
            rejected_by_id[cid] = biz_exc
        else:
            rejected_no_id.append((item, biz_exc))

    succeeded_entries: List[Dict[str, Any]] = []
    for entry in ready_entries:
        jid = entry["job_id"]
        biz_exc = rejected_by_id.get(jid) if jid else None
        if biz_exc is None and not jid and rejected_no_id:
            for idx, (r_item, r_exc) in enumerate(rejected_no_id):
                if r_item.get("room_id") == entry["job"].get("room_id") and r_item.get("user_id") == entry["job"].get("user_id"):
                    biz_exc = r_exc
                    rejected_no_id.pop(idx)
                    break
        if biz_exc is not None:
            logger.warning("Bỏ qua tin nhắn trong queue do vi phạm điều kiện: %s", biz_exc)
            await q.ack(entry["raw"])
            await _best_effort(q.incr_stat("dropped_business"), "đếm tin bị bỏ")
            _notify_failed(entry["job"], str(biz_exc))
        else:
            succeeded_entries.append(entry)

    # 5. Đánh dấu done + ack + ghi thống kê cho toàn bộ tin đã lưu thành công
    if succeeded_entries:
        now = time.time()
        raws = [e["raw"] for e in succeeded_entries]
        jids = [e["job_id"] for e in succeeded_entries]
        latencies = [
            (now - float(e["job"]["enqueued_at"])) * 1000
            if e["job"].get("enqueued_at")
            else 0.0
            for e in succeeded_entries
        ]
        await _complete_batch_with_retry(raws, jids, latencies)


async def _handle_batch(raw_payloads: List[str], semaphore: asyncio.Semaphore) -> None:
    try:
        await _process_batch(raw_payloads)
    except asyncio.CancelledError:
        raise
    except Exception:
        # Redis lỗi giữa chừng: job còn trong danh sách xử lý, sẽ được thu hồi sau lease
        logger.exception("Lỗi khi xử lý lô job, để cơ chế thu hồi xử lý lại")
    finally:
        semaphore.release()


async def _heartbeat_loop() -> None:
    interval = max(0.2, message_queue.lease_seconds / 3)
    while True:
        try:
            await message_queue.heartbeat()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Heartbeat queue lỗi: %s", exc)
        await asyncio.sleep(interval)


async def _maintenance_loop() -> None:
    interval = min(1.0, max(0.1, message_queue.lease_seconds / 3))
    while True:
        try:
            await message_queue.promote_delayed()
            recovered = await message_queue.reap_expired()
            if recovered:
                logger.warning("Đã thu hồi %d job của consumer đã chết về hàng đợi", recovered)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Bảo trì queue lỗi: %s", exc)
        await asyncio.sleep(interval)


async def run_message_consumer_worker() -> None:
    concurrency = max(1, int(settings.MESSAGE_CONSUMER_CONCURRENCY))
    batch_size = max(1, int(getattr(settings, "MESSAGE_CONSUMER_BATCH_SIZE", 50)))
    semaphore = asyncio.Semaphore(concurrency)
    in_flight: set = set()
    background = [asyncio.create_task(_heartbeat_loop()), asyncio.create_task(_maintenance_loop())]
    backoff = 0.5
    logger.info(
        "Message Queue Consumer Worker đã khởi động (concurrency=%d, batch_size=%d, id=%s)",
        concurrency,
        batch_size,
        message_queue.consumer_id,
    )
    try:
        while True:
            await semaphore.acquire()
            try:
                raw_payloads = await message_queue.dequeue_batch(max_batch=batch_size, timeout=1)
            except asyncio.CancelledError:
                semaphore.release()
                raise
            except Exception as exc:
                semaphore.release()
                logger.error("Không rút được lô job từ Redis (thử lại sau %.1fs): %s", backoff, exc)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 5.0)
                continue
            backoff = 0.5
            if not raw_payloads:
                semaphore.release()
                continue
            task = asyncio.create_task(_handle_batch(raw_payloads, semaphore))
            in_flight.add(task)
            task.add_done_callback(in_flight.discard)
    except asyncio.CancelledError:
        logger.info("Đang dừng Consumer, chờ %d tác vụ dở dang...", len(in_flight))
        if in_flight:
            try:
                await asyncio.wait_for(asyncio.gather(*in_flight, return_exceptions=True), 20)
            except asyncio.TimeoutError:
                logger.warning("Hết 20 s chờ, các job còn lại sẽ được thu hồi bởi worker khác")
        try:
            returned = await message_queue.release_own()
            if returned:
                logger.info("Đã trả %d job chưa xử lý về hàng đợi", returned)
        except Exception as exc:
            logger.warning("Không trả được job về hàng đợi: %s", exc)
        raise
    finally:
        for t in background:
            t.cancel()