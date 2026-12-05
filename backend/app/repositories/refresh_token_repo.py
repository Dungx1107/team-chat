from typing import Optional
from app.repositories.write_repository import SqlAlchemyWriteRepository
from app.domain.interfaces import IRefreshTokenRepository
from app.domain.models import RefreshToken
from app.infra.db.models import RefreshTokenModel

class RefreshTokenRepository(SqlAlchemyWriteRepository, IRefreshTokenRepository):
    def _to_entity(self, model: Optional[RefreshTokenModel]) -> Optional[RefreshToken]:
        if not model:
            return None
        return RefreshToken(
            id=model.id,
            user_id=model.user_id,
            token_hash=model.token_hash,
            expires_at=model.expires_at,
            is_revoked=model.is_revoked,
            created_at=model.created_at,
        )

    def create(self, refresh_token: RefreshToken) -> RefreshToken:
        model = RefreshTokenModel(
            user_id=refresh_token.user_id,
            token_hash=refresh_token.token_hash,
            expires_at=refresh_token.expires_at,
            is_revoked=refresh_token.is_revoked,
            created_at=refresh_token.created_at,
        )
        self.db.add(model)
        self._finish_write()
        if self._commit_on_write:
            self.db.refresh(model)
        return self._to_entity(model)

    def get_by_token_hash(self, token_hash: str, *, for_update: bool = False) -> Optional[RefreshToken]:
        query = self.db.query(RefreshTokenModel).filter(RefreshTokenModel.token_hash == token_hash)
        if for_update:
            query = query.with_for_update()
        model = query.first()
        return self._to_entity(model)

    def revoke_token(self, token_hash: str) -> None:
        # Rotation đã khóa token trong cùng transaction, không cần SELECT lại.
        # PostgreSQL RETURNING đồng bộ cả model đang có trong Session.
        updated = self.db.query(RefreshTokenModel).filter(
            RefreshTokenModel.token_hash == token_hash
        ).update({"is_revoked": True}, synchronize_session="fetch")
        if updated:
            self._finish_write()

    def revoke_all_user_tokens(self, user_id: int) -> None:
        self.db.query(RefreshTokenModel).filter(
            RefreshTokenModel.user_id == user_id,
            RefreshTokenModel.is_revoked == False
        ).update({"is_revoked": True})
        self._finish_write()
