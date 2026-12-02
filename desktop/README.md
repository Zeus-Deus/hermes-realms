# Desktop half

`plugin.js` is the checked-in, single-file plain ESM shipping entry. Installed-plugin discovery copies it; the runtime loader does **not** compile it or resolve sibling imports. No build is needed when installing this package. It is **off by default**, independently of the profile's Python activation. Enable it in Settings → Plugins → Realms only after preparing the owning backend; see [setup and dependency](../README.md).

## Authoring

Edit `plugin-source.js` and its sibling source modules, not generated `plugin.js`. From the repository root, use the esbuild installed with a Hermes checkout (see [running the tests](../docs/testing.md)):

```sh
node desktop/build.mjs
node desktop/build.mjs --check
```

Commit the generated entry with source changes. `--check` rebuilds in memory and fails on stale bytes without writing. Output is deterministic, without source maps, machine paths or timestamps. Only `@hermes/plugin-sdk`, `react`, and `react/jsx-runtime` remain external; the host supplies these modules. Named exports remain available to the component tests in `desktop/tests/`, which import the delivered `plugin.js`. Byte parity is a packaging gate, not behavioral coverage: verify installed discovery through the real Desktop loader as well as the component tests.

## Using the controls

The focused chat’s composer shows its selected kind, whether it is running, and any setup or permission review needed. Use **Use Realm** or **Use Omarchy VM** to select the target, **Disable** to revoke agent use without stopping it, and **Stop** to shut down compute while keeping the saved workspace. Save open work before stopping or switching kinds. Earlier chats that require permission review point to `/realm review`; the banner cannot approve the review or stop a held desktop.

**Watch in browser** requests a new, short-lived ticket for the selected live target on a confirmed local connection. It opens the system browser, not a chat message or an embedded preview. Viewing starts without sending input; **Take over** and **Hand back** are separate actions inside the viewer. If authorization expires, click Watch again. A remote backend's loopback address is not this machine: use `hermes realms view` on that backend and follow its tunnel instructions instead. The HTTP-served Webapp and development server also omit Watch: their route labelled “local” need not be on the browser’s device.

## Routing and limits

The plugin uses official `composer.top`, `useComposerSession`, the SDK’s focused runtime/stored session IDs and connection-qualified owner. Queries and manual actions use the exact route from `host.profileRoutes()` with `host.requestProfile(route, 'command.dispatch', …)`. The composer first checks the routed `commands.catalog`. Without a registered `/realm` plugin command it contributes no row and sends no status commands. Discovery refreshes once a minute and on the first status failure. On an enabled profile a single fixed-height row keeps the last status during refresh; three consecutive failed reads replace its controls with an unavailable notice until a read succeeds. Drafts, unresolved owners and unfocused composers have no controls. Navigation or route changes cannot redirect a pending button to the newly focused chat. Registration alone sends no request.

The official sidebar row exposes only a stored session ID, not an owner. There are no sidebar or tile-header badges, embedded viewers, native pop-outs or background ticket renewal. Official `ctx.rest` cannot pin a Settings request to the reviewed backend. The Realms Settings page therefore explains the owning-profile CLI commands instead of providing buttons for installation, image updates, deletion or permission conversion. These controls never fall back to the active backend.
