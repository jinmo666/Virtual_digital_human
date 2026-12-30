"""SQLAlchemy 2.0 database setup (SQLite default, MySQL / PostgreSQL ready)."""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.config import load_settings


class Base(DeclarativeBase):
    pass


_settings = load_settings()
_connect_args = {"check_same_thread": False} if _settings.database_url.startswith("sqlite") else {}

engine = create_engine(_settings.database_url, echo=False, future=True, connect_args=_connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False, class_=Session)


def init_db() -> None:
    import backend.models  # noqa: F401 - register ORM tables

    Base.metadata.create_all(bind=engine)
