"""Shared fixtures. Every test gets its own SQLite file and a freshly seeded synthetic hospital."""
from __future__ import annotations

import dataclasses
import uuid

import pytest

from app.config import load_settings
from app.domain import artifacts, evidence, scenario
from app.domain.gateway import Gateway

WS = "ws_test"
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
        from app.domain import changes

        with self.gw.ctx(self.ws, "test") as ctx:
            a = changes.get_artifact(ctx, artifact_id)
            return a.evidence_state, a.review_state, a.delivery_state


@pytest.fixture()
def flow(gw):
    return Flow(gw)
