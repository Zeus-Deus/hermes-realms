---
name: realms
description: Test applications in session-owned private desktops.
platforms: [linux]
---

Use a Realm for GUI testing without touching the user's desktop. Ordinary coding, Git and research stay on the original backend. No Realm, setup or discovery call is needed for those.

- Start: `realm(action="on", kind="realm")`; use `omarchy-vm` for Omarchy/Hyprland, system changes or a separate filesystem/kernel. On returns the caller, live target, display, user, HOME, readiness and Watch instructions. No status first, web lookup or `owner.json`. On refusal, give the owner the exact fix in one sentence and stop; never install for them or substitute a target.
- Run: `realm_terminal(command=...)`. Long job: add `background=true`; use `action="poll"`, `"log"` or `"kill"` with its `job_id`. Regular Realms share the host filesystem, network and kernel: use `"$TMPDIR"`, not literal `/tmp`. VM push/pull use explicit test paths and new destinations; never copy credentials.
- Look: `realm_computer(action="capture")`. On a known screen, send `action="batch", actions=[{"action":"click","x":X,"y":Y},{"action":"type","text":"hello"},{"action":"key","key":"Return"}]`. Up to eight inputs; after the first only key/type. Inspect the final capture; a screenshot path alone is not visual verification. Use separate observations for uncertain navigation. Never replay a partial batch or fall back to the physical desktop.
- Delegate: pass the parent's `active_target.id`, task and tool arguments. Children inherit the selection: start directly with the private operation, check its `verified_target` and report what actually succeeded. Coordinate shared-screen input. Only use `on,separate=true` when an independent screen is needed. A DNS failure is not navigation; never bypass a URL guard.
- Watch locally: composer Watch or `/realm watch`. Over SSH run `hermes realms view ID` on the owning backend, follow its printed tunnel instructions; never relay a ticket. `realm(action="stop")` ends compute and retains the workspace; `off` disables access without stopping it. Neither deletes. Respect Disable, handback and legacy review holds; preserve volatile work before any lifecycle change.
