"""Public delivery receipts: Wellknown's signed task receipt format (v1), checkable without REVOKE's secret."""
import base64
import dataclasses
import hashlib
import json

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from fastapi.testclient import TestClient

from app.config import WELLKNOWN_AGENT_ID, load_settings
from app.domain import delivery, receipts, scenario
from app.domain.gateway import Gateway
from app.main import create_app

from .conftest import DISCHARGE, WS, Flow


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def independent_check(public_key_b64, body, signature_b64):
    """Wellknown's recipe, written out again here rather than calling the code under test."""
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    try:
        Ed25519PublicKey.from_public_bytes(unb64(public_key_b64)).verify(unb64(signature_b64), digest.encode("ascii"))
        return True
    except InvalidSignature:
        return False


@pytest.fixture()
def released(flow):
    artifact_id = flow.draft(**DISCHARGE)["artifact_id"]
    flow.approve(artifact_id)
    return flow.deliver(artifact_id)


def test_each_delivery_carries_a_wellknown_v1_receipt_anyone_can_check(gw, released):
    signed = released["signed_receipt"]
    body = signed["body"]
    assert signed["format"] == "wellknown-task-receipt/v1"
    assert body["version"] == "1" and body["outcome"] == "completed"
    assert body["nonce"] == released["delivery_id"]
    assert body["provider"] == {"agentId": WELLKNOWN_AGENT_ID}
    assert body["task"]["outputHash"] == f"sha256:{released['content_sha256']}"
    assert body["timeline"]["completedAt"] == released["delivered_at"]
    assert signed["hash"] == hashlib.sha256(receipts.canonical(body).encode()).hexdigest()

    assert independent_check(signed["publicKey"], body, signed["providerSignature"]) is True
    assert signed["publicKey"] == gw.signer.public_key


def test_an_edited_receipt_or_another_key_does_not_verify(gw, released):
    signed = released["signed_receipt"]
    edited = json.loads(json.dumps(signed["body"]))
    edited["task"]["outputHash"] = "sha256:" + "0" * 64
    assert independent_check(signed["publicKey"], edited, signed["providerSignature"]) is False
    assert gw.signer.verify(edited, signed["providerSignature"]) is False

    stranger = receipts.ReceiptSigner(Ed25519PrivateKey.generate().private_bytes_raw(), WELLKNOWN_AGENT_ID, "")
    forged = stranger.sign(signed["body"])
    assert gw.signer.verify(signed["body"], forged["providerSignature"]) is False
    assert gw.signer.verify(signed["body"], "not-base64-at-all!") is False


def test_the_same_delivery_always_yields_the_same_receipt(gw, released):
    with gw.ctx(WS, "receipt-reader") as ctx:
        again = delivery.signed_receipt(ctx, released["delivery_id"])
    assert again == released["signed_receipt"]


def test_the_key_follows_the_secret_unless_one_is_set():
    one = receipts.ReceiptSigner.from_settings(b"secret-a", None, "ag_x", "")
    same = receipts.ReceiptSigner.from_settings(b"secret-a", None, "ag_x", "")
    other = receipts.ReceiptSigner.from_settings(b"secret-b", None, "ag_x", "")
    assert one.public_key == same.public_key != other.public_key

    seed = bytes(range(32))
    explicit = receipts.ReceiptSigner.from_settings(b"secret-a", receipts.b64url(seed), "ag_x", "")
    assert explicit.public_key == receipts.b64url(Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes_raw())


@pytest.fixture()
def site(tmp_path):
    settings = dataclasses.replace(load_settings(), db_path=tmp_path / "site.sqlite", receipt_secret=b"test-secret",
                                   demo_token=None, mcp_token=None)
    with TestClient(create_app(settings)) as client:
        side = Gateway(settings)  # same file, same secret: drives the demo workspace the way an agent would
        yield client, Flow(side, scenario.DEMO_WORKSPACE)
        side.engine.dispose()


def test_the_public_key_and_receipts_are_served_and_checkable_over_http(site):
    client, flow = site
    artifact_id = flow.draft(**DISCHARGE)["artifact_id"]
    flow.approve(artifact_id)
    released = flow.deliver(artifact_id)

    keys = client.get("/.well-known/revoke-receipt-keys.json")
    assert keys.status_code == 200 and keys.headers["access-control-allow-origin"] == "*"
    key = keys.json()["keys"][0]
    runtime = client.get("/api/runtime").json()["receipts"]
    assert key["publicKey"] == runtime["public_key"] and key["kid"] == runtime["key_id"]
    assert key["jwk"] == {"kty": "OKP", "crv": "Ed25519", "x": key["publicKey"], "kid": key["kid"], "use": "sig", "alg": "EdDSA"}

    signed = client.get(f"/api/deliveries/{released['delivery_id']}/signed-receipt").json()
    assert signed == released["signed_receipt"]
    assert independent_check(key["publicKey"], signed["body"], signed["providerSignature"]) is True

    ok = client.post("/api/receipts/verify", json={"body": signed["body"], "providerSignature": signed["providerSignature"]}).json()
    assert ok["signature_valid"] is True and ok["provider_matches"] is True and ok["hash"] == signed["hash"]
    edited = {**signed["body"], "outcome": "failed"}
    bad = client.post("/api/receipts/verify", json={"body": edited, "providerSignature": signed["providerSignature"]}).json()
    assert bad["signature_valid"] is False

    missing = client.get("/api/deliveries/dlv_nope/signed-receipt")
    assert missing.status_code >= 400 and missing.json()["ok"] is False


def test_the_wellknown_ownership_proof_is_served_and_can_be_switched_off(tmp_path):
    base = dataclasses.replace(load_settings(), db_path=tmp_path / "a.sqlite", receipt_secret=b"s", demo_token=None, mcp_token=None)
    with TestClient(create_app(base)) as client:
        proof = client.get("/.well-known/wellknown-verify.txt")
        assert proof.status_code == 200 and proof.text.strip() == base.wellknown_verify
        assert proof.text.startswith("wellknown-verify=")
    off = dataclasses.replace(base, db_path=tmp_path / "b.sqlite", wellknown_verify=None)
    with TestClient(create_app(off)) as client:
        assert client.get("/.well-known/wellknown-verify.txt").status_code == 404


def test_the_catalog_and_server_card_point_registries_at_the_mcp_endpoint(tmp_path):
    settings = dataclasses.replace(load_settings(), db_path=tmp_path / "c.sqlite", receipt_secret=b"s", demo_token=None,
                                   mcp_token=None, hosted=True)
    with TestClient(create_app(settings), base_url="https://revoke.example") as client:
        headers = {"x-forwarded-host": "revoke.example", "x-forwarded-proto": "https"}
        catalog = client.get("/.well-known/ard.json", headers=headers).json()
        entry = catalog["entries"][0]
        assert entry["type"] == "application/mcp-server-card+json"
        assert entry["identifier"] == "urn:air:revoke.example:server:revoke"
        card = client.get("/mcp/server.json", headers=headers).json()
        assert entry["url"] == "https://revoke.example/mcp/server.json"
        assert card["remotes"] == [{"type": "streamable-http", "url": "https://revoke.example/mcp"}]
        assert set(card["tools"]) >= {"revoke_request_delivery", "revoke_validate_artifact"}
        assert client.get("/.well-known/ai-catalog.json", headers=headers).json() == catalog
        assert "Agentmap: https://revoke.example/.well-known/ard.json" in client.get("/robots.txt", headers=headers).text
