from datetime import datetime
from typing import Any, BinaryIO, Dict, List, Optional, Set, Tuple

from app.domain.interfaces import (
    IMessageRepository,
    IRoomRepository,
    IAttachmentRepository,
    IReactionRepository,
    IFileStorage,
    IEventPublisher,
)
from app.domain.interfaces.event_publisher import NullEventPublisher
from app.domain.interfaces.unit_of_work import UnitOfWorkFactory
from app.domain.models import Message, Attachment, Reaction, RoomMember


class MessageService:
    """Nghiệp vụ tin nhắn: gửi, đọc, xóa, đính kèm tệp và biểu cảm."""

    def __init__(
        self,
        message_repo: IMessageRepository,
        room_repo: IRoomRepository,
        attachment_repo: Optional[IAttachmentRepository] = None,
        reaction_repo: Optional[IReactionRepository] = None,
        file_storage: Optional[IFileStorage] = None,
        event_publisher: Optional[IEventPublisher] = None,
        *,
        unit_of_work_factory: UnitOfWorkFactory,
    ):
        self.message_repo = message_repo
        self.room_repo = room_repo
        self.attachment_repo = attachment_repo
        self.reaction_repo = reaction_repo
        self.file_storage = file_storage
        self.events = event_publisher or NullEventPublisher()
        self.unit_of_work_factory = unit_of_work_factory

    # ---------- Kiểm tra quyền ----------

    def _require_room(self, room_id: int):
        room = self.room_repo.get_by_id(room_id)
        if not room:
            raise ValueError("Phòng chat không tồn tại")
        return room

    def _require_membership(self, room_id: int, user_id: int) -> RoomMember:
        """Mọi thao tác với tin nhắn đều đòi hỏi là thành viên của phòng.

        Đây là chốt chặn bảo mật: trước đây ai đăng nhập cũng đọc được
        tin nhắn của mọi phòng, kể cả phòng riêng tư.
        """
        member = self.room_repo.get_member(room_id, user_id)
        if not member:
            raise PermissionError("Bạn không phải thành viên của phòng này")
        return member

    # ---------- Gửi và đọc tin nhắn ----------
    #
    # Gửi tin KHÔNG tự cho người lạ vào phòng công khai nữa. Trước đây có, nên đó là
    # một cửa vào thứ hai không đi qua RoomService.join_room -- người đã bị xóa khỏi
    # phòng chỉ cần gửi một tin là vào lại được. Giờ join_room là cửa vào duy nhất.

    def validate_send_message(
        self, room_id: int, user_id: int, reply_to_id: Optional[int] = None
    ) -> None:
        """Kiểm tra phòng tồn tại, quyền thành viên và tin nhắn được trả lời.
        Dùng chung cho cả luồng gửi đồng bộ lẫn tầng Producer trước khi đẩy vào Queue.
        """
        self._require_room(room_id)
        self._require_membership(room_id, user_id)

        if reply_to_id is not None:
            reply = self.message_repo.get_by_id(reply_to_id)
            if not reply or reply.room_id != room_id:
                raise ValueError("Tin nhắn trả lời phải thuộc cùng phòng")

    def send_message(
        self, room_id: int, user_id: int, content: str, reply_to_id: Optional[int] = None
    ) -> Message:
        self.validate_send_message(room_id=room_id, user_id=user_id, reply_to_id=reply_to_id)

        new_message = Message(room_id=room_id, user_id=user_id, content=content, reply_to_id=reply_to_id)
        created = self.message_repo.create(new_message)

        self.events.publish_to_room(room_id, "message.created", {"message": self._to_payload(created)})
        self.events.publish_to_room(room_id, "room.summary_updated", {
            "room_id": room_id, "last_message": self._to_payload(created),
        })
        return created

    def send_messages_batch(
            self, items: List[Dict[str, Any]]
    ) -> Tuple[List[Message], List[Tuple[Dict[str, Any], Exception]]]:
        """Xác thực, ghi DB và phát sự kiện realtime cho cả lô tin nhắn.

        Trả về (created_messages, rejected_items):
        - Các tin lỗi nghiệp vụ (mất quyền, phòng bị xóa, nội dung rỗng...) bị tách riêng
          vào rejected_items để không làm hỏng các tin hợp lệ còn lại trong cùng lô.
        - Chỉ phát sự kiện realtime cho các tin thực sự được INSERT (bỏ qua trùng client_job_id).
        """
        if not items:
            return [], []

        room_ids: Set[int] = set()
        user_room_pairs: Set[Tuple[int, int]] = set()
        reply_ids: Set[int] = set()
        attachment_ids: Set[int] = set()

        for item in items:
            room_id = item.get("room_id")
            user_id = item.get("user_id")
            if room_id is not None:
                room_ids.add(room_id)
                if user_id is not None:
                    user_room_pairs.add((room_id, user_id))
            if item.get("reply_to_id") is not None:
                reply_ids.add(item["reply_to_id"])
            if item.get("attachment_id") is not None:
                attachment_ids.add(item["attachment_id"])

        ctx = self.message_repo.load_batch_validation_context(
            room_ids=room_ids,
            user_room_pairs=user_room_pairs,
            reply_ids=reply_ids,
            attachment_ids=attachment_ids,
        )

        valid_messages: List[Message] = []
        valid_job_ids: List[Optional[str]] = []
        rejected: List[Tuple[Dict[str, Any], Exception]] = []
        seen_job_ids: Set[str] = set()

        for item in items:
            job_id = item.get("client_job_id")
            if job_id is not None:
                if job_id in seen_job_ids:
                    continue
                seen_job_ids.add(job_id)

            try:
                room_id = item["room_id"]
                user_id = item["user_id"]
                content = item.get("content", "")
                reply_to_id = item.get("reply_to_id")
                attachment_id = item.get("attachment_id")
                message_type = item.get("message_type")

                if room_id not in ctx["existing_rooms"]:
                    raise ValueError("Phòng chat không tồn tại")
                if (room_id, user_id) not in ctx["memberships"]:
                    raise PermissionError("Bạn không phải thành viên của phòng này")
                if reply_to_id is not None:
                    reply_info = ctx["reply_messages"].get(reply_to_id)
                    if not reply_info or reply_info["room_id"] != room_id:
                        raise ValueError("Tin nhắn trả lời phải thuộc cùng phòng")
                if attachment_id is not None:
                    if attachment_id not in ctx["attachments"]:
                        raise ValueError("Tệp không tồn tại")
                    if ctx["attachments"][attachment_id] != user_id:
                        raise PermissionError("Bạn không có quyền sử dụng tệp này")

                msg_kwargs: Dict[str, Any] = {
                    "room_id": room_id,
                    "user_id": user_id,
                    "content": content,
                    "reply_to_id": reply_to_id,
                    "attachment_id": attachment_id,
                }
                if message_type is not None:
                    msg_kwargs["message_type"] = message_type

                valid_messages.append(Message(**msg_kwargs))
                valid_job_ids.append(job_id)
            except (KeyError, TypeError, ValueError, PermissionError) as exc:
                rejected.append((item, exc))

        if not valid_messages:
            return [], rejected

        created_messages = self.message_repo.create_batch(
            valid_messages, client_job_ids=valid_job_ids
        )

        last_payload_by_room: Dict[int, dict] = {}
        for created in created_messages:
            payload = self._to_payload(created)
            self.events.publish_to_room(
                created.room_id, "message.created", {"message": payload}
            )
            last_payload_by_room[created.room_id] = payload

        for room_id, last_payload in last_payload_by_room.items():
            self.events.publish_to_room(
                room_id,
                "room.summary_updated",
                {"room_id": room_id, "last_message": last_payload},
            )

        return created_messages, rejected

    def create_system_message(self, room_id: int, user_id: int, content: str) -> Message:
        self._require_room(room_id)
        self._require_membership(room_id, user_id)
        message = Message(
            room_id=room_id,
            user_id=user_id,
            content=content,
            message_type=Message.TYPE_SYSTEM,
        )
        created = self.message_repo.create(message)
        self.events.publish_to_room(room_id, "message.created", {"message": self._to_payload(created)})
        return created

    def send_file_message(
        self,
        room_id: int,
        user_id: int,
        file_obj: BinaryIO,
        filename: str,
        content_type: str,
        caption: str = "",
    ) -> Message:
        if not self.file_storage or not self.attachment_repo:
            raise ValueError("Chức năng đính kèm tệp chưa được cấu hình")

        # Transaction đọc kết thúc trước upload để trả connection về pool.
        with self.unit_of_work_factory() as uow:
            self._require_file_access(uow.rooms, room_id, user_id)

        stored_name, size_bytes = self.file_storage.save(file_obj, filename)

        metadata_committed = False
        try:
            # Entity tự kiểm tra dung lượng và tính hợp lệ
            attachment = Attachment(
                filename=filename,
                stored_name=stored_name,
                content_type=content_type,
                size_bytes=size_bytes,
                uploaded_by=user_id,
            )
            with self.unit_of_work_factory() as uow:
                # Quyền có thể bị thu hồi trong thời gian upload.
                self._require_file_access(uow.rooms, room_id, user_id)
                saved_attachment = uow.attachments.create(attachment)
                message = Message(
                    room_id=room_id,
                    user_id=user_id,
                    content=caption or "",
                    message_type=Message.TYPE_FILE,
                    attachment_id=saved_attachment.id,
                )
                created = uow.messages.create(message)
                uow.commit()
                metadata_committed = True
        except Exception:
            # Storage nằm ngoài SQL transaction; dọn object khi lưu metadata lỗi.
            # Giữ nguyên lỗi nghiệp vụ/DB nếu cleanup cũng thất bại.
            if not metadata_committed:
                try:
                    self.file_storage.delete(stored_name)
                except Exception:
                    logger.warning("Không dọn được file sau khi lưu metadata thất bại", exc_info=True)
            raise

        self.events.publish_to_room(room_id, "message.created", {"message": self._to_payload(created)})
        self.events.publish_to_room(room_id, "room.summary_updated", {
            "room_id": room_id, "last_message": self._to_payload(created),
        })
        return created

    @staticmethod
    def _require_file_access(room_repo: IRoomRepository, room_id: int, user_id: int) -> None:
        if not room_repo.get_by_id(room_id):
            raise ValueError("Phòng chat không tồn tại")
        if not room_repo.get_member(room_id, user_id):
            raise PermissionError("Bạn không phải thành viên của phòng này")

    def get_room_messages(
        self, room_id: int, user_id: int, limit: int = 50, offset: int = 0
    ) -> List[Message]:
        self._require_room(room_id)
        self._require_membership(room_id, user_id)
        return self.message_repo.get_by_room_id(room_id=room_id, limit=limit, offset=offset)

    def delete_message(self, message_id: int, user_id: int) -> bool:
        message = self.message_repo.get_by_id(message_id)
        if not message:
            raise ValueError("Tin nhắn không tồn tại")

        member = self._require_membership(message.room_id, user_id)

        # Tự xóa tin của mình, hoặc là quản trị viên/chủ phòng xóa tin người khác
        if not message.is_sent_by(user_id) and not member.can_moderate_messages():
            raise PermissionError("Bạn chỉ được xóa tin nhắn của chính mình")

        deleted = self.message_repo.soft_delete(message_id)
        if deleted:
            self.events.publish_to_room(message.room_id, "message.deleted", {
                "message_id": message_id,
                "room_id": message.room_id,
                "deleted_by": user_id,
            })
        return deleted

    def get_attachment(self, attachment_id: int, user_id: int) -> Attachment:
        """Lấy metadata tệp. Người tải phải là thành viên phòng chứa tệp đó."""
        if not self.attachment_repo:
            raise ValueError("Chức năng đính kèm tệp chưa được cấu hình")

        attachment = self.attachment_repo.get_by_id(attachment_id)
        if not attachment:
            raise ValueError("Tệp không tồn tại")
        room_id = self.attachment_repo.get_message_room_id(attachment_id)
        if room_id is None:
            raise ValueError("Tệp không còn gắn với tin nhắn")
        self._require_membership(room_id, user_id)
        return attachment

    def edit_message(self, message_id: int, user_id: int, content: str) -> Message:
        message = self.message_repo.get_by_id(message_id)
        if not message:
            raise ValueError("Tin nhắn không tồn tại")
        self._require_membership(message.room_id, user_id)
        if not message.is_sent_by(user_id):
            raise PermissionError("Bạn chỉ được chỉnh sửa tin nhắn của chính mình")
        message.edit(content)
        updated = self.message_repo.update(message)
        self.events.publish_to_room(updated.room_id, "message.updated", {"message": self._to_payload(updated)})
        return updated

    def set_pinned(self, message_id: int, user_id: int, pinned: bool) -> Message:
        message = self.message_repo.get_by_id(message_id)
        if not message:
            raise ValueError("Tin nhắn không tồn tại")
        member = self._require_membership(message.room_id, user_id)
        if not member.can_moderate_messages():
            raise PermissionError("Chỉ OWNER hoặc ADMIN mới được ghim tin nhắn")
        updated = self.message_repo.set_pinned(message_id, pinned, user_id)
        if not updated:
            raise ValueError("Tin nhắn không tồn tại")
        self.events.publish_to_room(message.room_id, "message.pinned", {
            "type": "message.pinned",
            "message_id": message.id, "room_id": message.room_id,
            "pinned": pinned, "pinned_by": user_id,
            "pinned_at": updated.pinned_at,
            "message": self._to_payload(updated),
        })
        return updated

    def pin_message(self, message_id: int, user_id: int) -> Message:
        return self.set_pinned(message_id, user_id, True)

    def unpin_message(self, message_id: int, user_id: int) -> Message:
        return self.set_pinned(message_id, user_id, False)

    def get_pinned_messages(self, room_id: int, user_id: int) -> List[Message]:
        self._require_room(room_id)
        self._require_membership(room_id, user_id)
        return self.message_repo.get_pinned_by_room_id(room_id)

    # ---------- Biểu cảm ----------

    def toggle_reaction(self, message_id: int, user_id: int, emoji: str) -> dict:
        """Thả biểu cảm; nếu đã thả rồi thì gỡ ra (hành vi giống Slack/Discord)."""
        if not self.reaction_repo:
            raise ValueError("Chức năng biểu cảm chưa được cấu hình")

        message = self.message_repo.get_by_id(message_id)
        if not message:
            raise ValueError("Tin nhắn không tồn tại")

        self._require_membership(message.room_id, user_id)

        existing = self.reaction_repo.get(message_id, user_id, emoji)
        if existing:
            self.reaction_repo.remove(message_id, user_id, emoji)
            action = "removed"
        else:
            # Entity Reaction tự chặn emoji không nằm trong danh sách cho phép
            self.reaction_repo.add(Reaction(message_id=message_id, user_id=user_id, emoji=emoji))
            action = "added"

        reactions = self.reaction_repo.list_by_message(message_id)
        payload = {
            "message_id": message_id,
            "room_id": message.room_id,
            "action": "add" if action == "added" else "remove",
            "user_id": user_id,
            "emoji": emoji,
            "reactions": self._summarize_reactions(reactions),
        }
        self.events.publish_to_room(message.room_id, "message.reaction", payload)
        return payload

    # ---------- Chuyển đổi dữ liệu cho sự kiện realtime ----------

    @staticmethod
    def _summarize_reactions(reactions: List[Reaction]) -> List[dict]:
        """Gom biểu cảm theo emoji: mỗi loại kèm số lượng và ai đã thả."""
        grouped: dict = {}
        for r in reactions:
            entry = grouped.setdefault(r.emoji, {"emoji": r.emoji, "count": 0, "user_ids": []})
            entry["count"] += 1
            entry["user_ids"].append(r.user_id)
        return list(grouped.values())

    def _to_payload(self, message: Message) -> dict:
        data = {
            "id": message.id,
            "room_id": message.room_id,
            "user_id": message.user_id,
            "sender_id": message.user_id,
            "type": message.message_type,
            "content": message.content,
            "message_type": message.message_type,
            "created_at": message.created_at,
            "edited_at": message.edited_at,
            "is_deleted": message.is_deleted,
            "sender_name": message.sender_name,
            "username": message.username,
            "avatar_url": message.avatar_url,
            "reactions": self._summarize_reactions(message.reactions),
            "attachment": None,
            "sender": {
                "id": message.user_id,
                "full_name": message.sender_name,
                "avatar_url": message.avatar_url,
            },
            "reply_to_id": getattr(message, "reply_to_id", None),
            "forwarded_from_id": getattr(message, "forwarded_from_id", None),
            "pinned": getattr(message, "pinned", False),
            "pinned_at": getattr(message, "pinned_at", None),
            "pinned_by": getattr(message, "pinned_by", None),
            "deleted_at": getattr(message, "deleted_at", None),
        }
        if message.attachment:
            a = message.attachment
            data["attachment"] = {
                "id": a.id,
                "filename": a.filename,
                "content_type": a.content_type,
                "size_bytes": a.size_bytes,
                "kind": a.kind,
            }
        return data
