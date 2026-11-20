"""Asking the gateway about the user's budget and which Haiku model to pin.

Contract (docs/allotment/02-gateway.md, "Implementation notes (P1)"):

    GET <gateway>/me/budget      Authorization: Bearer <token>
    200  {"remaining_usd": 12.4, "state": "ok" | "exhausted" | "no_allocation", ...}
         Always 200 for a valid token. Other fields are ignored.
    401  token missing, expired or invalid

    GET <gateway>/v1/models      Authorization: Bearer <token>
    200  {"data": [{"type": "model", "id": "...", ...}, ...]}
         Models the user may call, families ordered opus, sonnet, haiku, each
         family's current model first. Empty without an allocation.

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

_BUDGET_STATES = {OK, EXHAUSTED, NO_ALLOCATION}


@dataclass
class GatewayStatus:
    state: str
    message: str
    balance_usd: float | None = None


def _parse_budget(body: bytes) -> tuple[str | None, float | None]:
    """(state, remaining_usd) from a /me/budget body. Either may be None if absent or wrong."""
    try:
        data = json.loads(body)
    except ValueError:
        return None, None
    if not isinstance(data, dict):
        return None, None
    state = data.get("state")
    value = data.get("remaining_usd")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        value = None
    return (state if isinstance(state, str) else None), (
        float(value) if value is not None else None
    )


def interpret(status_code: int, body: bytes = b"") -> GatewayStatus:
    """Map an HTTP status from /me/budget to a state and a plain-language message."""
    if status_code == 200:
        state, balance = _parse_budget(body)
        if state == OK and balance is not None:
            return GatewayStatus(
                OK, f"The gateway accepts your token. ${balance:,.2f} left.", balance
            )
        if state == OK:
            return GatewayStatus(OK, "The gateway accepts your token. Balance was not reported.")
        if state == EXHAUSTED:
            return GatewayStatus(
                EXHAUSTED, "Your CSU AI budget is used up. Ask your instructor to raise it.", 0.0
            )
        if state == NO_ALLOCATION:
            return GatewayStatus(
                NO_ALLOCATION,
                "No CSU AI budget is assigned to you. Ask your instructor if you expect one.",
            )
        return GatewayStatus(ERROR, "The gateway answered, but not with a budget state.")
    if status_code == 401:
        return GatewayStatus(UNAUTHORIZED, "The gateway rejected your token. Run: csu-ai login")
    if status_code == 404:
        return GatewayStatus(
            NO_ENDPOINT, "The gateway does not offer a balance endpoint yet, so balance is unknown."
        )
    return GatewayStatus(ERROR, f"The gateway answered with HTTP {status_code}.")


def _get_json(url: str, token: str, timeout: float) -> tuple[int, bytes]:
    """GET with the bearer token. Returns (status, body). Raises on network trouble."""
    request = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return response.status, response.read(65536)
    except urllib.error.HTTPError as exc:
        return exc.code, b""


def fetch_budget(url: str, token: str, timeout: float = DEFAULT_TIMEOUT) -> GatewayStatus:
    """Call the balance endpoint. Never raises: failures become a GatewayStatus."""
    try:
        status_code, body = _get_json(url, token, timeout)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return GatewayStatus(UNREACHABLE, "Could not reach the gateway.")
    return interpret(status_code, body)


def pick_haiku(body: bytes) -> str | None:
    """The first model id containing 'haiku' in a /v1/models body. None if there is none."""
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        return None
    for item in data["data"]:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        if isinstance(model_id, str) and "haiku" in model_id.lower():
            return model_id
    return None


def fetch_haiku_model(base_url: str, token: str, timeout: float = 5) -> str | None:
    """The gateway's current Haiku model, or None if the call fails or none is listed.

    Not for the `token` or status line hot paths: call it only from `on` and `status`.
    """
    url = f"{base_url.rstrip('/')}/v1/models"
    try:
        status_code, body = _get_json(url, token, timeout)
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None
    if status_code != 200:
        return None
    return pick_haiku(body)
