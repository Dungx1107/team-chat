import asyncio
import time
from typing import List, Optional, Union
from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from anyio import CancelScope
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel

from app.config import settings
from app.domain.models import Message
from app.infra.db.models import MessageModel
from app.infra.db.session import SessionLocal
from app.infra.db.unit_of_work import SqlAlchemyUnitOfWork
from app.infra.queue.message_queue import message_queue
from app.queries.room_queries import verify_room_and_membership_cached
from app.repositories.message_repo import (
    MessageRepository,
    AttachmentRepository,
    ReactionRepository,
)
from app.repositories.room_repo import RoomRepository
from app.api.schemas import (
    MessageCreateRequest,
    MessageResponse,
    AttachmentResponse,
    ReactionRequest,
    MessageEditRequest,
)
from app.api.dependencies import (
    get_message_service,
    get_current_user_id,
    file_storage,
    room_cache,
    event_publisher,
    require_available,
)
from app.services.message_service import MessageService

# Graceful degradation: Storage hỏng thì chỉ tắt gửi/tải tệp
STORAGE_GUARD = [require_available("storage", "Gửi và tải tệp tạm thời không khả dụng; tin nhắn chữ vẫn gửi bình thường")]

router = APIRouter(tags=["Messages"])


class MessageQueuedResponse(BaseModel):
    status: str = "queued"
    room_id: int
    user_id: int
    detail: str = "Tin nhắn đã được đưa vào hàng đợi xử lý."


class AttachmentStreamingResponse(StreamingResponse):
    """Sở hữu stream đến hết response, kể cả client ngắt giữa chừng."""

    def __init__(self, stream, **kwargs):
        self._stream = stream
        try:
            super().__init__(stream, **kwargs)
        except Exception:
            stream.close()
            raise

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # Disconnect có thể hủy streaming task; cleanup vẫn phải hoàn tất
            # trước khi middleware trả slot download.
            with CancelScope(shield=True):
                await run_in_threadpool(self._stream.close)


def _to_response(msg, svc: MessageService) -> MessageResponse:
    attachment = None
    if msg.attachment:
        a = msg.attachment
        attachment = AttachmentResponse(
            id=a.id,
            filename=a.filename,
            content_type=a.content_type,
            size_bytes=a.size_bytes,
            kind=a.kind,
        )
    return MessageResponse(
        id=msg.id,
        room_id=msg.room_id,
        user_id=msg.user_id,
        content=msg.content,
        message_type=msg.message_type,
        created_at=msg.created_at,
        edited_at=msg.edited_at,
        is_deleted=msg.is_deleted,
        reply_to_id=getattr(msg, "reply_to_id", None),
        forwarded_from_id=getattr(msg, "forwarded_from_id", None),
        pinned=getattr(msg, "pinned", False),
        pinned_at=getattr(msg, "pinned_at", None),
        pinned_by=getattr(msg, "pinned_by", None),
        deleted_at=getattr(msg, "deleted_at", None),
        sender_name=msg.sender_name,
        username=msg.username,
        avatar_url=msg.avatar_url,
        attachment=attachment,
        reactions=svc._summarize_reactions(msg.reactions),
    )


def _validate_queued_message_sync(
    room_id: int, user_id: int, reply_to_id: Optional[int]
) -> None:
    """Kiểm tra phòng & thành viên qua Redis cache (0 kết nối DB khi trúng cache)."""
    verify_room_and_membership_cached(
        cache=room_cache,
        ttl_seconds=settings.CACHE_TTL_SECONDS,
        room_id=room_id,
        user_id=user_id,
        db_session_factory=SessionLocal,
    )
    if reply_to_id is not None:
        db = SessionLocal()
        try:
            reply_room_id = (
                db.query(MessageModel.room_id)
                .filter(MessageModel.id == reply_to_id)
                .scalar()
            )
            if reply_room_id is None or reply_room_id != room_id:
                raise ValueError("Tin nhắn trả lời phải thuộc cùng phòng")
        finally:
            db.close()


def _send_message_sync(
    room_id: int, user_id: int, content: str, reply_to_id: Optional[int]
) -> MessageResponse:
    """Luồng ghi đồng bộ trực tiếp vào DB (khi tắt Message Queue)."""
    db = SessionLocal()
    try:
        svc = MessageService(
            message_repo=MessageRepository(db),
            room_repo=RoomRepository(db),
            attachment_repo=AttachmentRepository(db),
            reaction_repo=ReactionRepository(db),
            file_storage=file_storage,
            event_publisher=event_publisher,
            unit_of_work_factory=SqlAlchemyUnitOfWork,
        )
        msg = svc.send_message(
            room_id=room_id,
            user_id=user_id,
            content=content,
            reply_to_id=reply_to_id,
        )
        return _to_response(msg, svc)
    finally:
        db.close()


@router.post(
    "/rooms/{room_id}/messages",
    response_model=Union[MessageResponse, MessageQueuedResponse],
    status_code=status.HTTP_201_CREATED,
)
async def send_message(
    room_id: int,
    body: MessageCreateRequest,
    response: Response,
    current_user_id: int = Depends(get_current_user_id),
):
    try:
        # Chế độ 1: Bật Message Queue -> Validate qua Redis cache, đẩy Queue, trả 202 ngay
        if settings.ENABLE_MESSAGE_QUEUE:
            # Kiểm tra quy tắc nội dung (rỗng, quá dài...) ngay trên RAM trước khi chạm Redis/DB
            Message(
                room_id=room_id,
                user_id=current_user_id,
                content=body.content,
                reply_to_id=body.reply_to_id,
            )
            await asyncio.to_thread(
                _validate_queued_message_sync,
                room_id,
                current_user_id,
                body.reply_to_id,
            )

            enqueued = await message_queue.enqueue(
                {
                    "room_id": room_id,
                    "user_id": current_user_id,
                    "content": body.content,
                    "reply_to_id": body.reply_to_id,
                    "enqueued_at": time.time(),
                }
            )
            if not enqueued:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Hệ thống đang quá tải, vui lòng thử lại sau vài giây.",
                )

            response.status_code = status.HTTP_202_ACCEPTED
            return MessageQueuedResponse(room_id=room_id, user_id=current_user_id)

        # Chế độ 2: Tắt Message Queue -> Giữ nguyên luồng ghi trực tiếp DB và trả 201 Created
        return await asyncio.to_thread(
            _send_message_sync,
            room_id,
            current_user_id,
            body.content,
            body.reply_to_id,
        )

    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.post(
    "/rooms/{room_id}/messages/upload",
    response_model=MessageResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=STORAGE_GUARD,
)
def upload_file_message(
    room_id: int,
    file: UploadFile = File(...),
    caption: str = Form(""),
    current_user_id: int = Depends(get_current_user_id),
    msg_service: MessageService = Depends(get_message_service),
):
    """Gửi tin nhắn kèm ảnh, video hoặc tài liệu."""
    try:
        msg = msg_service.send_file_message(
            room_id=room_id,
            user_id=current_user_id,
            file_obj=file.file,
            filename=file.filename or "tep-dinh-kem",
            content_type=file.content_type or "application/octet-stream",
            caption=caption,
        )
        return _to_response(msg, msg_service)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.get("/rooms/{room_id}/messages", response_model=List[MessageResponse])
def get_messages(
    room_id: int,
    limit: int = 50,
    offset: int = 0,
    current_user_id: int = Depends(get_current_user_id),
    msg_service: MessageService = Depends(get_message_service),
):
    try:
        messages = msg_service.get_room_messages(
            room_id=room_id,
            user_id=current_user_id,
            limit=limit,
            offset=offset,
        )
        return [_to_response(m, msg_service) for m in messages]
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.get("/rooms/{room_id}/pinned-messages", response_model=List[MessageResponse])
def get_pinned_messages(
    room_id: int,
    current_user_id: int = Depends(get_current_user_id),
    msg_service: MessageService = Depends(get_message_service),
):
    try:
        messages = msg_service.get_pinned_messages(room_id, current_user_id)
        return [_to_response(message, msg_service) for message in messages]
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.delete("/messages/{message_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_message(
    message_id: int,
    current_user_id: int = Depends(get_current_user_id),
    msg_service: MessageService = Depends(get_message_service),
):
    """Xóa mềm: tự xóa tin của mình, hoặc ADMIN/OWNER xóa tin người khác."""
    try:
        msg_service.delete_message(message_id, current_user_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.patch("/messages/{message_id}", response_model=MessageResponse)
def edit_message(
    message_id: int,
    body: MessageEditRequest,
    current_user_id: int = Depends(get_current_user_id),
    msg_service: MessageService = Depends(get_message_service),
):
    try:
        return _to_response(msg_service.edit_message(message_id, current_user_id, body.content), msg_service)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.post("/messages/{message_id}/pin", response_model=MessageResponse)
def pin_message(
    message_id: int,
    current_user_id: int = Depends(get_current_user_id),
    msg_service: MessageService = Depends(get_message_service),
):
    try:
        return _to_response(msg_service.pin_message(message_id, current_user_id), msg_service)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.delete("/messages/{message_id}/pin", response_model=MessageResponse)
def unpin_message(
    message_id: int,
    current_user_id: int = Depends(get_current_user_id),
    msg_service: MessageService = Depends(get_message_service),
):
    try:
        return _to_response(msg_service.unpin_message(message_id, current_user_id), msg_service)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.post("/messages/{message_id}/reactions")
def toggle_reaction(
    message_id: int,
    body: ReactionRequest,
    current_user_id: int = Depends(get_current_user_id),
    msg_service: MessageService = Depends(get_message_service),
):
    """Thả biểu cảm; gọi lại lần nữa với cùng emoji sẽ gỡ biểu cảm đó."""
    try:
        return msg_service.toggle_reaction(message_id, current_user_id, body.emoji)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))


@router.get("/attachments/{attachment_id}", dependencies=STORAGE_GUARD)
def download_attachment(
    attachment_id: int,
    current_user_id: int = Depends(get_current_user_id),
    msg_service: MessageService = Depends(get_message_service),
):
    try:
        attachment = msg_service.get_attachment(attachment_id, current_user_id)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))

    if not file_storage.exists(attachment.stored_name):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tệp không còn trên hệ thống")

    stream = file_storage.open_stream(attachment.stored_name)
    # Ảnh/video hiển thị ngay trong trình duyệt, tệp khác thì tải về
    disposition = "inline" if attachment.kind in ("IMAGE", "VIDEO", "AUDIO") else "attachment"
    return AttachmentStreamingResponse(
        stream,
        media_type=attachment.content_type,
        headers={
            "Content-Disposition": f'{disposition}; filename*=UTF-8\'\'{attachment.filename}',
            "Content-Length": str(attachment.size_bytes),
        },
    )
