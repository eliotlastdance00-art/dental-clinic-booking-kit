"""Is the program there? For the container's health check: python -m bot.alive (exit code 0 or 1).

Asks the running program at /health. "degraded" counts as alive: when Telegram cannot be reached or a copy is late, the
website, the chat and the admin panel still work, and those problems are in the health report. Only the standard library,
because it is started every half minute."""
from __future__ import annotations

import http.client
import json
import os
import sys


def alive(port: int) -> bool:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", "/health")
        return json.loads(conn.getresponse().read())["status"] in ("ok", "degraded")
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        return False
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(0 if alive(int(os.getenv("WEB_PORT", "").strip() or 8080)) else 1)
