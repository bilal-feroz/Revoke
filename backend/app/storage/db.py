"""Persistence. SQLite by default, Postgres when a database URL is given.

Every transaction is serialised, on either database, so that the
read-compare-write sequences in the change pipeline cannot interleave:

* SQLite (one file, WAL): every transaction starts with BEGIN IMMEDIATE. That
  covers the API process and any stdio MCP server process sharing the file.
* Postgres (one database shared by every server instance): every transaction
  first takes one advisory lock, held until it commits or rolls back.

That gives atomicity inside the gateway's own store only; it says nothing about
atomicity with a remote EHR.
"""
from __future__ import annotations

import zlib
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

LOCK_WAIT = "15s"


class Base(DeclarativeBase):
    pass


def is_postgres_url(target: object) -> bool:
    return isinstance(target, str) and target.split(":", 1)[0].split("+", 1)[0] in ("postgres", "postgresql")


def make_engine(target: Path | str, *, schema: str | None = None) -> Engine:
    """``target`` is a SQLite file path or a Postgres URL. ``schema`` keeps test runs apart on one Postgres."""
    if is_postgres_url(target):
        return _postgres_engine(str(target), schema)
    return _sqlite_engine(Path(target))


def _sqlite_engine(db_path: Path) -> Engine:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, _record):  # noqa: ANN001
        # Hand transaction control to SQLAlchemy (pysqlite's implicit BEGIN is unreliable).
        dbapi_conn.isolation_level = None
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA busy_timeout=15000")
        cur.close()

    @event.listens_for(engine, "begin")
    def _on_begin(conn):  # noqa: ANN001
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


def _postgres_engine(url: str, schema: str | None) -> Engine:
    # Hosting providers hand out "postgres://" or "postgresql://"; either way we use the psycopg 3 driver.
    parsed = make_url(url).set(drivername="postgresql+psycopg")
    connect_args: dict = {"prepare_threshold": None}  # safe behind a transaction-mode connection pooler
    if schema:
        connect_args["options"] = f"-csearch_path={schema}"
    engine = create_engine(
        parsed,
        connect_args=connect_args,
        pool_size=2,
        max_overflow=2,
        pool_pre_ping=True,  # a paused serverless instance can come back holding a dead connection
        pool_recycle=240,
    )
    # One lock per schema: every transaction in this store queues behind the one before it.
    lock_key = zlib.crc32(f"revoke:{schema or 'public'}".encode("utf-8"))

    @event.listens_for(engine, "begin")
    def _on_begin(conn):  # noqa: ANN001
        conn.exec_driver_sql(f"SET LOCAL lock_timeout = '{LOCK_WAIT}'")
        conn.exec_driver_sql(f"SELECT pg_advisory_xact_lock({lock_key})")

    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=True)


def init_schema(engine: Engine) -> None:
    from . import models  # noqa: F401  (register tables)

    # Inside one serialised transaction, so two instances starting together cannot both create the tables.
    with engine.begin() as conn:
        Base.metadata.create_all(conn)
