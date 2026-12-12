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


KEY_FILE = Path.home() / ".kalshi" / "s33k3r.pem"


def _set_env_lines(updates: dict[str, str | None]) -> None:
    """Add/replace (or remove, when None) lines in the project's .env file."""
    env = config.ROOT / ".env"
    lines = env.read_text().splitlines() if env.exists() else []
    lines = [ln for ln in lines if ln.split("=", 1)[0].strip() not in updates]
    lines += [f"{k}={v}" for k, v in updates.items() if v is not None]
    env.write_text("\n".join(lines) + "\n")
    env.chmod(0o600)
    for k, v in updates.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def save_key(key_id: str, pem: bytes, key_file: Path | None = None) -> Path:
    """Store the private key outside the repo (owner-only permissions) and point .env at it."""
    key_file = key_file or KEY_FILE
    key_file.parent.mkdir(parents=True, exist_ok=True)
    key_file.parent.chmod(0o700)
    key_file.write_bytes(pem)
    key_file.chmod(0o600)
    _set_env_lines({"KALSHI_KEY_ID": key_id, "KALSHI_PRIVATE_KEY_PATH": str(key_file)})
    return key_file


def forget_key(key_file: Path | None = None) -> None:
    """Disconnect: remove the saved key file and the .env lines."""
    key_file = key_file or Path(os.environ.get("KALSHI_PRIVATE_KEY_PATH") or KEY_FILE).expanduser()
    if key_file.exists() and key_file.parent.name == ".kalshi":
        key_file.unlink()
    _set_env_lines({"KALSHI_KEY_ID": None, "KALSHI_PRIVATE_KEY_PATH": None})


def api_path(rel: str) -> str:
    return config.KALSHI_API.rstrip("/") + rel
