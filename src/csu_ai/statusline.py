"""The Claude Code status line: `CSU AI GATEWAY · $12.40 left`.

Contract (Claude Code docs, https://code.claude.com/docs/en/statusline): Claude
Code runs the configured command, writes a JSON document to its stdin, and shows
whatever the command prints (ANSI colors allowed). It re-runs the command after
each assistant message and cancels a run that is still going when the next one
starts, so this must be fast and must never hang.

To stay fast:
* The balance is cached in a small file for 60 seconds, including "gateway
  unreachable", so a dead gateway does not cost a timeout on every message.
* The token comes only from the local cache. We never refresh here; the
  apiKeyHelper (`csu-ai token`) does that.
* The network call has a short timeout.

The token is used for one request and never printed or stored.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from csu_ai import gateway
from csu_ai.auth import read_cached_token
from csu_ai.claude_settings import MODE_CSU, detect_mode
from csu_ai.config import Config, balance_cache_file, claude_settings_path

CACHE_SECONDS = 60
# Even a token about to expire is fine for a quick balance check.
STATUS_MARGIN_SECONDS = 30

GREEN = "\033[32m"
YELLOW = "\033[33m"
RESET = "\033[0m"
LABEL = "CSU AI GATEWAY"


def _read_cache(now: float) -> dict | None:
    try:
        data = json.loads(balance_cache_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(data, dict) and now - float(data.get("fetched_at", 0)) < CACHE_SECONDS:
        return data
    return None


def _write_cache(state: str, balance: float | None, now: float) -> None:
    """Atomic write so two overlapping runs never read half a file."""
    path = balance_cache_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="balance.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"fetched_at": now, "state": state, "balance_usd": balance}, handle)
        os.replace(tmp, path)
    except OSError:
        pass  # a status line must not fail because the cache is unwritable


def current_state(cfg: Config, now: float | None = None) -> tuple[str, float | None]:
    """(state, balance) from the cache, or from the gateway when the cache is stale."""
    now = time.time() if now is None else now
    cached = _read_cache(now)
    if cached:
        return str(cached.get("state")), cached.get("balance_usd")

    try:
        info = read_cached_token(cfg, STATUS_MARGIN_SECONDS, now)
    except Exception:  # credential store trouble: show the neutral line
        info = None
    if info is None:
        state, balance = gateway.UNAUTHORIZED, None
    else:
        result = gateway.fetch_budget(cfg.effective_budget_url, info.token)
        state, balance = result.state, result.balance_usd
    _write_cache(state, balance, now)
    return state, balance


def render(state: str, balance: float | None) -> str:
    """One line of text for the status bar."""
    if state == gateway.OK and balance is not None:
        return f"{GREEN}{LABEL} · ${balance:,.2f} left{RESET}"
    if state == gateway.EXHAUSTED:
        return f"{YELLOW}{LABEL} · budget used up{RESET}"
    if state == gateway.NO_ALLOCATION:
        return f"{YELLOW}{LABEL} · no budget assigned{RESET}"
    if state == gateway.UNAUTHORIZED:
        return f"{YELLOW}{LABEL} · run csu-ai login{RESET}"
    if state == gateway.UNREACHABLE:
        return f"{GREEN}{LABEL} · offline{RESET}"
    return f"{GREEN}{LABEL}{RESET}"


def run(cfg: Config, stdin=None, settings_path: Path | None = None) -> str:
    """Produce the status line text. Empty string when CSU is not the active mode."""
    stream = sys.stdin if stdin is None else stdin
    with contextlib.suppress(OSError, ValueError):
        stream.read()  # drain Claude Code's JSON so it never blocks writing to us
    if detect_mode(settings_path or claude_settings_path()) != MODE_CSU:
        return ""
    state, balance = current_state(cfg)
    return render(state, balance)
