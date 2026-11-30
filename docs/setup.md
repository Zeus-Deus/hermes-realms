# Setup

Realms gives a conversation its own Linux test desktop without moving the agent's ordinary work into it. Normal terminal commands, files, cwd, research and GitHub operations keep the conversation's original configured backend and approvals. That backend may be remote; it does not automatically become the Desktop client's machine. There is nothing to exit after a private test.

Two session-owned targets are available:

- **Regular Realm** (`realm`): a private labwc/Wayland desktop with Xwayland support. It separates windows, pointer, clipboard and focus from the user's desktop, but shares the host kernel, filesystem and networking. **It is not a hostile-code sandbox.**
- **Omarchy VM** (`omarchy-vm`): an Omarchy QEMU/KVM guest with its own kernel, disk and Hyprland environment, for Omarchy/Quattro plugins, themes and system-level tests.

Enabling the plugin makes these capabilities available; ordinary coding does not allocate a desktop. An explicit target failure never falls back to the physical desktop. Normal host coding authority is not permission to drive that desktop.

## Enable and prepare the owning backend

Requires **official Hermes Agent >= 0.23.5**, with no patch. The same plugin uses the same public APIs on builds that also contain PR 104567. Use a Linux x86-64 backend for the pinned driver. Inspect the intended connection and profile; `hermes -p NAME ...` selects a named profile. Before restarting a backend with older active Realms, read [legacy upgrade safety](safety.md#legacy-upgrade-safety).

Install the plugin through the normal plugin manager and enable `hermes-realms` for the profile. Restart that backend and use a new chat for fresh tool discovery. In Desktop, enable **Settings → Plugins → Realms** separately. Neither enablement nor opening the settings page installs system packages, approves a tool operation or converts old permissions.

```sh
hermes plugins enable hermes-realms
hermes realms --help
hermes realms doctor
hermes realms install-driver
hermes realms vm doctor
hermes realms vm install
```

Install only the prerequisites for the kind you need. A regular Realm needs labwc, setpriv, Xwayland, WayVNC, grim, wlr-randr, bubblewrap, D-Bus/AT-SPI, a working systemd user manager and a compatible renderer. `install-driver` checks the pinned release before installing it under the selected profile’s `plugin-data/hermes-realms/bin/`; an approved local archive can be supplied with `--archive`. For the VM, verify KVM, QEMU, firmware, SSH and storage before the separate base install. See [Omarchy VM](vm.md). Re-run doctor and request the original operation again. Setup never replays a command or input, and driver readiness alone does not prove an application works.

## What changed from PR 104567

- Request private execution by name: `realm_terminal` and `realm_computer`. No target argument on stock `terminal`; no stock `computer_use` for a chat with a Realm. A regular Realm shares files; VM push/pull use explicit destinations and do not request duplicate consent.
- Commands run the original command through the host guards, including `approvals.deny`. Private input uses the host approval gate with separate plugin grant keys; capture does not prompt. YOLO or approval Off does not grant access to disabled chats or human-controlled desktops. Input can return a fresh capture in the same call (`capture_after`). No physical fallback, application/window/PID targeting or input replay. Capture uses the built-in `vision_analyze` tool through the public plugin dispatcher, not a separate Realms vision service. See [screenshot routing and retention](user-guide.md#screenshots).
- Use `background: true` for a supervised command. Poll, read logs or kill with `realm_terminal` and its `job_id`, not stock `process`. Defaults: 180 s (`terminal.timeout`), 600 s foreground ceiling, 50,000 inline bytes (`tool_output.max_bytes`); overflow is bounded to 1 MiB per job, with a five-minute completed-log lifetime. `workdir` is per call. Handles cannot be reattached after a backend restart. An uncertain target exit is not confirmed termination. No PTY, interactive stdin, completion notification or privilege elevation through setuid.
- A delegated child can use the parent’s selected Realm, or request `realm(on, separate=true)`. It cannot stop the shared desktop, outlive its active grant, or override the parent’s Disable or permission hold. Trusted lifecycle metadata is required. A first turn or an unknown alias is not permission.
- `/realm review` is manual. A past whole-session execution cannot be certified retired by this backend; see [permission review](safety.md#review-earlier-execution-permissions). No enable-time bulk conversion, setup wizard, setup progress in the composer or automatic turn after setup.
- Desktop uses the focused composer, not conversation-list/tile badges or a status stack. Local Watch opens the system browser; no embedded/pop-out pane, remote loopback guessing or focused-chat actions from a profile-wide settings page. For a remote backend use `hermes realms view` there and its stated SSH tunnel or explicit tailnet option. Builds with the classic footer registrar also show a live row with browser/terminal View actions. On stock CLI use `/realm status`, `/realm shot` and `hermes realms view`.
- Stop ends compute, not stored work; Disable ends agent use, not compute. Delete and profile-wide storage management use the owning backend's administrative CLI. [Safety and retention](safety.md) describes the separate confirmation, default stopped-VM expiry and recovery limits.

## If the plugin is unavailable

If disabled or absent, none of its three tools exists, but its middleware is also absent: stock host tools are **not** disabled. Do not run old targeted calls or resume protected chats that way. When the entry point runs but its runtime/config is broken, its guard refuses protected or ambiguous calls. A missing entry file, manifest rejection or a host that cannot load *any* plugin code cannot provide that guard. Repair the installation on the owning backend; never substitute a host command for refused private work.
