// Types for docs/cli-json-contract.md. Keep in sync with that file.

export type ErrorCode =
  | "not_signed_in"
  | "not_configured"
  | "gateway_unreachable"
  | "transient_path"
  | "settings_conflict"
  | "login_cancelled"
  | "login_failed"
  | "keychain_unavailable"
  | "internal"
  | (string & {});

export interface CliError {
  code: ErrorCode;
  message: string;
}

export type Envelope<T> = { ok: true; data: T } | { ok: false; error: CliError };

export type Mode = "csu" | "personal" | "mixed";

export type GatewayState =
  | "ok"
  | "exhausted"
  | "no_allocation"
  | "no_endpoint"
  | "unauthorized"
  | "unreachable"
  | "error";

export interface Gateway {
  configured: boolean;
  state: GatewayState;
  message: string;
  balance_text: string | null;
}

export interface Status {
  mode: Mode;
  settings_path: string;
  signed_in: boolean;
  username: string | null;
  token_minutes_left: number | null;
  gateway: Gateway | null;
  haiku_pin: string | null;
  conflicts: string[];
  helper_path: string | null;
  version: string;
}

export interface Switched {
  mode: "csu" | "personal";
  changed: boolean;
  settings_path: string;
  backup: string | null;
  notes: string[];
  restart_needed: boolean;
}

export interface SignedOut {
  signed_out: boolean;
}

export interface PrepareUninstall {
  mode: "personal";
  changed: boolean;
  notes: string[];
}

export interface DesktopProfile {
  path: string;
  profile: Record<string, unknown>;
  steps: string[];
  docs_url: string;
  desktop_installed: boolean | null;
}

export type LoginEvent =
  | { event: "started"; method: "browser" | "device_code" }
  | { event: "device_code"; user_code: string; verification_uri: string; message: string }
  | { event: "done"; ok: true; username: string }
  | { event: "done"; ok: false; error: CliError };

/** Friendly UI text for error codes. Falls back to the CLI's own message. */
export function errorText(err: CliError): string {
  switch (err.code) {
    case "transient_path":
      return "CSU AI is running from a temporary location. Move CSU AI to your Applications folder (or install it), open it from there, and try again.";
    case "not_configured":
      return "This copy of CSU AI is missing CSU's gateway settings, so it can't create a profile or sign in yet. Contact CSU support for an updated version.";
    case "keychain_unavailable":
      return "Your computer's password store is not available, so sign-in cannot be saved.";
    case "gateway_unreachable":
      return "Cannot reach the CSU AI gateway. Check your internet connection.";
    default:
      return err.message || err.code;
  }
}
