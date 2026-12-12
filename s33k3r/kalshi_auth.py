"""Signed Kalshi API requests (read-only use in this bot).

Put these in .env on your laptop (never in GitHub):
    KALSHI_KEY_ID=your-key-id
    KALSHI_PRIVATE_KEY_PATH=/home/you/.kalshi/s33k3r.pem

Each request carries KALSHI-ACCESS-KEY, KALSHI-ACCESS-TIMESTAMP (ms) and
KALSHI-ACCESS-SIGNATURE: base64 of a signature over timestamp + METHOD + path
(path without the query string). RSA keys sign with RSA-PSS/SHA-256 (salt = 32);
Ed25519 keys sign directly.
"""
from __future__ import annotations

import base64
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import config


class KalshiAuth:
    def __init__(self, key_id: str, pem: bytes) -> None:
        from cryptography.hazmat.primitives import serialization
        self.key_id = key_id
        self.key = serialization.load_pem_private_key(pem, password=None)

    @classmethod
    def from_env(cls) -> "KalshiAuth | None":
        key_id = os.environ.get("KALSHI_KEY_ID", "").strip()
        path = os.environ.get("KALSHI_PRIVATE_KEY_PATH", "").strip()
        if not key_id or not path:
            return None
        p = Path(path).expanduser()
        if not p.exists():
            raise FileNotFoundError(f"KALSHI_PRIVATE_KEY_PATH points to {p}, which doesn't exist")
        return cls(key_id, p.read_bytes())

    def sign(self, text: str) -> str:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ed25519, padding
        if isinstance(self.key, ed25519.Ed25519PrivateKey):
            sig = self.key.sign(text.encode())
        else:
            sig = self.key.sign(text.encode(),
                                padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32),
                                hashes.SHA256())
        return base64.b64encode(sig).decode()

    def headers(self, method: str, url: str, now_ms: int | None = None) -> dict:
        ts = str(now_ms if now_ms is not None else int(time.time() * 1000))
        path = urlsplit(url).path                       # signed path never includes the query
        return {"KALSHI-ACCESS-KEY": self.key_id, "KALSHI-ACCESS-TIMESTAMP": ts,
                "KALSHI-ACCESS-SIGNATURE": self.sign(ts + method.upper() + path)}


def api_path(rel: str) -> str:
    return config.KALSHI_API.rstrip("/") + rel
