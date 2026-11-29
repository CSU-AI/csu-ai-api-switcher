# Future: CSU themes and Claude Desktop mods

Status: idea, not scheduled. Recorded 2026-11-28.

## Goal

Make CSU use obvious and pleasant without touching Claude Desktop's signed app:

- The Claude Desktop **banner** (shipping in `feat/desktop-toggle`) tells students
  they are on the CSU AI Gateway, so plain chats spend their CSU balance.
- A CSU **Code tab mod** would make the Code tab look "CSU-y" and nudge students
  toward Code for real work.
- A CSU **terminal theme** would do the same for Claude Code in the terminal.

## What exists (official)

| Surface | Mechanism | Docs / source |
|---|---|---|
| Claude Code terminal | Custom theme JSON in `~/.claude/themes/<slug>.json`, picked with `/theme` (stored as `custom:<slug>`). Plugins can contribute themes. Reloads on file change. | https://code.claude.com/docs/en/terminal-config |
| Claude Desktop, Code tab only | "Mods": plugin that sets an animated backdrop and palette. Anthropic's example plugin `theme-examples` (Apache 2.0) has `/custom-theme`, `/custom-theme <name>`, `/custom-theme <name> session`, `/custom-theme off`; themes defined in `hooks/themes.ts`, registered via `setBackdrop` in `hooks/register.tsx`; choice saved per project folder. | https://github.com/anthropics/claude-plugins-official/tree/main/plugins/theme-examples |
| Directory of examples | Community site (not Anthropic) | https://buildwithclaude.com/themes |

Not supported: recolouring Claude Desktop chat, or patching `Claude.app` /
`app.asar` / injecting CSS. That breaks Apple code signing, is undone by every
update, and conflicts with Anthropic's Commercial Terms (reverse engineering).
Do not do it.

## Terminal theme sketch (~2-3 h)

```json
{ "name": "CSU", "base": "dark", "overrides": { "claude": "#<brighter CSU green>" } }
```

- CSU green `#1E4D2B` is too dark on a dark terminal; pick a brighter accent
  from the CSU brand palette and check contrast (light and dark bases).
- `csu-ai on` writes `~/.claude/themes/csu.json` and sets `theme` to
  `custom:csu` in `settings.json` through the existing on/off ownership
  mechanism (`src/csu_ai/claude_settings.py`), so `off` restores the
  student's own theme. Add tests like the existing apiKeyHelper ones.

## Code tab mod open questions

1. Install path for students: plugin marketplace (official vs a CSU-hosted
   marketplace), or can the CSU AI app install it?
2. Can it follow CSU mode automatically (on in Gateway, off in Pro), or only
   by the student running `/custom-theme`? Is the choice per project only?
3. Does it work in the 3P (gateway) deployment mode at all?
4. Brand approval for CSU colours/logo/animation; accessibility (motion,
   contrast).
5. Maintenance when Anthropic changes the mod API.

Next step when picked up: fork `theme-examples`, make one CSU palette, test in
Gateway mode on the latest Claude Desktop, answer questions 1-3.

## Related

- Banner and other official Desktop branding keys (`deploymentDisplaySubtitle`,
  `organizationAnnouncement`, `deploymentLogo`, `sessionStatusLine`):
  https://claude.com/docs/third-party/claude-desktop/configuration
