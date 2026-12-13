"""Delivery receipts anyone can check, in Wellknown's signed task receipt format (v1).

The HMAC receipt from ``delivery.deliver`` proves a delivery to REVOKE itself: only a holder of the
secret can check it. This receipt is for everyone else. Its body says which content REVOKE released,
when, and to whom; the signature is Ed25519 over the hex SHA-256 of the canonical body, exactly as
https://wellknown.network/docs/receipts describes. Anyone can check it against the public key at
``/.well-known/revoke-receipt-keys.json``, and Wellknown's ``/receipts/verify`` checks it against the
key attached to REVOKE's record in its index.

The body is built only from the stored delivery row, and Ed25519 signatures are deterministic, so the
same delivery always yields the same receipt. Nothing extra is stored.

The signing key is derived from ``REVOKE_RECEIPT_SECRET`` unless ``REVOKE_SIGNING_KEY`` sets one. With
neither set, the secret is random per process, so a local run publishes a new key each start; only a
deployment with a fixed secret has a key worth attaching to a public record.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

FORMAT = "wellknown-task-receipt/v1"
CAPABILITY = "revoke.delivery-gate"
KEYS_PATH = "/.well-known/revoke-receipt-keys.json"
WELLKNOWN_VERIFY_URL = "https://wellknown.network/api/v1/receipts/verify"
_DERIVATION_LABEL = b"revoke wellknown task receipt key v1"


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def unb64url(text: str) -> bytes:
    text = str(text or "").strip()
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def canonical(body: dict) -> str:
    """JSON with object keys sorted recursively and no whitespace, as Wellknown specifies."""
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def body_hash(body: dict) -> str:
    return hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()


class ReceiptSigner:
    def __init__(self, seed: bytes, agent_id: str, record_url: str):
        if len(seed) != 32:
            raise ValueError("An Ed25519 seed is 32 bytes.")
        self._key = Ed25519PrivateKey.from_private_bytes(seed)
        self.public_raw = self._key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.key_id = "revoke-" + hashlib.sha256(self.public_raw).hexdigest()[:16]
        self.agent_id = agent_id
        self.record_url = record_url

    @classmethod
    def from_settings(cls, receipt_secret: bytes, signing_key: str | None, agent_id: str, record_url: str) -> "ReceiptSigner":
        if signing_key:
            seed = unb64url(signing_key)
        else:
            seed = hmac.new(receipt_secret, _DERIVATION_LABEL, hashlib.sha256).digest()
        return cls(seed, agent_id, record_url)

    @property
    def public_key(self) -> str:
        return b64url(self.public_raw)

    def public_pem(self) -> str:
        return self._key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        ).decode("ascii")

    def keys_document(self) -> dict:
        return {
            "format": FORMAT,
            "provider": {"agentId": self.agent_id, "record": self.record_url},
            "keys": [{
                "kid": self.key_id,
                "alg": "Ed25519",
                "publicKey": self.public_key,
                "jwk": {"kty": "OKP", "crv": "Ed25519", "x": self.public_key, "kid": self.key_id, "use": "sig", "alg": "EdDSA"},
                "pem": self.public_pem(),
            }],
            "signing": "Ed25519 over the ASCII hex SHA-256 of the canonical body (keys sorted, no whitespace); signature base64url.",
            "verify": {"wellknown": WELLKNOWN_VERIFY_URL, "here": "/api/receipts/verify"},
        }

    def sign(self, body: dict) -> dict:
        digest = body_hash(body)
        signature = self._key.sign(digest.encode("ascii"))
        return {
            "format": FORMAT,
            "body": body,
            "hash": digest,
            "providerSignature": b64url(signature),
            "keyId": self.key_id,
            "publicKey": self.public_key,
            "keysUrl": KEYS_PATH,
        }

    def verify(self, body: dict, signature: str) -> bool:
        return verify_with(self.public_raw, body, signature)


def verify_with(public_raw: bytes, body: dict, signature: str) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(public_raw).verify(unb64url(signature), body_hash(body).encode("ascii"))
        return True
    except (InvalidSignature, ValueError):
        return False


def delivery_body(signer: ReceiptSigner, *, workspace_id: str, delivery_id: str, artifact_id: str, channel: str,
                  recipient_role: str, content_sha256: str, delivered_at: str) -> dict:
    """The receipt body for one delivery. Input and output hashes match: the gate releases content unchanged."""
    return {
        "version": "1",
        "nonce": delivery_id,
        "task": {
            "description": f"Release {artifact_id} to {recipient_role} via {channel} after a full evidence refresh and human approval. Synthetic data.",
            "capability": CAPABILITY,
            "inputHash": f"sha256:{content_sha256}",
            "outputHash": f"sha256:{content_sha256}",
        },
        "requester": {"name": f"workspace:{workspace_id}"},
        "provider": {"agentId": signer.agent_id},
        "timeline": {"requestedAt": delivered_at, "completedAt": delivered_at},
        "outcome": "completed",
    }


def for_delivery(signer: ReceiptSigner, row) -> dict:  # noqa: ANN001 - a storage.models.Delivery
    return signer.sign(delivery_body(
        signer, workspace_id=row.workspace_id, delivery_id=row.delivery_id, artifact_id=row.artifact_id,
        channel=row.channel, recipient_role=row.recipient_role, content_sha256=row.content_sha256,
        delivered_at=row.delivered_at,
    ))
