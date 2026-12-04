from typing import Dict, List, Optional, Tuple
from sqlalchemy import func
from sqlalchemy.orm import aliased
from app.repositories.write_repository import SqlAlchemyWriteRepository
from app.domain.interfaces import IRoomRepository
from app.domain.models import Room, RoomMember, User
from app.infra.db.models import (
    RoomModel, RoomMemberModel, RoomBanModel, UserModel, MessageModel, AttachmentModel,
)

class RoomRepository(SqlAlchemyWriteRepository, IRoomRepository):
    # ---------- Ánh xạ Model <-> Entity ----------

    def _to_room_entity(self, model: Optional[RoomModel]) -> Optional[Room]:
        if not model:
            return None
        return Room(
            id=model.id,
            name=model.name,
            description=model.description,
            is_private=model.is_private,
            owner_id=model.owner_id,
            avatar_url=model.avatar_url,
            theme_color=model.theme_color,
            created_at=model.created_at,
        )

    def _to_member_entity(self, model: Optional[RoomMemberModel]) -> Optional[RoomMember]:
        if not model:
            return None
        return RoomMember(
            id=model.id,
            room_id=model.room_id,
            user_id=model.user_id,
            role=model.role,
            nickname=model.nickname,
            joined_at=model.joined_at,
        )

    def _to_user_entity(self, model: UserModel) -> User:
        return User(
            id=model.id,
            email=model.email,
            username=model.username,
            password_hash=model.password_hash,
            first_name=model.first_name,
            last_name=model.last_name,
            is_active=model.is_active,
            avatar_url=model.avatar_url,
            bio=model.bio,
            status=model.status,
            created_at=model.created_at,
        )

    # ---------- Phòng ----------

    def create(self, room: Room) -> Room:
        model = RoomModel(
            name=room.name,
            description=room.description,
            is_private=room.is_private,
            owner_id=room.owner_id,
            avatar_url=room.avatar_url,
            theme_color=room.theme_color,
            created_at=room.created_at,
        )
        self.db.add(model)
        self._finish_write()
        # UoW đã flush để lấy ID; các trường còn lại được truyền từ entity.
        # Chỉ cần refresh ở nhánh commit vì Session mặc định expire sau commit.
        if self._commit_on_write:
            self.db.refresh(model)
        return self._to_room_entity(model)

    def get_by_id(self, room_id: int) -> Optional[Room]:
        model = self.db.query(RoomModel).filter(RoomModel.id == room_id).first()
        return self._to_room_entity(model)

    def update(self, room: Room) -> Room:
        model = self.db.query(RoomModel).filter(RoomModel.id == room.id).first()
        if not model:
            raise ValueError("Phòng chat không tồn tại")
        model.name = room.name
        model.description = room.description
        model.is_private = room.is_private
        model.avatar_url = room.avatar_url
        model.theme_color = room.theme_color
        self._finish_write()
        self.db.refresh(model)
        return self._to_room_entity(model)

    def list_all(self, limit: int = 50, offset: int = 0) -> List[Room]:
        models = (
            self.db.query(RoomModel)
            .filter(RoomModel.is_private.is_(False))
            .order_by(RoomModel.created_at.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return [self._to_room_entity(m) for m in models]

    def list_joined_by_user(self, user_id: int, limit: int = 50, offset: int = 0) -> List[Room]:
        """Phòng mà người này đang là thành viên.

        Phòng công khai chưa tham gia không còn hiện ở đây -- muốn thấy thì phải
        tìm theo tên qua search_public. Inner join nên chỉ một truy vấn.
        """
        models = (
            self.db.query(RoomModel)
            .join(
                RoomMemberModel,
                (RoomMemberModel.room_id == RoomModel.id)
                & (RoomMemberModel.user_id == user_id),
            )
            .order_by(RoomModel.created_at.desc(), RoomModel.id.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return [self._to_room_entity(m) for m in models]

    def search_public(self, keyword: str, user_id: int, limit: int = 20) -> List[Room]:
        # Gõ "%" hay "_" phải được hiểu là ký tự thường, không phải ký tự đại diện
        # của LIKE -- nếu không, tìm "%" sẽ liệt kê ra toàn bộ phòng công khai.
        escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        banned_room_ids = (
            self.db.query(RoomBanModel.room_id)
            .filter(RoomBanModel.user_id == user_id)
        )
        models = (
            self.db.query(RoomModel)
            .filter(RoomModel.is_private.is_(False))
            .filter(RoomModel.name.ilike(f"%{escaped}%", escape="\\"))
            .filter(RoomModel.id.notin_(banned_room_ids))
            .order_by(RoomModel.name.asc())
            .limit(limit)
            .all()
        )
        return [self._to_room_entity(m) for m in models]

    def delete(self, room_id: int) -> bool:
        model = self.db.query(RoomModel).filter(RoomModel.id == room_id).first()
        if not model:
            return False
        self.db.delete(model)
        self._finish_write()
        return True

    # ---------- Thành viên ----------

    def add_member(self, member: RoomMember) -> RoomMember:
        model = RoomMemberModel(
            room_id=member.room_id,
            user_id=member.user_id,
            role=member.role,
            joined_at=member.joined_at,
            nickname=member.nickname,
        )
        self.db.add(model)
        self._finish_write()
        if self._commit_on_write:
            self.db.refresh(model)
        return self._to_member_entity(model)

    def update_member_nickname(self, room_id: int, user_id: int, nickname: Optional[str]) -> Optional[RoomMember]:
        model = self.db.query(RoomMemberModel).filter(
            RoomMemberModel.room_id == room_id,
            RoomMemberModel.user_id == user_id,
        ).first()
        if not model:
            return None
        model.nickname = nickname.strip() if nickname and nickname.strip() else None
        self._finish_write()
        self.db.refresh(model)
        return self._to_member_entity(model)

    def list_media(self, room_id: int) -> list:
        rows = (
            self.db.query(AttachmentModel, MessageModel)
            .join(MessageModel, MessageModel.attachment_id == AttachmentModel.id)
            .filter(MessageModel.room_id == room_id, MessageModel.is_deleted.is_(False))
            .order_by(MessageModel.created_at.desc())
            .limit(100)
            .all()
        )
        return [
            {
                "id": attachment.id,
                "filename": attachment.filename,
                "content_type": attachment.content_type,
                "size_bytes": attachment.size_bytes,
                "message_id": message.id,
                "created_at": message.created_at,
            }
            for attachment, message in rows
        ]

    def get_member(self, room_id: int, user_id: int) -> Optional[RoomMember]:
        model = self.db.query(RoomMemberModel).filter(
            RoomMemberModel.room_id == room_id,
            RoomMemberModel.user_id == user_id
        ).first()
        return self._to_member_entity(model)

    def list_members(self, room_id: int) -> List[Tuple[RoomMember, User]]:
        rows = (
            self.db.query(RoomMemberModel, UserModel)
            .join(UserModel, UserModel.id == RoomMemberModel.user_id)
            .filter(RoomMemberModel.room_id == room_id)
            .order_by(RoomMemberModel.role.asc(), UserModel.username.asc())
            .all()
        )
        return [(self._to_member_entity(m), self._to_user_entity(u)) for m, u in rows]

    def update_member_role(self, room_id: int, user_id: int, role: str) -> Optional[RoomMember]:
        model = self.db.query(RoomMemberModel).filter(
            RoomMemberModel.room_id == room_id,
            RoomMemberModel.user_id == user_id
        ).first()
        if not model:
            return None
        model.role = role
        self._finish_write()
        self.db.refresh(model)
        return self._to_member_entity(model)

    def remove_member(self, room_id: int, user_id: int) -> bool:
        deleted = self.db.query(RoomMemberModel).filter(
            RoomMemberModel.room_id == room_id,
            RoomMemberModel.user_id == user_id
        ).delete(synchronize_session=False)
        self._finish_write()
        return deleted > 0

    def count_members(self, room_id: int) -> int:
        return (
            self.db.query(func.count(RoomMemberModel.id))
            .filter(RoomMemberModel.room_id == room_id)
            .scalar()
        ) or 0

    # ---------- Danh sách bị xóa khỏi phòng ----------

    def add_ban(self, room_id: int, user_id: int, banned_by: int) -> None:
        if self.is_banned(room_id, user_id):
            return
        self.db.add(RoomBanModel(room_id=room_id, user_id=user_id, banned_by=banned_by))
        self._finish_write()

    def remove_ban(self, room_id: int, user_id: int) -> None:
        (
            self.db.query(RoomBanModel)
            .filter(RoomBanModel.room_id == room_id, RoomBanModel.user_id == user_id)
            .delete()
        )
        self._finish_write()

    def is_banned(self, room_id: int, user_id: int) -> bool:
        return (
            self.db.query(RoomBanModel.id)
            .filter(RoomBanModel.room_id == room_id, RoomBanModel.user_id == user_id)
            .first()
        ) is not None

    def summarize_rooms(self, room_ids: List[int], user_id: int) -> Dict[int, dict]:
        """Vai trò của user, số thành viên và tin cuối cho nhiều phòng cùng lúc.

        Luôn 3 truy vấn dù có bao nhiêu phòng -- thay cho việc gọi get_member,
        count_members, get_last_message_summary trong vòng lặp (1 + 4N truy vấn).
        """
        summaries = {
            rid: {"my_role": None, "member_count": 0, "last_message": None}
            for rid in room_ids
        }
        if not room_ids:
            return summaries

        roles = (
            self.db.query(RoomMemberModel.room_id, RoomMemberModel.role)
            .filter(RoomMemberModel.room_id.in_(room_ids), RoomMemberModel.user_id == user_id)
            .all()
        )
        for rid, role in roles:
            summaries[rid]["my_role"] = role
        for rid, count in self._member_counts(room_ids).items():
            summaries[rid]["member_count"] = count
        for rid, last in self._last_messages(room_ids).items():
            summaries[rid]["last_message"] = last
        return summaries

    def list_memberships(self, user_id: int) -> List[Tuple[int, str]]:
        """(room_id, vai trò) của mọi phòng người này tham gia, cùng thứ tự với list_joined_by_user."""
        return [
            (room_id, role)
            for room_id, role in (
                self.db.query(RoomMemberModel.room_id, RoomMemberModel.role)
                .join(RoomModel, RoomModel.id == RoomMemberModel.room_id)
                .filter(RoomMemberModel.user_id == user_id)
                .order_by(RoomModel.created_at.desc(), RoomModel.id.desc())
                .all()
            )
        ]

    def get_room_summaries(self, room_ids: List[int]) -> Dict[int, dict]:
        """Thông tin phòng, số thành viên và tin cuối -- phần KHÔNG phụ thuộc người xem.

        3 truy vấn cố định. Phòng không còn tồn tại thì không có trong kết quả.
        """
        if not room_ids:
            return {}
        rooms = self.db.query(RoomModel).filter(RoomModel.id.in_(room_ids)).all()
        counts = self._member_counts(room_ids)
        lasts = self._last_messages(room_ids)
        return {
            m.id: {
                "id": m.id,
                "name": m.name,
                "description": m.description,
                "is_private": m.is_private,
                "owner_id": m.owner_id,
                "created_at": m.created_at,
                "avatar_url": m.avatar_url,
                "theme_color": m.theme_color,
                "member_count": counts.get(m.id, 0),
                "last_message": lasts.get(m.id),
            }
            for m in rooms
        }

    def _member_counts(self, room_ids: List[int]) -> Dict[int, int]:
        return dict(
            self.db.query(RoomMemberModel.room_id, func.count(RoomMemberModel.id))
            .filter(RoomMemberModel.room_id.in_(room_ids))
            .group_by(RoomMemberModel.room_id)
            .all()
        )

    def _last_messages(self, room_ids: List[int]) -> Dict[int, dict]:
        # Đánh số tin trong từng phòng, mới nhất là 1, rồi chỉ lấy hàng số 1
        ranked = (
            self.db.query(
                MessageModel.id.label("message_id"),
                func.row_number().over(
                    partition_by=MessageModel.room_id,
                    order_by=(MessageModel.created_at.desc(), MessageModel.id.desc()),
                ).label("rn"),
            )
            .filter(MessageModel.room_id.in_(room_ids))
            .subquery()
        )
        sender = aliased(RoomMemberModel)
        rows = (
            self.db.query(MessageModel, UserModel, AttachmentModel, sender.nickname)
            .join(ranked, (ranked.c.message_id == MessageModel.id) & (ranked.c.rn == 1))
            .join(UserModel, UserModel.id == MessageModel.user_id)
            .outerjoin(AttachmentModel, AttachmentModel.id == MessageModel.attachment_id)
            .outerjoin(
                sender,
                (sender.room_id == MessageModel.room_id) & (sender.user_id == MessageModel.user_id),
            )
            .all()
        )
        return {
            message.room_id: self._message_summary(message, user, attachment, nickname)
            for message, user, attachment, nickname in rows
        }

    def _message_summary(self, message, user, attachment, nickname) -> dict:
        return {
            "id": message.id,
            "content": "" if message.is_deleted else message.content,
            "sender_name": nickname or f"{user.last_name} {user.first_name}".strip(),
            "created_at": message.created_at,
            "type": message.message_type,
            "is_deleted": message.is_deleted,
            "attachment_filename": attachment.filename if attachment else None,
        }

    def get_last_message_summary(self, room_id: int) -> Optional[dict]:
        row = (
            self.db.query(MessageModel, UserModel, AttachmentModel)
            .join(UserModel, UserModel.id == MessageModel.user_id)
            .outerjoin(AttachmentModel, AttachmentModel.id == MessageModel.attachment_id)
            .filter(MessageModel.room_id == room_id)
            .order_by(MessageModel.created_at.desc(), MessageModel.id.desc())
            .first()
        )
        if not row:
            return None
        message, user, attachment = row
        nickname = (
            self.db.query(RoomMemberModel.nickname)
            .filter(
                RoomMemberModel.room_id == room_id,
                RoomMemberModel.user_id == message.user_id,
            )
            .scalar()
        )
        return self._message_summary(message, user, attachment, nickname)
