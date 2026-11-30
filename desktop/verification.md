# Desktop verification scope

Run the full Vitest suite and generated-bundle check as described in [running the tests](../docs/testing.md). The tests exercise disk discovery and opt-in/disable through the real Desktop runtime loader, plus the contribution registry, focused session stores, real composer slots and settings registration. Renderer tests substitute the RPC response and OS URL opener to cover focus changes, owner ambiguity, action routing and ticket handling. Viewer client tests substitute the RFB transport to exercise disconnect, reconnect and takeover behavior.

They do not prove that Electron opens an actual system browser, that a compositor or VM supplies live frames, or that real pointer input is isolated. Verify both Realm kinds in a separately authorized disposable native environment before claiming those behaviors.
