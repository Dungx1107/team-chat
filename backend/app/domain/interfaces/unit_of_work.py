from abc import ABC, abstractmethod
from typing import Callable

from app.domain.interfaces.room_repo import IRoomRepository
from app.domain.interfaces.message_repo import IMessageRepository, IAttachmentRepository
from app.domain.interfaces.refresh_token_repo import IRefreshTokenRepository


class IUnitOfWork(ABC):
    """Một transaction cho nghiệp vụ; thoát mà chưa commit thì rollback."""

    rooms: IRoomRepository
    messages: IMessageRepository
    attachments: IAttachmentRepository
    refresh_tokens: IRefreshTokenRepository

    @abstractmethod
    def __enter__(self) -> "IUnitOfWork":
        pass

    @abstractmethod
    def commit(self) -> None:
        pass

    @abstractmethod
    def __exit__(self, exc_type, exc_value, traceback) -> None:
        pass


UnitOfWorkFactory = Callable[[], IUnitOfWork]
