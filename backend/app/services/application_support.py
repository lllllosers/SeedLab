"""Shared persistence and audit helpers without transport dependencies."""
from collections.abc import Iterator
from contextlib import contextmanager
import sqlite3

from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.contracts.errors import ConflictError, NotFoundError
from app.models import AuditLog


@contextmanager
def fact_write(db: Session) -> Iterator[None]:
    """Reserve the SQLite writer before reading facts used to authorize a change."""
    connection = db.connection()
    if db.new or db.dirty or db.deleted:
        raise ConflictError("当前有尚未保存的更改，请先完成该操作后再试")

    sqlite = connection.dialect.name == "sqlite"
    # Auth SELECTs autobegin the Session but, with our SQLite driver settings,
    # do not begin a database transaction. Never reuse an existing snapshot.
    if sqlite and connection.connection.driver_connection.in_transaction:
        raise ConflictError("当前操作尚未结束，请刷新页面后重试")

    try:
        if sqlite:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        # A caller may have previously loaded facts into its identity map.
        db.expire_all()
        yield
        commit_or_conflict(db)
    except OperationalError as exc:
        db.rollback()
        code = getattr(exc.orig, "sqlite_errorcode", 0) or 0
        if sqlite and (code & 0xff) in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
            raise ConflictError("其他操作正在保存实验数据，请刷新页面后重试") from exc
        raise
    except Exception:
        db.rollback()
        raise


def record(db: Session, user_id: str, action: str, entity_type: str, entity_id: str, before: dict | None, after: dict | None) -> None:
    db.add(AuditLog(user_id=user_id, action=action, entity_type=entity_type, entity_id=entity_id, before=before, after=after))


def commit_or_conflict(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("编号或名称已存在，或数据正在被引用") from exc


def flush_or_conflict(db: Session) -> None:
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("编号或名称已存在，或数据正在被引用") from exc


def require_entity(db: Session, model: type, entity_id: str):
    item = db.get(model, entity_id)
    if item is None:
        raise NotFoundError("找不到所选内容，请刷新页面后重试")
    return item
