"""Exercise the published plugin boundary, not a target resolver test double."""
import json
import runpy

from realms_test_paths import PLUGIN_ROOT, install_user_plugin


def test_guard_and_private_tool_lifetime(tmp_path, monkeypatch):
    from hermes_cli.plugins import discover_plugins, get_plugin_manager
    from model_tools import handle_function_call
    from tools.registry import registry

    home = tmp_path / "profile"
    target = install_user_plugin(home)
    monkeypatch.setenv("HERMES_HOME", str(home))
    config = home / "config.yaml"
    config.write_text("plugins:\n  enabled: [hermes-realms]\n")
    discover_plugins(force=True)
    manager = get_plugin_manager()
    assert manager.has_middleware("tool_execution")
    load = runpy.run_path(str(PLUGIN_ROOT / "realms/_binding.py"))["load_runtime"]
    owners = load("integration").get_integration(home).owners
    manager.invoke_hook("on_session_open", session_id="chat", reason="create", platform="cli")
    assert owners.permission("chat")["state"] == "optional"
    owners.set_kind("chat", "realm")
    for name, args in [("terminal", {"target": "realm", "command": "true"}),
                       ("computer_use", {"action": "capture"})]:
        result = json.loads(handle_function_call(name, args, session_id="chat"))
        assert result["error_code"] == "realms_private_tool_required", result
    for name in ("realm", "realm_terminal", "realm_computer"):
        assert registry.get_entry(name) is not None
    config.write_text("plugins:\n  enabled: []\n  disabled: [hermes-realms]\n")
    for absent in (False, True):
        if absent:
            target.unlink()
        discover_plugins(force=True)
        for name in ("realm", "realm_terminal", "realm_computer"):
            assert registry.get_entry(name) is None
