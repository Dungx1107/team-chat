from sqlalchemy.orm import Session


class SqlAlchemyWriteRepository:
    def __init__(self, db: Session, *, commit_on_write: bool = True):
        self.db = db
        self._commit_on_write = commit_on_write

    def _finish_write(self) -> None:
        # Trong UoW, chỉ flush để lấy ID/kiểm tra constraint; Service quyết định commit.
        # Mặc định giữ hành vi của các nghiệp vụ chưa chuyển sang UoW.
        if self._commit_on_write:
            self.db.commit()
        else:
            self.db.flush()
