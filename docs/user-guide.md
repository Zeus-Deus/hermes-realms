# Realms

Realms provides optional private test desktops. The agent keeps its normal terminal, project files, cwd, research and GitHub authentication on its original configured backend. Only explicitly targeted operations run in the private environment. There is nothing to exit after testing, and normal coding access does not authorize control of your physical desktop.

- **Regular Realm** is a session-owned labwc/Wayland desktop, with Xwayland support. It separates GUI interaction but shares the host kernel, filesystem and network; it is not a hostile-code sandbox.
- **Omarchy VM** is a session-owned QEMU/KVM guest with its own disk, kernel and Omarchy/Hyprland environment, for compositor-specific and system-level testing.

## Use the private desktop

[Prepare the owning profile](setup.md), then use `/realm on realm` or `/realm on omarchy`. Ordinary work stays on its original backend. Use `realm_terminal` for private commands under normal approvals, `realm_computer` for private screen input with `capture_after`. Transfer VM files explicitly with `/realm push` and `/realm pull`; a regular Realm already shares the host filesystem. Save changes before stopping or switching kind.

The focused Desktop composer shows status and controls. Watch opens a local, view-only browser link; a human can take over and hand back. A remote connection must use the viewer on the owning host. Use `/realm status --json` for diagnostics, `/realm repair` for the selected driver connection and `/realm off` to revoke agent use without stopping the desktop.

### Screenshots

`realm_computer` saves the original PNG in the **owning backend’s** profile image cache and returns `screenshot_path`. The file is owner-only; Realms keeps the newest 20 captures in the selected cache. A path from a remote backend is not a path on your laptop. Use the exact path with a Hermes attachment surface that can read that backend; the plugin does not publish an image URL or send a chat attachment on its own.

Capture and `capture_after` use the host image-routing decision and the same auxiliary vision helper as stock `computer_use`. Depending on the active model and Hermes image settings, the model receives pixels or the configured auxiliary vision service receives a preview and returns a text description. This does not prompt separately. Large previews are limited to a 1456-pixel long edge; coordinates refer to the original dimensions. If forced native support cannot be verified, Realms retains the capture without sending it to either model. Two consecutive unchanged observations may reuse the prior image without another vision call.

If vision fails, the result says so and retains the original path when it could be saved securely. A path or dimensions alone are not visual verification. Do not guess coordinates or replay an input whose effect you cannot see. Human takeover, Disable and the existing input approval rules still apply.

## From a terminal

```sh
hermes realms list            # regular Realms: table on a terminal
hermes realms vm list         # Omarchy VMs
hermes realms vm list --json  # raw records (also what a pipe or script gets)
hermes realms view [ID]       # live screen of a running Realm or VM
hermes realms vm view [ID]
```

`list` prints one row per Realm, running first: ID, kind, state (`running`, `stopped`, `needs recovery`, …), screen size or VM memory, owning session, age and last activity, then the reasons behind any `needs recovery` rows. When stdout is not a terminal (a pipe, a script, an agent tool), `list` prints the same JSON as before; `--json` and `--table` force either form.

`view` prints a header for the Realm and a clickable link (an OSC 8 hyperlink where the terminal supports it) to a live, view-only browser view. It uses the same viewer as Watch in the Desktop app. The server, not the page, drops all input. Without an ID it picks the only running Realm. It runs until Ctrl-C, until the Realm stops or restarts, or until the terminal or SSH session goes away. The link works only while the command runs. `--control` lets the page take over input. That pauses the agent just like Take over in Watch, so hand back from the page before closing it.

The link carries a random, single-realm ticket after `#`, so the ticket is never sent in a request, a log or a Referer. The listener binds `127.0.0.1` only, never `0.0.0.0` or the LAN. Over SSH:

- **Default:** `view` sees `$SSH_CONNECTION` and prints the exact tunnel command, for example `ssh -N -L 40123:127.0.0.1:40123 you@host`. Run that on the device you connected from, then open the link there. Nothing is exposed beyond what your SSH login already grants.
- **Tailscale:** `view --tailnet` binds this machine's own Tailscale address (`100.64.0.0/10` only) instead, so the link opens directly on your other tailnet devices. Traffic is WireGuard-encrypted, and only your tailnet can reach the port. The ticket is still required. `--port N` fixes the port if your tailnet ACLs need one.

## Legacy upgrade warning

An older running regular Realm can still hold destructive cleanup code and keep its HOME only under volatile `/run`. Replacing source files does not update that already-running guardian.

The candidate's manager/integration guards refuse unsafe legacy Start/Stop/finalize/unload and expose an export-required warning rather than intentionally triggering destructive cleanup. These guards are not a shutdown veto: host termination, the old lifecycle or reboot can still remove unexported work. Preserve and verify recoverable work before ending that lifecycle. Automatic active-legacy handoff and migration of prior whole-session isolation permissions remain release gates, not completed guarantees.

For modern sessions, stopping compute, disabling runtime activation, closing a viewer and deleting data are separate operations. Disabling the plugin does not imply permission to remove retained work or another profile's files.

## Verification limits

[Setup](setup.md), [configuration](configuration.md), [Omarchy VM](vm.md) and [running the tests](testing.md) document prerequisites, configuration, provenance and native test selection. Unit tests, screenshots and loader tests do not establish full application acceptance. Both target kinds, native consent, failure recovery, parallel ownership, human control, the actual deployment route and authorized locked-screen operation require their own evidence. Screen lock is not host suspend or power loss.
