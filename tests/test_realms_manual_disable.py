"""An explicit session Disable outranks automatic agent activation."""
import json

import pytest
from test_realms_permission_transition import registered  # noqa: F401


@pytest.mark.platforms("linux")
@pytest.mark.parametrize("kind", ["realm", "omarchy-vm"])
def test_registered_agent_cannot_clear_disable_but_manual_reenable_can(registered, monkeypatch, kind):
    from hermes_cli.middleware import run_tool_execution_middleware
    from hermes_cli.plugins import get_plugin_command_handler
    from tools.registry import registry

    service, manager = registered
    module = manager._plugins["hermes-realms"].module.plugin
    integration = module._load_runtime("integration")
    assert service.manager.config.default_mode == "host"
    command = get_plugin_command_handler("realm")
    tool = registry.get_entry("realm", scope=manager.scope_key).handler
    starts = []
    monkeypatch.setattr(integration, "setup_status", lambda **kw: {"ready": True})
    monkeypatch.setattr(integration, "vm_setup_status", lambda *a: {"ready": True})
    monkeypatch.setattr(service, "ready", lambda owner: starts.append(owner))
    monkeypatch.setattr(service, "status", lambda owner, *, session_id: {
        "mode": service.owners.mode(owner, service.manager.config.default_mode),
        "kind": service.kind(owner),
    })
    owner, peer = "disabled-owner", "ordinary-peer"
    for sid in (owner, peer):
        manager.invoke_hook("on_session_open", session_id=sid, reason="create", platform="desktop")
    assert json.loads(command("off --json", session_id=owner))["mode"] == "host"
    generation = service.owners.setup_generation(owner)
    result = json.loads(tool(
        {"action": "on", "kind": kind}, session_id=owner, _agent=False,
    ))
    assert "disabled" in result.get("error", "").lower(), result
    assert starts == []
    reopened = integration.OwnershipStore(service.home, readonly=True)
    assert reopened.mode(owner, None) == "host"
    assert reopened.setup_generation(owner) == generation
    assert reopened.requested_kind(owner) is None
    for name in ("terminal", "read_file", "clarify"):
        assert run_tool_execution_middleware(name, {}, lambda args: "ordinary", session_id=owner) == "ordinary"
    assert json.loads(tool({"action": "on", "kind": "realm"}, session_id=peer))["mode"] == "realm"
    assert reopened.mode(owner, None) == "host"
    assert json.loads(command("on " + kind + " --json", session_id=owner))["mode"] == "realm"
    assert reopened.kind(owner, None) == kind
    assert not json.loads(tool({"action": "on", "kind": kind}, session_id=owner)).get("error")
