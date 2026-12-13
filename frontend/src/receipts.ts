/**
 * Checks a REVOKE receipt without trusting REVOKE's answer: the browser recomputes the hash and checks the
 * Ed25519 signature itself, against the key published at /.well-known/revoke-receipt-keys.json.
 * The second check asks Wellknown, which verifies against the key attached to REVOKE's record in its index.
 */
import type { SignedReceipt } from "./api";

/** JSON with object keys sorted recursively and no whitespace: Wellknown's canonical form. */
export function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record).sort().map((key) => `${JSON.stringify(key)}:${canonical(record[key])}`).join(",")}}`;
  }
  return JSON.stringify(value);
}

function fromBase64url(text: string): Uint8Array<ArrayBuffer> {
  const b64 = text.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (text.length % 4)) % 4);
  const bytes = atob(b64);
  const out = new Uint8Array(bytes.length);
  for (let i = 0; i < bytes.length; i++) out[i] = bytes.charCodeAt(i);
  return out;
}

async function sha256Hex(text: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

export interface LocalCheck { valid: boolean; keyId: string | null; hash: string; note?: string }

export async function checkInBrowser(receipt: SignedReceipt): Promise<LocalCheck> {
  const hash = await sha256Hex(canonical(receipt.body));
  const published = await fetch(receipt.keysUrl, { cache: "no-store" }).then((r) => r.json() as Promise<{ keys: { kid: string; publicKey: string }[] }>);
  const key = published.keys.find((k) => k.kid === receipt.keyId);
  if (!key) return { valid: false, keyId: null, hash, note: "The receipt names a key this site no longer publishes." };
  let publicKey: CryptoKey;
  try {
    publicKey = await crypto.subtle.importKey("raw", fromBase64url(key.publicKey), { name: "Ed25519" }, false, ["verify"]);
  } catch {
    return { valid: false, keyId: key.kid, hash, note: "This browser cannot check Ed25519 signatures." };
  }
  const valid = await crypto.subtle.verify({ name: "Ed25519" }, publicKey, fromBase64url(receipt.providerSignature), new TextEncoder().encode(hash));
  return { valid, keyId: key.kid, hash };
}

export interface WellknownCheck { verified: boolean; sameHash: boolean; keysOnRecord: number; detail: string }

/** Wellknown answers with its own hash of the body and whether a key on REVOKE's record signed it. */
export async function checkOnWellknown(receipt: SignedReceipt, url: string): Promise<WellknownCheck> {
  const response = await fetch(url, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ body: receipt.body, providerSignature: receipt.providerSignature }),
  });
  const parsed = (await response.json().catch(() => null)) as { hash?: string; provider?: { verified?: boolean; keysOnRecord?: number }; error?: { message?: string } } | null;
  if (!response.ok || !parsed) throw new Error(parsed?.error?.message ?? `Wellknown answered ${response.status}.`);
  const verified = parsed.provider?.verified === true;
  const keysOnRecord = parsed.provider?.keysOnRecord ?? 0;
  const sameHash = parsed.hash === receipt.hash;
  const detail = verified
    ? "verified against REVOKE's record"
    : keysOnRecord === 0
      ? `${sameHash ? "same hash" : "different hash"}, no key on REVOKE's record yet`
      : "the signature does not match the key on record";
  return { verified, sameHash, keysOnRecord, detail };
}
