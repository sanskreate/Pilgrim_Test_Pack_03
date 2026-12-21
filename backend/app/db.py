from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import DateTime, create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.types import TypeDecorator

from .config import settings

url = settings.database_url
for prefix in ("postgres://", "postgresql://"):  # hosts hand out both forms
    if url.startswith(prefix):
        url = "postgresql+psycopg://" + url[len(prefix):]

engine = create_engine(url, pool_pre_ping=True,
                       connect_args={"timeout": 30} if url.startswith("sqlite") else {})
Session = sessionmaker(engine, expire_on_commit=False)


@event.listens_for(engine, "connect")
def _sqlite_setup(conn, _):
    if engine.dialect.name == "sqlite":
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")


class Base(DeclarativeBase):
    pass


class UTC(TypeDecorator):
    """Timezone-aware UTC in and out. SQLite drops the timezone otherwise."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return value.astimezone(timezone.utc) if value else None

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def now() -> datetime:
    return datetime.now(timezone.utc)


@contextmanager
def transaction():
    with Session() as s, s.begin():
        yield s


def get_db():
    """One session per request. Endpoints that write commit before they reply."""
    with Session() as s:
        yield s
