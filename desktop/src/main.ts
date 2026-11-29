import { invoke, Channel } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { openUrl, revealItemInDir } from "@tauri-apps/plugin-opener";
import { ask, save } from "@tauri-apps/plugin-dialog";
import { exit, relaunch } from "@tauri-apps/plugin-process";
import { check, type Update } from "@tauri-apps/plugin-updater";
import { enable, disable, isEnabled } from "@tauri-apps/plugin-autostart";
import {
  errorText,
  type DesktopProfile,
  type Envelope,
  type LoginEvent,
  type PrepareUninstall,
  type SignedOut,
  type Status,
  type Switched,
} from "./contract";

const $ = <T extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as T;

const el = {
  pill: $("mode-pill"),
  updateBanner: $("update-banner"),
  updateText: $("update-text"),
  updateInstall: $<HTMLButtonElement>("update-install"),
  errorBanner: $("error-banner"),
  account: $("account-name"),
  budget: $("budget"),
  signIn: $<HTMLButtonElement>("sign-in"),
  signOut: $<HTMLButtonElement>("sign-out"),
  useDeviceCode: $<HTMLButtonElement>("use-device-code"),
  deviceBox: $("device-code"),
  deviceUri: $<HTMLAnchorElement>("device-uri"),
  deviceCode: $("device-user-code"),
  deviceCopy: $<HTMLButtonElement>("device-copy"),
  loginActions: $("login-actions"),
  loginStatus: $("login-status"),
  loginCancel: $<HTMLButtonElement>("login-cancel"),
  sw: $<HTMLInputElement>("claude-switch"),
  swHint: $("switch-hint"),
  restartNote: $("restart-note"),
  conflicts: $<HTMLUListElement>("conflicts"),
  autostart: $<HTMLInputElement>("autostart"),
  copyStatus: $<HTMLButtonElement>("copy-status"),
  checkUpdates: $<HTMLButtonElement>("check-updates"),
  prepareUninstall: $<HTMLButtonElement>("prepare-uninstall"),
  footer: $("footer"),
  step1: $("step-1"),
  desktopCreate: $<HTMLButtonElement>("desktop-create"),
  desktopSaveAs: $<HTMLButtonElement>("desktop-save-as"),
  desktopResult: $("desktop-result"),
  desktopPath: $("desktop-path"),
  desktopSteps: $<HTMLOListElement>("desktop-steps"),
  desktopReveal: $<HTMLButtonElement>("desktop-reveal"),
  desktopDocs: $<HTMLButtonElement>("desktop-docs"),
  desktopMissing: $("desktop-missing"),
  desktopGet: $<HTMLButtonElement>("desktop-get"),
  desktopError: $("desktop-error"),
  quit: $<HTMLButtonElement>("quit"),
};

function open(url: string) {
  openUrl(url).catch((e) => showError(`Could not open ${url}: ${e}`));
}

const CLAUDE_DOWNLOAD_URL = "https://claude.ai/download";
let lastProfile: DesktopProfile | null = null;

function renderProfile(p: DesktopProfile) {
  lastProfile = p;
  el.desktopPath.textContent = p.path;
  el.desktopSteps.replaceChildren(
    ...p.steps.map((step) => {
      const li = document.createElement("li");
      li.textContent = step;
      return li;
    }),
  );
  el.desktopResult.hidden = false;
  el.desktopDocs.hidden = !p.docs_url;
  el.desktopMissing.hidden = p.desktop_installed !== false;
  el.desktopCreate.textContent = "Create profile again";
}

async function createProfile(out: string | null) {
  el.desktopCreate.disabled = true;
  try {
    const env = await invoke<Envelope<DesktopProfile>>("desktop_profile", { out });
    // Errors show inside this card: the top banner may be scrolled out of view.
    el.desktopError.hidden = env.ok;
    if (!env.ok) {
      el.desktopError.textContent = errorText(env.error);
      el.desktopResult.hidden = true;
      el.desktopMissing.hidden = true;
    }
    else renderProfile(env.data);
  } finally {
    el.desktopCreate.disabled = false;
  }
}

let last: Status | null = null;
let pendingUpdate: Update | null = null;
let loggingIn = false;

function showError(msg: string | null) {
  el.errorBanner.hidden = !msg;
  el.errorBanner.textContent = msg ?? "";
}

function render(s: Status) {
  last = s;
  const pillText = { csu: "Claude Code: CSU", personal: "Claude Code: personal", mixed: "Claude Code: mixed" }[s.mode];
  el.pill.textContent = pillText;
  el.pill.className = `pill pill-${s.mode}`;

  el.step1.classList.toggle("done", s.signed_in);
  el.step1.textContent = s.signed_in ? "✓" : "1";
  el.account.textContent = s.signed_in ? (s.username ?? "Signed in") : "Not signed in";
  el.signIn.hidden = s.signed_in || loggingIn;
  el.signOut.hidden = !s.signed_in;
  el.useDeviceCode.hidden = s.signed_in || loggingIn;

  const g = s.gateway;
  el.budget.textContent = !s.signed_in
    ? "Sign in to see your budget"
    : g
      ? (g.balance_text ?? g.message)
      : "—";
  el.budget.className = `value ${g && g.state !== "ok" ? "warn" : ""}`;

  el.sw.checked = s.mode === "csu";
  el.sw.indeterminate = s.mode === "mixed";
  el.swHint.textContent =
    s.mode === "csu"
      ? "On: Claude Code bills your CSU budget."
      : s.mode === "mixed"
        ? "Settings were changed by hand. Turn on or off to fix."
        : "Off: Claude Code uses your personal login.";

  el.conflicts.replaceChildren(
    ...s.conflicts.map((c) => {
      const li = document.createElement("li");
      li.textContent = c;
      return li;
    }),
  );
  el.conflicts.hidden = s.conflicts.length === 0;
  el.footer.textContent = `csu-ai ${s.version}`;
}

async function refresh(): Promise<Status | null> {
  const env = await invoke<Envelope<Status>>("status");
  if (!env.ok) {
    showError(errorText(env.error));
    el.pill.textContent = "Unknown";
    el.pill.className = "pill pill-unknown";
    return null;
  }
  showError(null);
  render(env.data);
  return env.data;
}

async function toggle(on: boolean) {
  el.sw.disabled = true;
  try {
    const env = await invoke<Envelope<Switched>>(on ? "turn_on" : "turn_off");
    if (!env.ok) {
      showError(errorText(env.error));
    } else {
      showError(null);
      el.restartNote.hidden = !env.data.restart_needed;
    }
  } finally {
    el.sw.disabled = false;
    await refresh();
  }
}

function endLogin() {
  loggingIn = false;
  el.deviceBox.hidden = true;
  el.loginActions.hidden = true;
}

async function login(deviceCode: boolean) {
  loggingIn = true;
  showError(null);
  el.signIn.hidden = true;
  el.useDeviceCode.hidden = true;
  el.loginActions.hidden = false;
  el.loginStatus.textContent = deviceCode
    ? "Getting a sign-in code…"
    : "Waiting for sign-in in your browser…";

  const ch = new Channel<LoginEvent>();
  ch.onmessage = (ev) => {
    switch (ev.event) {
      case "started":
        break;
      case "device_code":
        el.deviceBox.hidden = false;
        el.deviceCode.textContent = ev.user_code;
        el.deviceUri.textContent = ev.verification_uri;
        el.deviceUri.dataset.href = ev.verification_uri;
        el.loginStatus.textContent = "Waiting for you to enter the code…";
        break;
      case "done":
        if (!ev.ok) showError(errorText(ev.error));
        break;
    }
  };
  try {
    await invoke("login", { deviceCode, onEvent: ch });
  } catch (e) {
    showError(String(e));
  } finally {
    endLogin();
    await refresh();
  }
}

/** Support text: mode, account, gateway, conflicts. No tokens: the CLI never emits them. */
function supportText(s: Status | null): string {
  if (!s) return "csu-ai status unavailable";
  return [
    `CSU AI desktop status`,
    `version: ${s.version}`,
    `mode: ${s.mode}`,
    `signed_in: ${s.signed_in}`,
    `username: ${s.username ?? "-"}`,
    `token_minutes_left: ${s.token_minutes_left ?? "-"}`,
    `gateway: ${s.gateway ? `${s.gateway.state} (${s.gateway.message})` : "-"}`,
    `haiku_pin: ${s.haiku_pin ?? "-"}`,
    `settings_path: ${s.settings_path}`,
    `helper_path: ${s.helper_path ?? "-"}`,
    `platform: ${navigator.userAgent}`,
    ...s.conflicts.map((c) => `conflict: ${c}`),
  ].join("\n");
}

async function checkForUpdates(manual: boolean) {
  try {
    const u = await check();
    if (u) {
      pendingUpdate = u;
      el.updateInstall.hidden = false;
      el.updateText.textContent = `CSU AI ${u.version} is available.`;
      el.updateBanner.hidden = false;
    } else if (manual) {
      el.updateText.textContent = "You have the latest version.";
      el.updateInstall.hidden = true;
      el.updateBanner.hidden = false;
    }
  } catch (e) {
    // Placeholder endpoint/pubkey in dev builds: fail quietly unless asked.
    if (manual) showError(`Could not check for updates: ${e}`);
  }
}

el.sw.addEventListener("change", () => void toggle(el.sw.checked));
el.signIn.addEventListener("click", () => void login(false));
el.useDeviceCode.addEventListener("click", () => void login(true));
el.loginCancel.addEventListener("click", () => void invoke("cancel_login"));
el.deviceCopy.addEventListener("click", () => {
  void navigator.clipboard.writeText(el.deviceCode.textContent ?? "");
});
el.deviceUri.addEventListener("click", (e) => {
  e.preventDefault();
  const href = el.deviceUri.dataset.href;
  if (href) open(href);
});
el.signOut.addEventListener("click", async () => {
  const env = await invoke<Envelope<SignedOut>>("logout");
  if (!env.ok) showError(errorText(env.error));
  await refresh();
});
el.copyStatus.addEventListener("click", async () => {
  await navigator.clipboard.writeText(supportText(last));
  el.copyStatus.textContent = "Copied";
  setTimeout(() => (el.copyStatus.textContent = "Copy status for support"), 1500);
});
el.checkUpdates.addEventListener("click", () => void checkForUpdates(true));
el.updateInstall.addEventListener("click", async () => {
  if (!pendingUpdate) return;
  el.updateInstall.disabled = true;
  el.updateText.textContent = "Downloading update…";
  try {
    await pendingUpdate.downloadAndInstall();
    await relaunch();
  } catch (e) {
    showError(`Update failed: ${e}`);
    el.updateInstall.disabled = false;
  }
});
el.autostart.addEventListener("change", async () => {
  try {
    if (el.autostart.checked) await enable();
    else await disable();
  } catch (e) {
    showError(`Could not change start-at-login: ${e}`);
  }
  el.autostart.checked = await isEnabled().catch(() => false);
});
el.prepareUninstall.addEventListener("click", async () => {
  const yes = await ask(
    "This turns CSU AI off in Claude Code and restores your previous settings. You can then delete the app.",
    { title: "Prepare to uninstall", kind: "warning", okLabel: "Turn off", cancelLabel: "Cancel" },
  );
  if (!yes) return;
  const env = await invoke<Envelope<PrepareUninstall>>("prepare_uninstall");
  if (!env.ok) showError(errorText(env.error));
  else {
    showError(null);
    el.restartNote.hidden = false;
  }
  await refresh();
});

el.desktopCreate.addEventListener("click", () => void createProfile(null));
el.desktopSaveAs.addEventListener("click", async () => {
  const out = await save({
    title: "Save Claude Desktop profile",
    defaultPath: "csu-ai-gateway-profile.json",
    filters: [{ name: "Profile", extensions: ["json"] }],
  });
  if (out) await createProfile(out);
});
el.desktopReveal.addEventListener("click", () => {
  if (lastProfile) void revealItemInDir(lastProfile.path).catch((e) => showError(String(e)));
});
el.desktopDocs.addEventListener("click", () => {
  if (lastProfile?.docs_url) open(lastProfile.docs_url);
});
el.desktopGet.addEventListener("click", () => open(CLAUDE_DOWNLOAD_URL));
// Always reachable even where the tray icon is hidden (stock GNOME).
el.quit.addEventListener("click", () => void exit(0));

// Tray actions arrive as events.
void listen("tray://check-updates", () => void checkForUpdates(true));
void listen("status://changed", () => void refresh());
let lastFocusRefresh = 0;
window.addEventListener("focus", () => {
  // status may call the gateway; do not hammer it on every focus.
  if (Date.now() - lastFocusRefresh < 15_000) return;
  lastFocusRefresh = Date.now();
  void refresh();
});

async function boot() {
  el.autostart.checked = await isEnabled().catch(() => false);
  // Rust already ran status + repoint on startup; this read reflects that.
  await refresh();
  window.scrollTo(0, 0);
  void checkForUpdates(false);
}

void boot();
