; NSIS hooks for the CSU AI installer (bundle.windows.nsis.installerHooks).
;
; Before any files are removed, switch Claude Code back to the student's
; personal settings, so ~/.claude/settings.json never keeps an apiKeyHelper
; that points at a deleted csu-ai.exe, and switch Claude Desktop back to
; Claude Pro. No --restart: a running Claude Desktop is never quit here; that
; part is then skipped and the command still exits 0.
;
; Skipped in update mode: Tauri's updater runs the installer with /UPDATE and
; never uninstalls first, but guard anyway so an update can never switch a
; student off CSU. A manual "uninstall then reinstall" from the installer's
; reinstall page does run this hook; the student turns CSU AI on again.

!macro NSIS_HOOK_PREUNINSTALL
  ${If} $UpdateMode <> 1
    IfFileExists "$INSTDIR\csu-ai-cli\csu-ai.exe" 0 csu_ai_skip_off
      DetailPrint "Restoring Claude Code settings..."
      ; Exit code is ignored: uninstall must not fail if the CLI cannot run.
      nsExec::ExecToLog '"$INSTDIR\csu-ai-cli\csu-ai.exe" --json prepare-uninstall'
      Pop $0
      DetailPrint "csu-ai prepare-uninstall exit: $0"
    csu_ai_skip_off:
  ${EndIf}
!macroend
