"""One exception type for problems we want to show the student as plain text."""

# Stable codes for `--json` output. docs/cli-json-contract.md lists them; add
# a code there before using it here.
NOT_SIGNED_IN = "not_signed_in"
NOT_CONFIGURED = "not_configured"
GATEWAY_UNREACHABLE = "gateway_unreachable"
TRANSIENT_PATH = "transient_path"
SETTINGS_CONFLICT = "settings_conflict"
LOGIN_CANCELLED = "login_cancelled"
LOGIN_FAILED = "login_failed"
KEYCHAIN_UNAVAILABLE = "keychain_unavailable"
DESKTOP_FORMAT_UNKNOWN = "desktop_format_unknown"
DESKTOP_RUNNING = "desktop_running"
DESKTOP_NOT_INSTALLED = "desktop_not_installed"
INTERNAL = "internal"


class CsuAiError(Exception):
    """An expected failure. The message is printed to stderr as-is.

    Messages must never contain tokens. Build them from fixed text, file paths
    and error codes only. `code` is one of the stable strings above.
    """

    def __init__(self, message: str, code: str = INTERNAL):
        super().__init__(message)
        self.code = code

    @property
    def message(self) -> str:
        return str(self)
