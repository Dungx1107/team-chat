from datetime import datetime
from typing import Dict, Iterable, List, Optional
from sqlalchemy.orm import Session, joinedload
from app.repositories.write_repository import SqlAlchemyWriteRepository
from app.domain.interfaces import (
    IMessageRepository,
    IAttachmentRepository,
    IReactionRepository,
)
from app.domain.models import Message, Attachment, Reaction
from app.infra.db.models import (
    MessageModel,
    AttachmentModel,
    RoomMemberModel,
    ReactionModel,
    UserModel,
)


def _attachment_to_entity(model: Optional[AttachmentModel]) -> Optional[Attachment]:
    if not model:
        return None
    return Attachment(
        id=model.id,
        filename=model.filename,
        stored_name=model.stored_name,
        content_type=model.content_type,
        size_bytes=model.size_bytes,
        uploaded_by=model.uploaded_by,
        created_at=model.created_at,
    )


def _reaction_to_entity(model: ReactionModel) -> Reaction:
    return Reaction(
        id=model.id,
        message_id=model.message_id,
        user_id=model.user_id,
        emoji=model.emoji,
        created_at=model.created_at,
    )


_UNSET = object()


class MessageRepository(SqlAlchemyWriteRepository, IMessageRepository):
    def _nicknames(self, room_id: int, user_ids: Iterable[int]) -> Dict[int, str]:
        """Biệt danh trong phòng của nhiều người gửi, một truy vấn cho cả trang tin."""
        ids = set(user_ids)
        if not ids:
            return {}
        return dict(
            self.db.query(RoomMemberModel.user_id, RoomMemberModel.nickname)
            .filter(
                RoomMemberModel.room_id == room_id,
                RoomMemberModel.user_id.in_(ids),
                RoomMemberModel.nickname.isnot(None),
            )
            .all()
        )

    def _to_entities(self, models: List[MessageModel]) -> List[Message]:
        """Đổi cả trang tin sang thực thể. Biệt danh lấy một lần cho mọi người gửi,
        thay vì một truy vấn cho mỗi tin (N+1: trang 50 tin từng tốn 50 truy vấn)."""
        nicknames: Dict[int, str] = {}
        for room_id in {m.room_id for m in models}:
            for user_id, nick in self._nicknames(room_id, (m.user_id for m in models if m.room_id == room_id)).items():
                nicknames[(room_id, user_id)] = nick
        return [self._to_entity(m, nickname=nicknames.get((m.room_id, m.user_id))) for m in models]

    def _to_entity(self, model: MessageModel, sender: Optional[UserModel] = None, nickname=_UNSET) -> Message:
        user = sender if sender is not None else model.sender
        entity = Message.__new__(Message)  # bỏ qua __init__ để không kích hoạt lại validate
        entity.id = model.id
        entity.room_id = model.room_id
        entity.user_id = model.user_id
        entity.content = model.content
        entity.message_type = model.message_type
        entity.attachment_id = model.attachment_id
        entity.created_at = model.created_at
        entity.edited_at = model.edited_at
        entity.is_deleted = model.is_deleted
        entity.reply_to_id = model.reply_to_id
        entity.forwarded_from_id = model.forwarded_from_id
        entity.pinned = model.pinned
        entity.pinned_at = model.pinned_at
        entity.pinned_by = model.pinned_by
        entity.deleted_at = model.deleted_at
        if nickname is _UNSET:
            # Gọi lẻ cho một tin (vd. vừa gửi): một truy vấn là chấp nhận được
            nickname = self._nicknames(model.room_id, [model.user_id]).get(model.user_id)
        entity.sender_name = nickname or (f"{user.last_name} {user.first_name}".strip() if user else None)
        entity.username = user.username if user else None
        entity.avatar_url = user.avatar_url if user else None
        entity.attachment = _attachment_to_entity(model.attachment)
        entity.reactions = [_reaction_to_entity(r) for r in model.reactions]
        return entity

    def create(self, message: Message) -> Message:
        model = MessageModel(
            room_id=message.room_id,
            user_id=message.user_id,
            content=message.content,
            message_type=message.message_type,
            attachment_id=message.attachment_id,
            created_at=message.created_at,
            reply_to_id=message.reply_to_id,
            forwarded_from_id=message.forwarded_from_id,
            pinned=message.pinned,
            pinned_at=message.pinned_at,
            pinned_by=message.pinned_by,
            deleted_at=message.deleted_at,
        )
        self.db.add(model)
        self._finish_write()
        if self._commit_on_write:
            self.db.refresh(model)
        # get_by_id vẫn nạp đủ sender/attachment/reactions cho response.
        return self.get_by_id(model.id)

    def get_by_id(self, message_id: int) -> Optional[Message]:
        model = (
            self.db.query(MessageModel)
            .options(
                joinedload(MessageModel.sender),
                joinedload(MessageModel.attachment),
                joinedload(MessageModel.reactions),
            )
            .filter(MessageModel.id == message_id)
            .first()
        )
        return self._to_entity(model) if model else None

    def get_by_room_id(self, room_id: int, limit: int = 50, offset: int = 0) -> List[Message]:
        """Nạp sẵn người gửi, tệp đính kèm và biểu cảm trong cùng một truy vấn.

        Nếu không eager load, mỗi tin nhắn sẽ sinh thêm 3 truy vấn phụ
        (bài toán N+1) -- với 50 tin nhắn là 151 truy vấn thay vì 1.

        Truy vấn sắp xếp MỚI NHẤT TRƯỚC rồi mới cắt theo limit, vì phòng chat
        cần trang đầu là những tin gần đây. Sắp xếp cũ nhất trước rồi cắt sẽ
        trả về 50 tin đầu tiên của phòng, nên khi phòng có hơn 50 tin thì tin
        mới gửi biến mất sau khi tải lại trang. Kết quả được đảo lại trước khi
        trả về, để thứ tự hiển thị vẫn là cũ -> mới như giao diện mong đợi.
        `offset` nhờ vậy cũng có nghĩa đúng: offset=50 là 50 tin cũ hơn nữa.
        """
        models = (
            self.db.query(MessageModel)
            .options(
                joinedload(MessageModel.sender),
                joinedload(MessageModel.attachment),
                joinedload(MessageModel.reactions),
            )
            .filter(MessageModel.room_id == room_id)
            .order_by(MessageModel.created_at.desc(), MessageModel.id.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return self._to_entities(list(reversed(models)))

    def get_pinned_by_room_id(self, room_id: int) -> List[Message]:
        models = (
            self.db.query(MessageModel)
            .options(
                joinedload(MessageModel.sender),
                joinedload(MessageModel.attachment),
                joinedload(MessageModel.reactions),
            )
            .filter(MessageModel.room_id == room_id, MessageModel.pinned.is_(True))
            .order_by(MessageModel.pinned_at.desc(), MessageModel.id.desc())
            .all()
        )
        return self._to_entities(models)

    def set_pinned(self, message_id: int, pinned: bool, user_id: Optional[int]) -> Optional[Message]:
        model = self.db.query(MessageModel).filter(MessageModel.id == message_id).first()
        if not model:
            return None
        model.pinned = pinned
        model.pinned_at = datetime.utcnow() if pinned else None
        model.pinned_by = user_id if pinned else None
        self._finish_write()
        return self.get_by_id(message_id)

    def update(self, message: Message) -> Message:
        model = self.db.query(MessageModel).filter(MessageModel.id == message.id).first()
        if not model:
            raise ValueError("Tin nhắn không tồn tại")
        model.content = message.content
        model.edited_at = message.edited_at
        model.is_deleted = message.is_deleted
        model.deleted_at = message.deleted_at
        model.pinned = message.pinned
        model.pinned_at = message.pinned_at
        model.pinned_by = message.pinned_by
        self._finish_write()
        return self.get_by_id(model.id)

    def soft_delete(self, message_id: int) -> bool:
        model = self.db.query(MessageModel).filter(MessageModel.id == message_id).first()
        if not model:
            return False
        model.is_deleted = True
        model.content = ""
        model.deleted_at = datetime.utcnow()
        self._finish_write()
        return True


class AttachmentRepository(SqlAlchemyWriteRepository, IAttachmentRepository):
    def create(self, attachment: Attachment) -> Attachment:
        model = AttachmentModel(
            filename=attachment.filename,
            stored_name=attachment.stored_name,
            content_type=attachment.content_type,
            size_bytes=attachment.size_bytes,
            uploaded_by=attachment.uploaded_by,
            created_at=attachment.created_at,
        )
        self.db.add(model)
        self._finish_write()
        if self._commit_on_write:
            self.db.refresh(model)
        return _attachment_to_entity(model)

    def get_by_id(self, attachment_id: int) -> Optional[Attachment]:
        model = self.db.query(AttachmentModel).filter(AttachmentModel.id == attachment_id).first()
        return _attachment_to_entity(model)

    def get_message_room_id(self, attachment_id: int) -> Optional[int]:
        return (
            self.db.query(MessageModel.room_id)
            .filter(MessageModel.attachment_id == attachment_id)
            .scalar()
        )


class ReactionRepository(IReactionRepository):
    def __init__(self, db: Session):
        self.db = db

    def add(self, reaction: Reaction) -> Reaction:
        model = ReactionModel(
            message_id=reaction.message_id,
            user_id=reaction.user_id,
            emoji=reaction.emoji,
            created_at=reaction.created_at,
        )
        self.db.add(model)
        self.db.commit()
        self.db.refresh(model)
        return _reaction_to_entity(model)

    def get(self, message_id: int, user_id: int, emoji: str) -> Optional[Reaction]:
        model = self.db.query(ReactionModel).filter(
            ReactionModel.message_id == message_id,
            ReactionModel.user_id == user_id,
            ReactionModel.emoji == emoji,
        ).first()
        return _reaction_to_entity(model) if model else None

    def remove(self, message_id: int, user_id: int, emoji: str) -> bool:
        deleted = self.db.query(ReactionModel).filter(
            ReactionModel.message_id == message_id,
            ReactionModel.user_id == user_id,
            ReactionModel.emoji == emoji,
        ).delete(synchronize_session=False)
        self.db.commit()
        return deleted > 0

    def list_by_message(self, message_id: int) -> List[Reaction]:
        models = self.db.query(ReactionModel).filter(
            ReactionModel.message_id == message_id
        ).all()
        return [_reaction_to_entity(m) for m in models]
