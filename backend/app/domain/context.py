"""Per-operation context: one transaction, one workspace, one source adapter, one trace id."""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from ..adapters.base import SourceAdapter
from ..storage.models import AuditEvent, Workspace
from .errors import DomainError

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,63}$")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def new_trace_id() -> str:
    return str(uuid.uuid4())


def check_id(value: object, field_name: str) -> str:
    """Identifiers are opaque but bounded; reject anything that is not a plain token."""
    if not isinstance(value, str) or not _ID_RE.match(value):
        raise DomainError("INVALID_INPUT", f"{field_name} must be 1-64 characters of [A-Za-z0-9._-].", detail={"field": field_name})
    return value


@dataclass
class Ctx:
    s: Session
    workspace: Workspace
    adapter: SourceAdapter
    trace_id: str
    actor: str
    receipt_secret: bytes = b""
    # Signs the public receipts (domain.receipts.ReceiptSigner). None in contexts that never deliver.
    signer: object | None = None
    # Re-entrancy guard for query re-evaluation: (resource_type, patient_id) pairs in progress.
    requery_guard: set = field(default_factory=set)

    @property
    def ws(self) -> str:
        return self.workspace.id

    @property
    def tenant(self) -> str:
        return self.workspace.tenant_key

    def audit(self, event_type: str, object_ref: str | None = None, **meta: object) -> None:
        self.s.add(
            AuditEvent(
                workspace_id=self.ws,
                trace_id=self.trace_id,
                event_type=event_type,
                object_ref=object_ref,
                actor_id=self.actor,
                timestamp=now_iso(),
                meta=meta,
            )
        )
