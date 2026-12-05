from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Set, Tuple
from app.domain.models import Message, Attachment, Reaction

class IMessageRepository(ABC):
    @abstractmethod
    def create(self, message: Message) -> Message:
        pass

    @abstractmethod
    def create_batch(
            self,
            messages: List[Message],
            client_job_ids: Optional[List[Optional[str]]] = None,
    ) -> List[Message]:
        """Ghi nhiều tin nhắn trong 1 câu INSERT (bỏ qua các client_job_id đã tồn tại)."""
        pass

    @abstractmethod
    def load_batch_validation_context(
            self,
            room_ids: Set[int],
            user_room_pairs: Set[Tuple[int, int]],
            reply_ids: Set[int],
            attachment_ids: Set[int],
    ) -> Dict[str, Any]:
        """Nạp 1 lần dữ liệu cần kiểm tra (phòng, thành viên, tin được reply, tệp đính kèm) cho cả lô."""
        pass

    @abstractmethod
    def get_by_id(self, message_id: int) -> Optional[Message]:
        pass

    @abstractmethod
    def get_by_room_id(self, room_id: int, limit: int = 50, offset: int = 0) -> List[Message]:
        """Tin nhắn của phòng, đã kèm sẵn thông tin người gửi, tệp và biểu cảm."""
        pass

    @abstractmethod
    def get_pinned_by_room_id(self, room_id: int) -> List[Message]:
        pass

    @abstractmethod
    def set_pinned(self, message_id: int, pinned: bool, user_id: Optional[int]) -> Optional[Message]:
        pass

    @abstractmethod
    def update(self, message: Message) -> Message:
        pass

    @abstractmethod
    def soft_delete(self, message_id: int) -> bool:
        pass


class IAttachmentRepository(ABC):
    @abstractmethod
    def create(self, attachment: Attachment) -> Attachment:
        pass

    @abstractmethod
    def get_by_id(self, attachment_id: int) -> Optional[Attachment]:
        pass

    @abstractmethod
    def get_message_room_id(self, attachment_id: int) -> Optional[int]:
        pass


class IReactionRepository(ABC):
    @abstractmethod
    def add(self, reaction: Reaction) -> Reaction:
        pass

    @abstractmethod
    def remove(self, message_id: int, user_id: int, emoji: str) -> bool:
        pass

    @abstractmethod
    def get(self, message_id: int, user_id: int, emoji: str) -> Optional[Reaction]:
        pass

    @abstractmethod
    def list_by_message(self, message_id: int) -> List[Reaction]:
        pass
