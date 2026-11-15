"""Canonical JSON, digests and signatures.

PROTOTYPE NOTE: signatures here are HMAC-SHA256 with a shared secret. That is a
stand-in so the prototype runs on the standard library alone. Production
schemes use asymmetric keys: Visa's Trusted Agent Protocol uses HTTP Message
Signatures, and AP2 mandates are signed verifiable credentials. Swap `sign` and
`verify` for an asymmetric implementation before any real use.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any


def canonical(obj: Any) -> bytes:
    """Stable byte representation so the same content always signs the same."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def digest(obj: Any) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()


def sign(obj: Any, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), canonical(obj), hashlib.sha256).hexdigest()


def verify(obj: Any, secret: str, signature: str) -> bool:
    return hmac.compare_digest(sign(obj, secret), signature or "")
