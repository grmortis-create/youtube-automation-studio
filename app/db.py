"""Database engine + session helpers (SQLite via SQLModel)."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine

from .config import DB_PATH

_engine = create_engine(
    f"sqlite:///{DB_PATH}",
    echo=False,
    connect_args={"check_same_thread": False},
)


@event.listens_for(_engine, "connect")
def _set_sqlite_pragma(dbapi_connection, _):
    cur = dbapi_connection.cursor()
    cur.execute("PRAGMA journal_mode=WAL")      # concurrent reads while a job writes
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA busy_timeout=5000")
    cur.close()


def init_db() -> None:
    # import models so SQLModel registers every table before create_all
    from . import models  # noqa: F401
    SQLModel.metadata.create_all(_engine)
    _migrate()


def _migrate() -> None:
    """Tiny additive migrator: add columns introduced after a DB already exists.
    SQLite ALTER TABLE ADD COLUMN is safe + idempotent here (guarded by a check)."""
    additions = {
        "video": [("approved", "BOOLEAN DEFAULT 0"), ("approved_at", "DATETIME")],
        "channel": [("kind", "VARCHAR DEFAULT 'documentary'")],
    }
    try:
        with _engine.begin() as conn:
            for table, cols in additions.items():
                existing = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})").all()}
                for name, ddl in cols:
                    if name not in existing:
                        conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
    except Exception:  # pragma: no cover — never block startup on migration
        pass


def get_engine():
    return _engine


@contextmanager
def session_scope() -> Iterator[Session]:
    """Short-lived transactional session — commit on success, rollback on error."""
    s = Session(_engine)
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def get_session() -> Iterator[Session]:
    """FastAPI dependency."""
    with Session(_engine) as s:
        yield s
