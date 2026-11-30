# Setup

Realms gives a conversation its own Linux test desktop without moving the agent's ordinary work into it. Normal terminal commands, files, cwd, research and GitHub operations keep the conversation's original configured backend and approvals. That backend may be remote; it does not automatically become the Desktop client's machine. There is nothing to exit after a private test.

Two session-owned targets are available:

- **Regular Realm** (`realm`): a private labwc/Wayland desktop with Xwayland support. It separates windows, pointer, clipboard and focus from the user's desktop, but shares the host kernel, filesystem and networking. **It is not a hostile-code sandbox.**
- **Omarchy VM** (`omarchy-vm`): an Omarchy QEMU/KVM guest with its own kernel, disk and Hyprland environment, for Omarchy/Quattro plugins, themes and system-level tests.

Run `/realm status` before choosing: it reports both prerequisite checks, the caller, the selected kind, live target and any failed request. A ready preflight does not boot a desktop or certify GUI input. The nullable `request_state` column is additive in the plugin's own session ledger; older rows have no recorded outcome. It is not a permission grant. Regular commands, their subprocesses and shared-Realm delegates inherit the generation's mode-0700 `$TMPDIR`. Literal `/tmp` is still the host's, and the same Unix user can see both. Use the VM for a separate filesystem.

Enabling the plugin makes these capabilities available; ordinary coding does not allocate a desktop. An explicit target failure never falls back to the physical desktop. Normal host coding authority is not permission to drive that desktop.

## Enable and prepare the owning backend

Requires **official Hermes Agent >= 0.23.5**, with no patch. The same plugin uses the same public APIs on builds that also contain PR 104567. Use a Linux x86-64 backend for the pinned driver. Inspect the intended connection and profile; `hermes -p NAME ...` selects a named profile. Before restarting a backend with older active Realms, read [legacy upgrade safety](safety.md#legacy-upgrade-safety).

1. Run `hermes plugins install Zeus-Deus/hermes-realms` in the owning profile. If backend plugin loading is disabled for Realms, run `hermes plugins enable hermes-realms` and restart that backend after checking the legacy safety notes above.
2. Run `hermes realms doctor`. It checks this backend, not the machine displaying the chat.
3. Ask the backend administrator to run the exact `package_guidance.command` **only if doctor prints one**. For example, missing Xwayland and Bubblewrap produce `pacman -S --needed bubblewrap xorg-xwayland` on Arch/Omarchy or `apt-get install bubblewrap xwayland` on Debian/Ubuntu. Other distributions get a list of tools and package families to look up in their package manager. Distro package names are guidance, not a promise that a given release ships compatible tools, helper paths, or firmware. Realms never executes these package commands. A missing user manager, KVM permission or driver is not a package name.
4. As your normal user, run `hermes realms install-driver`, then `hermes realms doctor` again.
5. Optional: for the Omarchy VM, run `hermes realms vm doctor`, address its host requirements, and run `hermes realms vm install` (or `hermes realms vm install --version X.Y.Z` for an exact stable release).
6. In Desktop, enable **Settings → Plugins → Realms** separately on the intended connection. Open a new chat for fresh tool discovery. Enabling the plugin does not change approvals or convert old permissions.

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
