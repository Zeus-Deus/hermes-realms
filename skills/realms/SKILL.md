---
name: realms
description: Test applications in session-owned private desktops.
platforms: [linux]
---

# Optional test desktops

Realms are tools, not the agent's execution environment. Ordinary `terminal`, file,
research and GitHub work stays on the conversation's original configured backend.
There is nothing to exit after a private test. Normal coding access does not grant
permission to control the user's physical desktop.

## When to use

Use a private target to launch and interact with an application without disturbing
the user's desktop. Do not allocate one for ordinary coding, research or Git work.

- `realm`: a private labwc/Wayland desktop for ordinary Linux application tests.
  It shares the host kernel and filesystem; it is not a hostile-code sandbox.
- `omarchy-vm`: a QEMU guest with its own kernel, disk and Omarchy desktop. Choose
  this for Hyprland, Omarchy/Quattro plugins, themes and system-level tests.

Honor an explicitly requested kind. Otherwise choose the kind the test needs and
briefly identify it. Targets belong to this conversation, profile and connection;
never borrow another session's display, VM or credentials.

## Coding and testing loop

1. Keep editing, building and using Git on the original backend. Select the requested kind with the `realm` tool's `on` action. Respect explicit Disable and review holds. A delegated child shares the parent's selection; use `on` with `separate: true` only for independent tests that need a separate screen. Coordinate shared-screen input.
2. If setup is missing, tell the user which owning-backend doctor, driver or VM preparation command status recommends. Wait for a new request. Never install host packages or change execution backend as a workaround.
3. Use `realm_terminal(command=...)` for private commands. Start long-running apps with `background: true`; use `realm_terminal(action="log"|"poll"|"kill", job_id=...)`. Do not send `target` to stock terminal, use stock `process` for a private job, or automatically retry an uncertain command.
4. Use `realm_computer(action="capture")` for the selected screen. Set `capture_after: true` on click, drag, scroll, key or type to verify the effect and obtain the frame for the next input. Never substitute stock `computer_use`, an ambient display, a shell input utility or another chat. On failure report the cause; repair the selected driver and capture again rather than replaying input. Handback belongs to the human.
5. Regular Realms share the host filesystem. For a VM, use `realm(action="push", path=..., destination=...)` and `pull` with an explicit new host destination. Copy only the selected test files, not tokens, SSH keys or a whole home. Compare the export with the normal checkout before merging it.
6. Use `realm(action="status")` for diagnostics. Watch and review are manual; do not request or relay viewer tickets. Save work before Stop, which ends compute and retains modern workspace files. Disable is not Stop; neither means Delete. A held legacy desktop may have only volatile storage: do not stop, replace or retire it. Ask the user to preserve work on the original runtime.
