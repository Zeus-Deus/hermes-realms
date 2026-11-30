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
    # A shallow fork release reports its own Git tag, not the upstream base.
    from hermes_cli import plugins_manifest
    monkeypatch.setattr(plugins_manifest, 'running_hermes_version', lambda: '0.0.1')
    discover_plugins(force=True)
    from hermes_cli.plugins_discovery import collect_directory_manifests
    manifest, = (m for m in collect_directory_manifests() if m.name == 'hermes-realms')
    assert {'subagent_start', 'subagent_stop'} <= set(manifest.provides_hooks)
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
    assert json.loads(handle_function_call('realm', {'action': 'status'}, session_id='chat'))['kind'] == 'realm'
    service = load('integration').get_integration(home)
    manager.invoke_hook('on_session_open', session_id='other', reason='create', platform='cli')
    for identity in ({'task_id': 'known-task'}, {'session_id': 'other', 'stored_session_id': 'chat'}):
        owners.bind(session_id='other', task_id='known-task')
        result = service.execution_middleware(tool_name='read_file', args={}, next_call=lambda _: '{}', **identity)
        assert json.loads(result).get('error'), identity
    # Nested execute_code goes through the real stock RPC dispatch too.
    from tools.code_execution_rpc import _default_dispatch
    nested = _default_dispatch('nested-task', session_id='chat')
    for name, args in [('terminal', {'command':'true', 'target':'realm'}), ('computer_use', {'action':'capture'})]:
        assert json.loads(nested(name, args))['error_code'] == 'realms_private_tool_required'
    manager.invoke_hook('subagent_start', parent_session_id='chat', child_session_id='child')
    assert owners.delegated('child') == 'chat'
    manager.invoke_hook('post_compaction', session_id='compacted-child', old_session_id='child')
    assert owners.delegated('compacted-child') == 'chat'
    manager.invoke_hook('subagent_stop', parent_session_id='chat', child_session_id='compacted-child')
    for sid in ('child', 'compacted-child'):
        assert json.loads(handle_function_call('realm_terminal', {'command':'true'}, session_id=sid)).get('error')
    for name in ("realm", "realm_terminal", "realm_computer"):
        assert registry.get_entry(name) is not None
    config.write_text("plugins:\n  enabled: []\n  disabled: [hermes-realms]\n")
    for absent in (False, True):
        if absent:
            target.unlink()
        discover_plugins(force=True)
        for name in ("realm", "realm_terminal", "realm_computer"):
            assert registry.get_entry(name) is None


def test_model_cannot_mint_a_viewer_ticket_or_use_an_unadvertised_command(tmp_path, monkeypatch):
    from hermes_cli.plugins import discover_plugins, get_plugin_manager
    from model_tools import handle_function_call
    home = tmp_path / 'profile'
    install_user_plugin(home)
    monkeypatch.setenv('HERMES_HOME', str(home))
    (home/'config.yaml').write_text('plugins: {enabled: [hermes-realms]}')
    discover_plugins(force=True)
    get_plugin_manager().invoke_hook('on_session_open', session_id='chat', reason='create', platform='cli')
    load = runpy.run_path(str(PLUGIN_ROOT/'realms/_binding.py'))['load_runtime']
    service = load('integration').get_integration(home)
    seen = []
    for action in ('review', 'watch', 'shot'):
        monkeypatch.setitem(service._COMMANDS, action, lambda *a: seen.append(True) or {})
        result = json.loads(handle_function_call('realm', {'action': action}, session_id='chat'))
        assert result.get('error'), (action, result)
    assert not seen
