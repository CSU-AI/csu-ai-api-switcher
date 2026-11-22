"""Entra sign-in and token retrieval.

Two paths matter:

* Hot path (`read_cached_token`): Claude Code runs `csu-ai token` every five
  minutes. When the cache already holds a token with enough life left we read
  it from the credential store, check its expiry and return. We do not build an
  MSAL application object, open a connection or touch a browser.
* Slow path (`get_token` on a cache miss): build the MSAL application and
  refresh silently with the stored refresh token. Never interactive.

Interactive sign-in happens only in `login`.

Tokens never go into log messages or exceptions. `TokenInfo` hides its token
from repr() so a stray traceback or debug print cannot leak it.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from csu_ai.config import Config, msal_cache_file
from csu_ai.errors import CsuAiError

# A token must be good for at least this long, so it outlives Claude Code's
# default five-minute cache of the helper's output.
HOT_PATH_MARGIN_SECONDS = 5 * 60

KEYCHAIN_SERVICE = "csu-ai"
KEYCHAIN_ACCOUNT = "msal-cache"
LIBSECRET_SCHEMA = "edu.colostate.csu-ai"

STORE_HELP = (
    "The secure credential store is not available on this machine. "
    "On Linux this needs libsecret and a running keyring. "
    "If you cannot use one, run `csu-ai login --allow-plaintext-cache` to keep the "
    "sign-in in a file readable only by you (less safe)."
)
NETWORK_HELP = "Could not reach Microsoft sign-in. Check your network connection."
NOT_SIGNED_IN = "Not signed in. Run: csu-ai login"

# Seconds MSAL waits on Entra. Without this a dead network would hang `csu-ai token`
# well past the ten seconds after which Claude Code shows a slow-helper warning.
HTTP_TIMEOUT_SECONDS = 5


@dataclass
class TokenInfo:
    """A token plus when it stops working. The token is hidden from repr()."""

    token: str = field(repr=False)
    expires_at: float
    username: str = ""

    def seconds_left(self, now: float | None = None) -> float:
        return self.expires_at - (time.time() if now is None else now)


# --------------------------------------------------------------------------
# Storage
# --------------------------------------------------------------------------


def open_persistence(cfg: Config):
    """Return the msal-extensions persistence object for the sign-in cache.

    Encrypted OS store by default. A plain file only when the student opted in.
    We pick the store ourselves instead of calling build_encrypted_persistence
    so the Keychain and libsecret entries get csu-ai's own names rather than
    the library defaults shared with other tools.
    """
    location = str(msal_cache_file())
    Path(location).parent.mkdir(parents=True, exist_ok=True)

    if cfg.allow_plaintext_cache:
        from msal_extensions import FilePersistence

        if not os.path.exists(location):
            # Create the file private to the user before anything is written.
            fd = os.open(location, os.O_WRONLY | os.O_CREAT, 0o600)
            os.close(fd)
        return FilePersistence(location)

    try:
        if sys.platform.startswith("win"):
            from msal_extensions import FilePersistenceWithDataProtection

            return FilePersistenceWithDataProtection(location)
        if sys.platform == "darwin":
            from msal_extensions import KeychainPersistence

            return KeychainPersistence(
                location, service_name=KEYCHAIN_SERVICE, account_name=KEYCHAIN_ACCOUNT
            )
        from msal_extensions import LibsecretPersistence

        return LibsecretPersistence(
            location, schema_name=LIBSECRET_SCHEMA, attributes={"app": "csu-ai"}
        )
    except Exception as exc:  # gi missing, no keyring, unsupported platform
        raise CsuAiError(STORE_HELP) from exc


def _is_network_error(exc: BaseException) -> bool:
    import requests

    return isinstance(exc, (requests.exceptions.RequestException, ConnectionError, TimeoutError))


@contextlib.contextmanager
def store_errors() -> Iterator[None]:
    """Turn network and credential-store failures into plain messages.

    MSAL reads and writes the store lazily inside its own calls, so one wrapper
    covers both. Network errors are told apart first (they are OSErrors too).
    The store layers raise OSError subclasses: PersistenceError, KeychainError.
    """
    try:
        yield
    except CsuAiError:
        raise
    except Exception as exc:
        if _is_network_error(exc):
            raise CsuAiError(NETWORK_HELP) from exc
        if isinstance(exc, OSError):
            raise CsuAiError(STORE_HELP) from exc
        raise


def _load_cache_dict(cfg: Config) -> dict:
    """Read and parse the stored MSAL cache. Empty dict if nothing is stored."""
    from msal_extensions.persistence import PersistenceNotFound

    persistence = open_persistence(cfg)
    try:
        text = persistence.load()
    except PersistenceNotFound:
        return {}
    except Exception as exc:  # PersistenceError, KeychainError, keyring daemon errors
        raise CsuAiError(STORE_HELP) from exc
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


# --------------------------------------------------------------------------
# Hot path: read a still-valid token straight from the cache
# --------------------------------------------------------------------------


def _jwt_expiry(jwt: str) -> float | None:
    """Read `exp` from a JWT payload. No signature check: this is only a freshness test."""
    try:
        payload = jwt.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return float(json.loads(base64.urlsafe_b64decode(payload))["exp"])
    except (IndexError, KeyError, ValueError, TypeError):
        return None


def _matches_app(entry: dict, cfg: Config) -> bool:
    realm = str(entry.get("realm", "")).lower()
    return entry.get("client_id") == cfg.client_id and realm == cfg.tenant_id.lower()


def _username(cache: dict) -> str:
    for account in (cache.get("Account") or {}).values():
        if isinstance(account, dict) and account.get("username"):
            return str(account["username"])
    return ""


def find_cached_token(cache: dict, cfg: Config, now: float, margin: float) -> TokenInfo | None:
    """Pick the longest-lived cached token of the configured type that has `margin` seconds left."""
    best: TokenInfo | None = None
    username = _username(cache)

    if cfg.token_type == "id":
        for entry in (cache.get("IdToken") or {}).values():
            if not isinstance(entry, dict) or not _matches_app(entry, cfg):
                continue
            secret = entry.get("secret", "")
            exp = _jwt_expiry(secret)
            if exp and exp - now > margin and (best is None or exp > best.expires_at):
                best = TokenInfo(secret, exp, username)
        return best

    wanted = {s.lower() for s in cfg.scopes}
    for entry in (cache.get("AccessToken") or {}).values():
        if not isinstance(entry, dict) or not _matches_app(entry, cfg):
            continue
        if not wanted <= set(str(entry.get("target", "")).lower().split()):
            continue
        try:
            exp = float(entry["expires_on"])
        except (KeyError, ValueError, TypeError):
            continue
        if exp - now > margin and (best is None or exp > best.expires_at):
            best = TokenInfo(entry["secret"], exp, username)
    return best


def read_cached_token(
    cfg: Config, margin: float = HOT_PATH_MARGIN_SECONDS, now: float | None = None
) -> TokenInfo | None:
    """Return a cached token with at least `margin` seconds left, or None. No network."""
    now = time.time() if now is None else now
    return find_cached_token(_load_cache_dict(cfg), cfg, now, margin)


# --------------------------------------------------------------------------
# Slow path: MSAL
# --------------------------------------------------------------------------


def _build_app(cfg: Config):
    """Create the MSAL public client backed by the persistent cache."""
    import msal
    from msal_extensions import PersistedTokenCache

    cache = PersistedTokenCache(open_persistence(cfg))
    return msal.PublicClientApplication(
        cfg.client_id,
        authority=cfg.authority,
        token_cache=cache,
        timeout=HTTP_TIMEOUT_SECONDS,
    )


# MSAL adds openid, profile and offline_access only when the caller passes at
# least one scope; with no scopes, interactive sign-in requests bare `openid`
# and Entra issues no refresh token, so ID-token mode would expire hourly.
# User.Read is in every new app registration and needs no admin consent.
ID_MODE_DEFAULT_SCOPES = ("User.Read",)


def _request_scopes(cfg: Config) -> list[str]:
    if cfg.scopes:
        return list(cfg.scopes)
    return list(ID_MODE_DEFAULT_SCOPES) if cfg.token_type == "id" else []


def _is_signed_in_account(account: dict, claims: dict) -> bool:
    # Match on the account in this tenant, not home_account_id: for a B2B
    # guest, home_account_id names the home tenant and never matches tid.
    return (
        str(account.get("local_account_id", "")).lower() == str(claims["oid"]).lower()
        and str(account.get("realm", "")).lower() == str(claims["tid"]).lower()
    )


def _keep_only_signed_in_account(app, result: dict) -> None:
    """After a sign-in, drop other accounts so refresh cannot fall back to them."""
    claims = result.get("id_token_claims") or {}
    if not isinstance(claims, dict) or not claims.get("oid") or not claims.get("tid"):
        return
    accounts = app.get_accounts()
    if not any(_is_signed_in_account(a, claims) for a in accounts):
        return  # never remove the account that just signed in
    for account in accounts:
        if not _is_signed_in_account(account, claims):
            app.remove_account(account)


def _error_text(result: dict) -> str:
    """A safe, short description of an MSAL error result (no tokens in these fields)."""
    code = str(result.get("error", "unknown_error"))
    desc = str(result.get("error_description", "")).strip().splitlines()
    return f"{code}: {desc[0][:200]}" if desc else code


def _info_from_result(result: dict, cfg: Config, now: float) -> TokenInfo:
    username = ""
    claims = result.get("id_token_claims") or {}
    if isinstance(claims, dict):
        username = str(claims.get("preferred_username", ""))
    if cfg.token_type == "id":
        token = result.get("id_token")
        expires_at = _jwt_expiry(token) if token else None
        if not token or not expires_at:
            raise CsuAiError("Entra did not return an ID token. Check the app registration.")
        return TokenInfo(token, expires_at, username)
    token = result.get("access_token")
    if not token:
        raise CsuAiError("Entra did not return an access token. Check scopes in the config.")
    expires_at = now + float(result.get("expires_in", 0))
    return TokenInfo(token, expires_at, username)


def get_token(cfg: Config, margin: float = HOT_PATH_MARGIN_SECONDS) -> TokenInfo:
    """Return a usable token: from the cache if fresh, else refreshed silently.

    Never opens a browser. If the stored sign-in cannot be refreshed, tells the
    student to run `csu-ai login`.
    """
    cfg.require_real_values("tenant_id", "client_id")
    now = time.time()
    cached = read_cached_token(cfg, margin, now)
    if cached:
        return cached

    with store_errors():
        app = _build_app(cfg)
        accounts = app.get_accounts()
        if not accounts:
            raise CsuAiError(NOT_SIGNED_IN)
        # acquire_token_silent returns None on any error; the _with_error form
        # keeps the AADSTS code (Conditional Access, consent) for the message.
        result = app.acquire_token_silent_with_error(
            _request_scopes(cfg), account=accounts[0], force_refresh=True
        )
    if not result or "error" in result:
        detail = f" ({_error_text(result)})" if result else ""
        raise CsuAiError(f"Sign-in expired{detail}. Run: csu-ai login")
    return _info_from_result(result, cfg, time.time())


def login(cfg: Config, device_code: bool = False) -> TokenInfo:
    """Interactive sign-in. Browser (auth code + PKCE) by default, device code on request."""
    import msal

    cfg.require_real_values("tenant_id", "client_id")
    with store_errors():
        app = _build_app(cfg)
        if device_code:
            flow = app.initiate_device_flow(scopes=_request_scopes(cfg))
            if "user_code" not in flow:
                raise CsuAiError(f"Could not start device sign-in ({_error_text(flow)}).")
            print(flow["message"], flush=True)
            result = app.acquire_token_by_device_flow(flow)
        else:
            result = app.acquire_token_interactive(
                _request_scopes(cfg), prompt=msal.Prompt.SELECT_ACCOUNT
            )
        if result and "error" not in result:
            _keep_only_signed_in_account(app, result)
    if not result or "error" in result:
        raise CsuAiError(f"Sign-in failed ({_error_text(result or {})}).")
    return _info_from_result(result, cfg, time.time())


def logout(cfg: Config) -> int:
    """Remove every account for this app from the cache. Returns how many were removed."""
    cfg.require_real_values("tenant_id", "client_id")
    with store_errors():
        app = _build_app(cfg)
        accounts = app.get_accounts()
        for account in accounts:
            app.remove_account(account)
    return len(accounts)
