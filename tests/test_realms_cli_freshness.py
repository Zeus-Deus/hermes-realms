"""Use only the release's trusted opening event to distinguish fresh from resumed."""
import json
import pytest
from realms_test_paths import install_user_plugin, runtime


@pytest.mark.parametrize('kind', ['create', 'resume', 'unknown', 'first-turn-only', 'unbound'])
def test_open_reason_before_ordinary_execution(tmp_path, monkeypatch, kind):
    from hermes_cli.plugins import discover_plugins, get_plugin_manager
    from model_tools import handle_function_call
    from tools.registry import registry
    home = tmp_path / 'profile'
    install_user_plugin(home)
    monkeypatch.setenv('HERMES_HOME', str(home))
    (home/'config.yaml').write_text('plugins: {enabled: [hermes-realms]}')
    discover_plugins(force=True)
    manager = get_plugin_manager()
    effects = []
    registry.register(name='ordinary_fixture', toolset='test', schema={'name': 'ordinary_fixture', 'parameters': {'type':'object'}},
                      handler=lambda args, **kw: effects.append(True) or '{}')
    if kind not in ('first-turn-only', 'unbound'):
        manager.invoke_hook('on_session_open', reason=kind, session_id='chat', platform='cli')
    if kind != 'unbound':
        manager.invoke_hook('on_session_start', session_id='chat')
    result = json.loads(handle_function_call('ordinary_fixture', {}, session_id='chat'))
    assert effects == ([True] if kind == 'create' else []), result
    if kind not in ('unbound', 'create'):
        # A later empty-history create indication cannot erase an existing hold.
        manager.invoke_hook('on_session_open', reason='create', session_id='chat', platform='cli')
        assert runtime('integration').get_integration(home).owners.permission('chat')['state'] == 'legacy-pending'
    assert not list((home/'realms').glob('[rv]-*.json'))
