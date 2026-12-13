"""Composition root shared by the MCP server, the REST API, the agent driver and the benchmarks.

There is exactly one implementation of every rule. MCP and REST are two
doorways into the same functions.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy.engine import Engine

from ..adapters.base import SourceStats
from ..adapters.synthetic import SyntheticHospital
from ..config import Settings
from ..storage.db import init_schema, make_engine, make_session_factory
from ..storage.models import AuditEvent, Workspace
from .context import Ctx, new_trace_id, now_iso
from .errors import DomainError
from .receipts import ReceiptSigner


class Gateway:
    def __init__(self, settings: Settings, *, db_path: Path | None = None, engine: Engine | None = None):
        """An explicit ``db_path`` always means a private SQLite file (the benchmark suite relies on that)."""
        self.settings = settings
        self.engine = engine or make_engine(db_path or settings.database_url or settings.db_path)
        # True when other server instances may be reading and writing the same store.
        self.shared_store = self.engine.dialect.name == "postgresql"
        self.signer = ReceiptSigner.from_settings(
            settings.receipt_secret, settings.signing_key, settings.wellknown_agent_id, settings.wellknown_record_url
        )
        init_schema(self.engine)
        self.Session = make_session_factory(self.engine)
        self._stats: dict[str, SourceStats] = {}

    def stats(self, workspace_id: str) -> SourceStats:
        return self._stats.setdefault(workspace_id, SourceStats())

    def reset_stats(self, workspace_id: str) -> None:
        self._stats[workspace_id] = SourceStats()

    def hospital(self, session, workspace_id: str) -> SyntheticHospital:  # noqa: ANN001
        return SyntheticHospital(session, workspace_id, self.settings.fixtures_dir, self.stats(workspace_id))

    @contextmanager
    def ctx(self, workspace_id: str, actor: str, trace_id: str | None = None) -> Iterator[Ctx]:
        """One transaction. Commits on success and on refusals that carry real findings."""
        trace_id = trace_id or new_trace_id()
        session = self.Session()
        try:
            workspace = session.get(Workspace, workspace_id) if isinstance(workspace_id, str) else None
            if workspace is None:
                raise DomainError("WORKSPACE_NOT_FOUND")
            yield Ctx(
                s=session,
                workspace=workspace,
                adapter=self.hospital(session, workspace.id),
                trace_id=trace_id,
                actor=actor,
                receipt_secret=self.settings.receipt_secret,
                signer=self.signer,
            )
            session.commit()
        except DomainError as exc:
            if exc.persist:
                session.commit()
            else:
                session.rollback()
                self._record_refusal(workspace_id, actor, trace_id, exc)
            raise
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _record_refusal(self, workspace_id: str, actor: str, trace_id: str, exc: DomainError) -> None:
        """Refusals roll back their transaction; keep a trace of them anyway."""
        if exc.code == "WORKSPACE_NOT_FOUND" or not isinstance(workspace_id, str):
            return
        session = self.Session()
        try:
            session.add(
                AuditEvent(
                    workspace_id=workspace_id[:64], trace_id=trace_id, event_type="REQUEST_REFUSED",
                    object_ref=None, actor_id=actor[:64], timestamp=now_iso(), meta={"code": exc.code},
                )
            )
            session.commit()
        except Exception:
            session.rollback()
        finally:
            session.close()
