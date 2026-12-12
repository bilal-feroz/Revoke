"""Shared fixtures. Every test gets its own SQLite file and a freshly seeded synthetic hospital.

Set REVOKE_TEST_DATABASE_URL to a Postgres you can throw away and the same tests run there instead:
each SQLite file a test would have opened becomes its own schema, dropped when the test ends.
"""
from __future__ import annotations

import dataclasses
import hashlib
import os
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from app.config import load_settings
from app.domain import artifacts, changes, delivery, evidence, reviews, scenario, validation
from app.domain.errors import DomainError
from app.domain import gateway as gateway_module
from app.domain.gateway import Gateway
from app.storage import db

WS = "ws_test"
TEST_DATABASE_URL = os.environ.get("REVOKE_TEST_DATABASE_URL")


@pytest.fixture(autouse=True)
def _postgres_when_asked(monkeypatch):
    if not TEST_DATABASE_URL:
        yield
        return
    admin = create_engine(make_url(TEST_DATABASE_URL).set(drivername="postgresql+psycopg"), isolation_level="AUTOCOMMIT")
    opened: list = []
    schemas: set[str] = set()

    def engine_for(target, **_):
        schema = "t_" + hashlib.sha1(str(target).encode("utf-8")).hexdigest()[:20]
        with admin.connect() as conn:
            conn.exec_driver_sql(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        schemas.add(schema)
        engine = db.make_engine(TEST_DATABASE_URL, schema=schema)
        opened.append(engine)
        return engine

    monkeypatch.setattr(gateway_module, "make_engine", engine_for)
    yield
    for engine in opened:
        engine.dispose()
    with admin.connect() as conn:
        for schema in schemas:
            conn.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    admin.dispose()
PATIENT = "SYN-104"
ENCOUNTER = "ENC-9001"


@pytest.fixture()
def gw(tmp_path):
    settings = dataclasses.replace(load_settings(), db_path=tmp_path / "revoke.sqlite", receipt_secret=b"test-secret")
    gateway = Gateway(settings)
    scenario.ensure_workspace(gateway, WS)
    yield gateway
    gateway.engine.dispose()


class Flow:
    """Small helper that drives the domain services the way an agent host would."""

    def __init__(self, gw: Gateway, ws: str = WS):
        self.gw, self.ws = gw, ws

    def draft(self, reads=(), searches=(), upstream=(), *, patient=PATIENT, encounter=ENCOUNTER,
              agent="agent-a", kind="documentation_draft", prior=None, text=None, declared=None):
        with self.gw.ctx(self.ws, agent) as ctx:
            run = evidence.begin_run(ctx, patient, encounter, agent, "test-purpose", "fixture")
        for rtype, rid in reads:
            with self.gw.ctx(self.ws, agent) as ctx:
                evidence.read_evidence(ctx, run["run_id"], rtype, rid)
        for rtype, params in searches:
            with self.gw.ctx(self.ws, agent) as ctx:
                evidence.search_evidence(ctx, run["run_id"], rtype, params)
        for artifact_id in upstream:
            with self.gw.ctx(self.ws, agent) as ctx:
                evidence.read_artifact(ctx, run["run_id"], artifact_id)
        with self.gw.ctx(self.ws, agent) as ctx:
            return artifacts.register_artifact(
                ctx, run["run_id"], kind, text or f"draft {uuid.uuid4().hex}", f"idem-{uuid.uuid4().hex}",
                declared_evidence_ids=declared, prior_artifact_id=prior,
            )

    def change(self, event_key, notify=True):
        return scenario.apply_source_event(self.gw, self.ws, event_key, notify=notify)

    def state(self, artifact_id):
        with self.gw.ctx(self.ws, "test") as ctx:
            a = changes.get_artifact(ctx, artifact_id)
            return a.evidence_state, a.review_state, a.delivery_state

    def approve(self, artifact_id, reviewer="dr-test"):
        with self.gw.ctx(self.ws, reviewer) as ctx:
            review_id = reviews.get_or_create_review(ctx, changes.get_artifact(ctx, artifact_id)).review_id
        with self.gw.ctx(self.ws, reviewer) as ctx:
            return reviews.decide(ctx, review_id, "approve", reviewer)

    def validate(self, artifact_id, use="export", **kwargs):
        with self.gw.ctx(self.ws, "test-host") as ctx:
            return validation.validate_artifact(ctx, artifact_id, use, **kwargs)

    def deliver(self, artifact_id):
        with self.gw.ctx(self.ws, "test-host") as ctx:
            return delivery.deliver(ctx, artifact_id)

    def denied(self, artifact_id):
        """Attempt a delivery that must be refused; returns the gate's reason codes."""
        with pytest.raises(DomainError) as refusal:
            self.deliver(artifact_id)
        assert refusal.value.code == "DELIVERY_DENIED"
        return refusal.value.detail["validation"]["reason_codes"]

    def fault(self, fault_key, enabled=True):
        return scenario.set_fault(self.gw, self.ws, fault_key, enabled)

    def rows(self, model, **filters):
        """Detached copies of rows, for assertions."""
        from sqlalchemy import select

        with self.gw.ctx(self.ws, "test") as ctx:
            stmt = select(model).where(model.workspace_id == self.ws)
            for column, value in filters.items():
                stmt = stmt.where(getattr(model, column) == value)
            found = ctx.s.scalars(stmt).all()
            return [{c.name: getattr(row, c.name) for c in model.__table__.columns} for row in found]


@pytest.fixture()
def flow(gw):
    return Flow(gw)


DISCHARGE = dict(
    reads=[("Observation", "OBS-17"), ("Observation", "OBS-18"), ("DiagnosticReport", "DR-5")],
    searches=[("AllergyIntolerance", {})],
)


@pytest.fixture()
def trio(flow):
    """The flagship setup: a discharge draft, a handover built on it, and an unrelated hematology note."""
    a = flow.draft(**DISCHARGE, agent="discharge-agent")["artifact_id"]
    b = flow.draft(reads=[("Observation", "OBS-17")], upstream=[a], agent="handover-agent")["artifact_id"]
    c = flow.draft(reads=[("Observation", "OBS-30")], agent="hematology-agent")["artifact_id"]
    return a, b, c
