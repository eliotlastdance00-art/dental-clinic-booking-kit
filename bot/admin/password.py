"""The doctor's password for the admin panel, the provider's one-time link to set it, and the limit on wrong tries.

- The password is kept as a salted scrypt hash in its own file (0600), never in the settings or their versions.
- The link works once and for a day. It is made by `python -m bot password-link`, so also while the panel is running;
  only the SHA-256 of its token is stored."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

from ..files import write_json

log = logging.getLogger("dental-bot")
PASSWORD_MIN, PASSWORD_MAX = 15, 200          # 15: NIST SP 800-63B-4 for a password without a second factor
DIFFERENT = 6                                 # characters; "aaaaaaaaaaaaaaa" is long but easy to guess
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 3, "maxmem": 64 * 1024 * 1024}      # OWASP password storage cheat sheet
LINK_TTL = timedelta(hours=24)
PASSWORD_FILE, LINK_FILE = "admin_password.json", "password_link.json"      # in the data folder
TRIES, BLOCK_SECONDS = 5, 15 * 60


class PasswordError(ValueError):
    """The new password is not accepted; the text is the key of the message ("err_" + key)."""


def _hash(password: str, salt: bytes) -> str:
    # NFKC: keyboards write letters such as "ý" in more than one way
    return hashlib.scrypt(unicodedata.normalize("NFKC", password).encode(), salt=salt, **SCRYPT).hex()


def _read(path: Path) -> dict:
    """The file's content, or nothing: a missing, damaged or unreadable file must let nobody in."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        log.error("Cannot read %s (%s)", path.name, type(e).__name__)
        return {}


class Password:
    """set() and check() are slow on purpose: call them in a worker thread."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def exists(self) -> bool:
        return self.path.exists()

    def set(self, password: str) -> None:
        if len(password) < PASSWORD_MIN:
            raise PasswordError("pw_short")
        if len(password) > PASSWORD_MAX:
            raise PasswordError("pw_long")
        if password.isdigit() or len(set(password.lower())) < DIFFERENT:
            raise PasswordError("pw_weak")
        salt = secrets.token_bytes(16)
        write_json(self.path, {"salt": salt.hex(), "hash": _hash(password, salt)})

    def check(self, password: str) -> bool:
        data = _read(self.path)
        if not password or len(password) > PASSWORD_MAX or not data.get("salt") or not data.get("hash"):
            return False
        return hmac.compare_digest(_hash(password, bytes.fromhex(data["salt"])), data["hash"])


class LoginLink:
    def __init__(self, path: Path, clock=datetime.now):
        self.path, self.clock = Path(path), clock

    def create(self) -> str:
        """A new token; an older link stops working."""
        token = secrets.token_urlsafe(32)
        write_json(self.path, {"token": hashlib.sha256(token.encode()).hexdigest(), "until": (self.clock() + LINK_TTL).isoformat()})
        return token

    def valid(self, token: str) -> bool:
        data = _read(self.path)
        if not token or not data.get("token") or datetime.fromisoformat(data["until"]) < self.clock():
            return False
        return hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), data["token"])

    def use(self, token: str) -> bool:
        if not self.valid(token):
            return False
        self.path.unlink(missing_ok=True)
        return True


class TryLimit:
    """Five wrong tries from one address block it for 15 minutes. Kept in memory."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._wrong: dict[str, list[float]] = {}

    @staticmethod
    def _key(address: str) -> str:
        """One home or office has a whole /64 of IPv6 addresses, so it counts as one."""
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            return address
        return str(ipaddress.ip_network((ip, 64), strict=False)) if ip.version == 6 else address

    def blocked(self, address: str) -> bool:
        since = self.clock() - BLOCK_SECONDS
        self._wrong = {a: kept for a, times in self._wrong.items() if (kept := [t for t in times if t > since])}
        return len(self._wrong.get(self._key(address), [])) >= TRIES

    def wrong(self, address: str) -> None:
        self._wrong.setdefault(self._key(address), []).append(self.clock())

    def clear(self, address: str) -> None:
        self._wrong.pop(self._key(address), None)
