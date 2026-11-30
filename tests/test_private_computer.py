"""Use an inert Unix-socket driver process, never the test host's display."""
import json
from pathlib import Path

import pytest
from realms_test_paths import runtime
from test_realms_target_selection import selected_service  # noqa: F401


def test_capture_binds_one_input_to_same_epoch(selected_service, monkeypatch, tmp_path):
    from tools import approval, approval_prompt
    service, owner, starts, record, persist, authority = selected_service
    contexts, tools = runtime('target_contexts'), runtime('private_tools')
    directory = tmp_path / 'gui'
    directory.mkdir(mode=0o700)
    driver = directory / 'private-driver'
    driver.write_text('''#!/usr/bin/python3
import base64,json,socket,sys,time
from pathlib import Path
args=sys.argv[1:]; verb=args[0]; endpoint=args[args.index('--socket')+1]
if verb=='serve':
 assert '--embedded' in args and args[args.index('--permission-mode')+1]=='standard'
 with Path(__file__).with_name('starts').open('a') as log: log.write('S')
 sock=socket.socket(socket.AF_UNIX); sock.bind(endpoint); sock.listen(); time.sleep(40)
elif verb=='status':
 if not Path(endpoint).is_socket(): sys.exit(1)
 print('{}')
elif verb=='call':
 assert Path(endpoint).is_socket(); name=args[1]; body=json.loads(args[2]); result={}
 if name=='get_desktop_state': result={'screenshot_png_b64':'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a4CEAAAAASUVORK5CYII='}
 elif name=='click':
  assert body['target']=={'kind':'desktop','display_id':'primary'}
  Path(__file__).with_name('effect').write_text(str(body['x']))
 print(json.dumps(result))
''')
    driver.chmod(0o700)
    launch = contexts.DriverLaunch(str(driver), str(directory), record['id'], True)
    monkeypatch.setitem(contexts._BUILDERS, 'realm', lambda *a: contexts.PrivateLaunch(computer_use=launch))
    monkeypatch.setattr(approval_prompt, 'request_elicitation_consent', lambda *a, **kw: pytest.fail('duplicate Realm approval'))
    monkeypatch.setattr(approval, 'request_tool_approval', lambda *a, **kw: {'approved': True})
    def call(action, **kw):
        return tools.execute(service, 'realm_computer', {'action':action, **kw}, session_id='parent')
    with pytest.raises(PermissionError, match='capture'):
        call('click', x=0, y=0)
    assert not (directory/'effect').exists()
    # A JSON string containing a data URL is not an image tool result.
    from hermes_cli.plugins import discover_plugins
    from model_tools import handle_function_call
    from realms_test_paths import install_user_plugin
    install_user_plugin(service.home)
    (service.home / 'config.yaml').write_text('plugins: {enabled: [hermes-realms]}')
    discover_plugins(force=True)
    image = handle_function_call('realm_computer', {'action': 'capture'}, session_id='parent')
    assert isinstance(image, dict) and image['_multimodal'] is True
    assert image['content'][1]['image_url']['url'].startswith('data:image/png;base64,')
    assert authority.acquire(record['id'], record['generation'], 'human')
    authority.release(record['id'], 'human')
    with pytest.raises((PermissionError, RuntimeError)):
        call('click', x=0, y=0)
    assert not (directory/'effect').exists()
    call('capture'); call('click', x=0, y=0)
    assert (directory/'effect').read_text() == '0'
    with pytest.raises(PermissionError, match='capture'):
        call('click', x=0, y=0)
    call('capture')
    assert call('click', x=0, y=0, capture_after=True)['_multimodal']
    before = (directory/'starts').read_bytes()
    assert call('scroll', direction='down', amount=3, capture_after=True)['_multimodal']
    call('click', x=0, y=0, button='right', click_count=2)
    assert (directory/'starts').read_bytes() == before
    # The same child session id may be continued. A prior incarnation's
    # capture cannot authorize the continued child's first input.
    from hermes_cli.plugins import get_plugin_manager
    hooks = get_plugin_manager()
    ids = dict(parent_session_id='parent', child_session_id='child')
    hooks.invoke_hook('subagent_start', **ids)
    child_capture = handle_function_call('realm_computer', {'action': 'capture'}, session_id='child')
    assert isinstance(child_capture, dict) and child_capture['_multimodal']
    hooks.invoke_hook('subagent_stop', **ids)
    hooks.invoke_hook('subagent_start', **ids)
    (directory/'effect').unlink()
    refused = handle_function_call('realm_computer', {'action': 'click', 'x': 0, 'y': 0}, session_id='child')
    assert 'capture' in json.loads(refused).get('error', '') and not (directory/'effect').exists()
