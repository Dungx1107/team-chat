from app.domain.interfaces.unit_of_work import IUnitOfWork
from app.infra.db.session import SessionLocal
from app.repositories.room_repo import RoomRepository
from app.repositories.message_repo import MessageRepository, AttachmentRepository
from app.repositories.refresh_token_repo import RefreshTokenRepository


class SqlAlchemyUnitOfWork(IUnitOfWork):
    """Sở hữu Session riêng, không commit transaction của dependency khác."""

    def __init__(self, session_factory=SessionLocal):
        self._session_factory = session_factory
        self._session = None
        self._committed = False

    def __enter__(self):
        if self._session is not None:
            raise RuntimeError("Unit of Work đang được sử dụng")
        self._session = self._session_factory()
        self._committed = False
        self.rooms = RoomRepository(self._session, commit_on_write=False)
        self.messages = MessageRepository(self._session, commit_on_write=False)
        self.attachments = AttachmentRepository(self._session, commit_on_write=False)
        self.refresh_tokens = RefreshTokenRepository(self._session, commit_on_write=False)
        return self

    def commit(self) -> None:
        if self._session is None or self._committed:
            raise RuntimeError("Unit of Work không ở trạng thái có thể commit")
        self._session.commit()
        self._committed = True

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        try:
            self._session.rollback()
        finally:
            self._session.close()
            self._session = None
