"""Asking the gateway "does it accept my token, and how much is left?".

Contract assumed from docs/allotment (the endpoint is not built yet):

    GET <gateway>/me/budget      Authorization: Bearer <token>
    200  {"remaining_usd": 12.40, ...}   other fields are ignored
    401  token missing, expired or invalid
    402  budget used up
    403  valid CSU user with no allocation

If the real response differs, change `_parse_balance` only.
Standard library only, so the status line stays quick to start.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass

OK = "ok"
UNAUTHORIZED = "unauthorized"
EXHAUSTED = "exhausted"
NO_ALLOCATION = "no_allocation"
NO_ENDPOINT = "no_endpoint"
UNREACHABLE = "unreachable"
ERROR = "error"

# Claude Code cancels a status line script when a newer update arrives, so keep it short.
DEFAULT_TIMEOUT = 1.5


@dataclass
class GatewayStatus:
    state: str
    message: str
    balance_usd: float | None = None


def _parse_balance(body: bytes) -> float | None:
    """Pull the remaining balance out of a 200 response. None if it is not there."""
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    value = data.get("remaining_usd")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def interpret(status_code: int, body: bytes = b"") -> GatewayStatus:
    """Map an HTTP status from /me/budget to a state and a plain-language message."""
    if status_code == 200:
        balance = _parse_balance(body)
        if balance is None:
            return GatewayStatus(OK, "The gateway accepts your token. Balance was not reported.")
        return GatewayStatus(OK, f"The gateway accepts your token. ${balance:,.2f} left.", balance)
    if status_code == 401:
        return GatewayStatus(UNAUTHORIZED, "The gateway rejected your token. Run: csu-ai login")
    if status_code == 402:
        return GatewayStatus(
            EXHAUSTED, "Your CSU AI budget is used up. Ask your instructor to raise it.", 0.0
        )
    if status_code == 403:
        return GatewayStatus(
            NO_ALLOCATION,
            "You are signed in, but no CSU AI budget is assigned to you. Ask your instructor.",
        )
    if status_code == 404:
        return GatewayStatus(
            NO_ENDPOINT, "The gateway does not offer a balance endpoint yet, so balance is unknown."
        )
    return GatewayStatus(ERROR, f"The gateway answered with HTTP {status_code}.")


def fetch_budget(url: str, token: str, timeout: float = DEFAULT_TIMEOUT) -> GatewayStatus:
    """Call the balance endpoint. Never raises: failures become a GatewayStatus."""
    request = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return interpret(response.status, response.read(65536))
    except urllib.error.HTTPError as exc:
        return interpret(exc.code)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return GatewayStatus(UNREACHABLE, "Could not reach the gateway.")
