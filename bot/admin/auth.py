"""Login for the doctor: one-time links sent by the bot (or the password, bot/admin/password.py), then a session cookie
with a CSRF token.

- Tokens are 256-bit random values; only their SHA-256 is kept (a leaked store does not leak live links).
- A login link works once and expires after 15 minutes.
- Sessions last 12 hours; each has its own CSRF token for forms. Comparisons are constant-time.
Kept in memory: after a restart the doctor logs in again."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

LINK_TTL = timedelta(minutes=15)
SESSION_TTL = timedelta(hours=12)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class Session:
    csrf: str
    expires: datetime
    by_link: bool = False       # logged in with a one-time link, not with the password


class Auth:
    def __init__(self, clock=datetime.now):
        self.clock = clock
        self._links: dict[str, datetime] = {}       # digest -> expiry
        self._sessions: dict[str, Session] = {}     # digest -> session

    # ---- one-time login links ----
    def new_link_token(self) -> str:
        self._prune()
        token = secrets.token_urlsafe(32)
        self._links[_digest(token)] = self.clock() + LINK_TTL
        return token

    def redeem(self, token: str) -> str | None:
        """Exchange a login token for a session id (once). Returns None when unknown, used or expired."""
        self._prune()
        if not token or len(token) > 100:
            return None
        key = _digest(token)
        expiry = self._links.pop(key, None)       # single use: removed whatever happens next
        if expiry is None or expiry < self.clock():
            return None
        return self.open(by_link=True)

    # ---- sessions ----
    def open(self, by_link: bool = False) -> str:
        self._prune()
        sid = secrets.token_urlsafe(32)
        self._sessions[_digest(sid)] = Session(csrf=secrets.token_urlsafe(24), expires=self.clock() + SESSION_TTL, by_link=by_link)
        return sid

    def close_others(self, sid: str | None) -> None:
        """After a new password: every device but this one has to log in again."""
        keep = _digest(sid) if sid else None
        self._sessions = {k: v for k, v in self._sessions.items() if k == keep}

    def session(self, sid: str | None) -> Session | None:
        if not sid or len(sid) > 100:
            return None
        s = self._sessions.get(_digest(sid))
        if s is None or s.expires < self.clock():
            self._sessions.pop(_digest(sid), None)
            return None
        return s

    def check_csrf(self, sid: str | None, token: str | None) -> bool:
        s = self.session(sid)
        return bool(s and token) and hmac.compare_digest(s.csrf, token)

    def logout(self, sid: str | None) -> None:
        if sid:
            self._sessions.pop(_digest(sid), None)

    def _prune(self) -> None:
        now = self.clock()
        self._links = {k: v for k, v in self._links.items() if v >= now}
        self._sessions = {k: v for k, v in self._sessions.items() if v.expires >= now}
