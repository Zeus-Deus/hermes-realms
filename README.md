# Hermes Realms

Realms is an optional Hermes plugin that gives an agent a private Linux desktop for testing GUI and desktop software. The agent opens, clicks and screenshots apps inside the Realm, never on your screen, pointer or clipboard. Its ordinary work (terminal, files, git) stays where it was.

Requires official Hermes Agent **0.23.5 or later**. No host patch or custom Desktop build is required. Native compositor and VM acceptance is separate from plugin compatibility; see [setup](docs/setup.md).

## Quick start

On the Linux backend that owns your chats, in the intended Hermes profile:

1. Install the plugin: `hermes plugins install Zeus-Deus/hermes-realms`.
2. Check the regular desktop prerequisites: `hermes realms doctor`.
3. If packages are missing, have the backend administrator run the exact `package_guidance.command` printed by doctor. On other distributions, doctor lists the missing tools and packages instead. Realms does not run the command.
4. Install the verified driver as your normal user: `hermes realms install-driver`. Re-run `hermes realms doctor`.
5. **Optional, Omarchy VM only:** run `hermes realms vm doctor`, address its prerequisites, then `hermes realms vm install`. The installer selects the newest stable release with both an ISO and a signature. To choose a release, use `hermes realms vm install --version 4.0.3` instead.
6. In Desktop, enable **Settings → Plugins → Realms** on that connection and open a new chat. See [setup](docs/setup.md) for backend enablement and existing profiles.

## Two kinds

| Kind | What it is | Use it when |
|---|---|---|
| **Regular Realm** | A lightweight private labwc desktop on your machine. Starts fast. | Most GUI testing. It shares your kernel, files and network, so it is **not** a VM or a sandbox for hostile code. |
| **Omarchy VM** | A full Omarchy (Arch) virtual machine in QEMU/KVM, with its own kernel and disk. | You need a full distro, system-level changes, Omarchy/Hyprland itself, or real isolation. Files are copied in and out explicitly. |

## Using it

Prepare the owning profile once. The agent can choose a private desktop for GUI tests without being told to do so. `realm_terminal` follows normal command approvals and supports background jobs with private log, poll and kill handles. `realm_computer` can capture after input in the same call. Subagents can share the parent’s Realm or request a separate one. Ordinary terminal and file tools stay on their original backend.

Manual controls, if you want them:

| Control | What it does |
|---|---|
| `/realm on` | Let the agent use a Realm in this conversation. `/realm on omarchy` picks the Omarchy VM. |
| `/realm off` | Stop the agent from using a Realm. The desktop and your view of it stay. |
| `/realm stop` | Shut the Realm down and keep its workspace. Stopped VM workspaces expire after 14 unused days by default. |
| `/realm watch` | Open a view-only window onto the running Realm. |
| `/realm status` | One line: the kind, whether it is running, and what to run if setup is missing (`Realm on · omarchy realm · live (1 window)`). `--json` prints the full status. |
| `/realm repair` | Reset the agent's GUI-control connection to a running Realm. |
| `/realm review` | Let an earlier chat run tools again after the upgrade (asks first). `/realm review unused` does this for every earlier chat that never used a Realm. |
| `/realm push SOURCE [GUEST_PATH]` | Copy a file or folder into the Omarchy VM. |
| `/realm pull GUEST_PATH LOCAL_PATH` | Copy a file or folder out of the Omarchy VM. |
| `hermes realms list` / `hermes realms vm list` | Table of Realms in this profile, running first (`--json` for scripts). |
| `hermes realms view [ID]` | Print a private link to a running Realm's or VM's live screen, view-only. Works over SSH (it prints the `ssh -L` command) or `--tailnet`. See [From a terminal](docs/user-guide.md#from-a-terminal). |
| Desktop composer | Status, select either kind, Disable, Stop and local Watch in the system browser for the focused chat. |
| `hermes realms delete` / `hermes realms vm delete` | Interactive administrative deletion of a verified stopped workspace. See [Delete](docs/safety.md#explicit-administrative-delete). |

## Upgrading an existing profile

Keep the original profile, ownership database, resource records, workspace paths and VM images together. No reinstallation of existing work is part of this port. An older chat with no evidence of Realm use can be reviewed manually; a chat with recorded or uncertain legacy use stays held. Do not delete the ledger or disable the plugin to release a hold. Before retiring a legacy volatile desktop, export and verify your work on the old runtime.

## More

- [User guide](docs/user-guide.md)
- [Setup and prerequisites](docs/setup.md)
- [Omarchy VM](docs/vm.md)
- [Configuration](docs/configuration.md)
- [Safety, lifetime and Delete](docs/safety.md)
- [Recovering work from an older Realm](docs/legacy-recovery.md)
- [Running the tests](docs/testing.md)

## License

Original code: [MIT](LICENSE). Vendored assets: [third-party notices](realms/web/THIRD_PARTY.md), including all original license and author files. The MIT license does not replace the component licenses.
