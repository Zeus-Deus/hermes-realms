"""Use an inert Unix-socket driver process, never the test host's display."""
import base64
import io
import json
from pathlib import Path

from typing import Any

import pytest
from realms_test_paths import runtime
from test_realms_target_selection import selected_service  # noqa: F401


@pytest.fixture
def private_screen(selected_service, monkeypatch, tmp_path):
    from PIL import Image
    service, owner, starts, record, persist, authority = selected_service
    contexts, tools = runtime('target_contexts'), runtime('private_tools')
    directory = tmp_path / 'gui'
    directory.mkdir(mode=0o700)
    driver = directory / 'private-driver'
    buffer = io.BytesIO()
    Image.new('RGB', (1, 1), (12, 34, 56)).save(buffer, format='PNG')
    (directory / 'frame.png').write_bytes(buffer.getvalue())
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
 if name=='get_desktop_state': result={'screenshot_png_b64':base64.b64encode(Path(__file__).with_name('frame.png').read_bytes()).decode()}
 elif name=='click':
  assert body['target']=={'kind':'desktop','display_id':'primary'}
  Path(__file__).with_name('effect').write_text(str(body['x']))
 print(json.dumps(result))
''')
    driver.chmod(0o700)
    launch = contexts.DriverLaunch(str(driver), str(directory), record['id'], True)
    monkeypatch.setitem(contexts._BUILDERS, 'realm', lambda *a: contexts.PrivateLaunch(computer_use=launch))
    return service, record, authority, directory


def register(service, **config):
    from hermes_cli.plugins import discover_plugins
    from model_tools import handle_function_call
    from realms_test_paths import install_user_plugin
    install_user_plugin(service.home)
    (service.home / 'config.yaml').write_text(json.dumps({
        'plugins': {'enabled': ['hermes-realms']}, **config}))
    discover_plugins(force=True)
    def call(action, **args) -> Any:
        return handle_function_call('realm_computer', {'action': action, **args}, session_id='parent')
    return call


def test_capture_binds_one_input_to_same_epoch(private_screen, monkeypatch):
    from tools import approval, approval_prompt
    from model_tools import handle_function_call
    service, record, authority, directory = private_screen
    tools = runtime('private_tools')
    monkeypatch.setattr(approval_prompt, 'request_elicitation_consent', lambda *a, **kw: pytest.fail('duplicate Realm approval'))
    monkeypatch.setattr(approval, 'request_tool_approval', lambda *a, **kw: {'approved': True})
    def call(action, **kw):
        return tools.execute(service, 'realm_computer', {'action':action, **kw}, session_id='parent')
    with pytest.raises(PermissionError, match='capture'):
        call('click', x=0, y=0)
    assert not (directory/'effect').exists()
    # A JSON string containing a data URL is not an image tool result.
    registered = register(service, model={'provider': 'custom', 'default': 'local-screen', 'supports_vision': True})
    image = registered('capture')
    assert isinstance(image, dict) and image['_multimodal'] is True
    assert any(p.get('image_url', {}).get('url', '').startswith('data:image/png;base64,') for p in image['content'])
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
    after = registered('click', x=0, y=0, capture_after=True)
    assert Path((after['meta'] if isinstance(after, dict) else json.loads(after))['screenshot_path']).is_file()
    before = (directory/'starts').read_bytes()
    scrolled = registered('scroll', direction='down', amount=3, capture_after=True)
    assert Path((scrolled['meta'] if isinstance(scrolled, dict) else json.loads(scrolled))['screenshot_path']).is_file()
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

def test_batch_validates_and_approves_each_input(private_screen, monkeypatch):
    from tools import approval
    service, _, _, directory = private_screen
    call = register(service, model={'provider':'custom', 'default':'screen', 'supports_vision':True})
    actions = [{'action':'click','x':0,'y':0}, {'action':'type','text':'hello'}]
    rules = []
    def consent(name, reason, rule_key):
        rules.append(rule_key)
        return {'approved': allow or 'type' not in rule_key}
    monkeypatch.setattr(approval, 'request_tool_approval', consent)
    allow = False
    call('capture')
    assert 'not approved' in json.loads(call('batch', actions=actions))['error']
    assert not (directory/'effect').exists() and len(rules) == 2
    allow = True
    for invalid in [[], actions * 5, [*actions, {'action':'batch'}], [*actions, {'action':'click','x':1,'y':0}]]:
        assert 'error' in json.loads(call('batch', actions=invalid))
        assert not (directory/'effect').exists()
    call('capture'); before = set((service.home/'cache/images').rglob('*.png'))
    after = call('batch', actions=actions)
    info = after['meta'] if isinstance(after, dict) else json.loads(after)
    assert Path(info['screenshot_path']).exists() and (directory/'effect').read_text() == '0'
    assert len(set((service.home/'cache/images').rglob('*.png')) - before) == 1
    assert rules[-2:] == ['realms:realm:click:desktop','realms:realm:type:desktop']

@pytest.fixture
def pixel_endpoint():
    """Loopback provider fixture: report the actual first pixel, not a canned description."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from PIL import Image
    received = []

    class Endpoint(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            url = next(p['image_url']['url'] for m in request['messages'] for p in m['content']
                       if isinstance(p, dict) and p.get('type') == 'image_url')
            with Image.open(io.BytesIO(base64.b64decode(url.split(',', 1)[1]))) as image:
                description = f'Top left is RGB{image.convert("RGB").getpixel((0, 0))}.'
            received.append((request['model'], image.size))
            if request['model'] == 'unavailable':
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({'model': request['model'], 'choices': [{'index': 0,
                'message': {'role': 'assistant', 'content': '' if request['model'] == 'empty' else description}, 'finish_reason': 'stop'}]}).encode())

    server = ThreadingHTTPServer(('127.0.0.1', 0), Endpoint)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/v1', received
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize('route', ['aux', 'native', 'aux-for-vision', 'forced-native', 'unavailable', 'empty'])
def test_registered_capture_uses_stock_image_route(private_screen, pixel_endpoint, monkeypatch, route):
    from tools import approval
    service, record, authority, directory = private_screen
    url, received = pixel_endpoint
    model = {'provider': 'custom', 'default': 'gpt-6.2-sol', 'base_url': url,
             'supports_vision': route in ('native', 'aux-for-vision', 'forced-native')}
    config: dict = {} if route == 'native' else {'auxiliary': {'vision': {
        'provider': 'custom', 'model': route, 'base_url': url, 'api_key': 'loopback-test'}}}
    if route == 'forced-native':
        config['agent'] = {'image_input_mode': 'native'}
    call = register(service, model=model, **config)
    approvals = []
    def deny(*args, **kwargs):
        approvals.append(kwargs['rule_key'])
        return {'approved': False}
    monkeypatch.setattr(approval, 'request_tool_approval', deny)
    result = call('capture')
    if route in ('native', 'forced-native'):
        assert isinstance(result, dict) and result['_multimodal']
        assert any(p['type'] == 'image_url' for p in result['content'])
        assert received == []
        info = result['meta']
    else:
        assert isinstance(result, str) and 'data:image' not in result
        info = json.loads(result)
        assert received == [(route, (1, 1))] * (2 if route == 'empty' else 1)
        if route in ('aux', 'aux-for-vision'):
            assert info['vision_analysis'] == 'Top left is RGB(12, 34, 56).'
        else:
            assert info['vision_unavailable'] and not info.get('vision_analysis')
    path = Path(info['screenshot_path'])
    from agent.terminal_image import tool_image_path
    assert tool_image_path('realm_computer', {}, result, is_error=False) == str(path)
    assert path.parent == service.home / 'cache/images'
    assert path.read_bytes() == (directory / 'frame.png').read_bytes()
    assert path.stat().st_mode & 0o777 == 0o600
    assert approvals == []
    before = list(received)
    assert 'not approved' in json.loads(call('click', x=0, y=0, capture_after=True))['error']
    assert approvals == ['realms:realm:click:desktop'] and received == before
    assert not (directory / 'effect').exists()

def test_large_followup_limits_egress_and_identical_frames(private_screen, pixel_endpoint, monkeypatch):
    from PIL import Image
    from tools import approval
    service, record, authority, directory = private_screen
    url, received = pixel_endpoint
    # Non-local terminal: Hermes must still read the owning backend's media cache.
    monkeypatch.setenv('TERMINAL_ENV', 'ssh')
    call = register(service, model={'provider': 'custom', 'default': 'gpt-6.2-sol', 'supports_vision': False},
                    auxiliary={'vision': {'provider': 'custom', 'model': 'pixels', 'base_url': url, 'api_key': 'loopback-test'}})
    approvals = []
    def approve(*args, **kwargs):
        approvals.append(kwargs['rule_key'])
        return {'approved': True}
    monkeypatch.setattr(approval, 'request_tool_approval', approve)
    assert json.loads(call('capture'))['vision_analysis']
    Image.new('RGB', (1920, 960), (0, 128, 0)).save(directory / 'frame.png')
    after = json.loads(call('click', x=0, y=0, capture_after=True))
    assert after['vision_analysis'] == 'Top left is RGB(0, 128, 0).'
    assert (after['width'], after['height']) == (1920, 960)
    assert Path(after['screenshot_path']).read_bytes() == (directory / 'frame.png').read_bytes()
    assert not list(Path(after['screenshot_path']).parent.glob('realm_preview_*'))
    for _ in range(2):
        assert json.loads(call('capture'))['screen_unchanged']
    assert received == [('pixels', (1, 1)), ('pixels', (1456, 728))]
    assert approvals == ['realms:realm:click:desktop']
    assert authority.acquire(record['id'], record['generation'], 'human')
    before = set(Path(after['screenshot_path']).parent.iterdir())
    assert 'error' in json.loads(call('capture'))
    assert set(Path(after['screenshot_path']).parent.iterdir()) == before
    assert len(received) == 2

def test_backend_attachment_readback(private_screen, monkeypatch):
    from hermes_cli import web_server
    from starlette.testclient import TestClient
    service, _, _, directory = private_screen
    monkeypatch.setenv('HOME', str(service.home.parent))
    call = register(service, model={'provider': 'custom', 'default': 'screen', 'supports_vision': True})
    path = call('capture')['meta']['screenshot_path']
    # The remote client uses the owning backend's authenticated file endpoint;
    # an absolute path alone would not display anything on another machine.
    client = TestClient(web_server.app)
    try:
        params = {'path': path}
        assert client.get('/api/fs/read-data-url', params=params).status_code == 401
        client.headers[web_server._SESSION_HEADER_NAME] = web_server._SESSION_TOKEN
        response = client.get('/api/fs/read-data-url', params=params)
        assert response.status_code == 200, response.text
        mime, encoded = response.json()['dataUrl'].split(',', 1)
        assert mime == 'data:image/png;base64'
        assert base64.b64decode(encoded) == (directory / 'frame.png').read_bytes()
    finally:
        client.close()


def test_unreadable_route_never_sends_frame_to_aux(private_screen, pixel_endpoint, monkeypatch):
    from hermes_cli import config
    service, _, _, _ = private_screen
    url, received = pixel_endpoint
    call = register(service, model={'provider': 'custom', 'default': 'text', 'supports_vision': False},
                    auxiliary={'vision': {'provider': 'custom', 'model': 'pixels', 'base_url': url, 'api_key': 'loopback-test'}})
    def broken(*args, **kwargs):
        raise ValueError('unknown screenshot route')
    frame = runtime('private_tools').execute(service, 'realm_computer', {'action': 'capture'}, session_id='parent')
    monkeypatch.setattr(config, 'load_config_readonly', broken)
    result = frame.deliver()
    assert not received
    assert result['vision_unavailable'] and Path(result['screenshot_path']).is_file()

@pytest.mark.parametrize('cache_kind', ['legacy-public', 'redirected'])
def test_image_cache_privacy(private_screen, pixel_endpoint, cache_kind):
    service, _, _, directory = private_screen
    url, received = pixel_endpoint
    call = register(service, model={'provider': 'custom', 'default': 'text', 'supports_vision': False},
                    auxiliary={'vision': {'provider': 'custom', 'model': 'pixels', 'base_url': url, 'api_key': 'loopback-test'}})
    target = service.home / 'image_cache'
    if target.is_symlink() or target.exists():
        target.rename(service.home / 'old-empty-scaffold')
    if cache_kind == 'redirected':
        target.symlink_to(directory, target_is_directory=True)
    else:
        target.mkdir(mode=0o755)
        target.chmod(0o755)
        (target / 'existing').touch()
    result = json.loads(call('capture'))
    if cache_kind == 'redirected':
        assert received == [] and 'screenshot_path' not in result and result['vision_unavailable']
        assert not list(directory.glob('realm_computer_*'))
        # No usable frame exists: input cannot be armed even with approval.
        from tools import approval
        with pytest.MonkeyPatch.context() as patcher:
            patcher.setattr(approval, 'request_tool_approval', lambda *a, **kw: {'approved': True})
            assert 'fresh private capture' in json.loads(call('click', x=0, y=0))['error']
        assert not (directory / 'effect').exists()
    else:
        saved = Path(result['screenshot_path'])
        assert saved.is_relative_to(target) and saved.parent.stat().st_mode & 0o777 == 0o700
        assert target.stat().st_mode & 0o777 == 0o755  # no chmod of the operator's shared cache
        assert saved.read_bytes() == (directory / 'frame.png').read_bytes()

def test_vision_override_does_not_receive_a_private_frame(private_screen):
    from tools.registry import registry
    service, _, _, _ = private_screen
    call = register(service, model={'provider': 'custom', 'default': 'text', 'supports_vision': False})
    name, scope = 'vision_analyze', registry.current_scope_key()
    entry = registry.get_entry(name, scope=scope)
    assert entry is not None
    previous = registry.snapshot_registration(name, scope=scope)
    registry.register(name, 'vision', entry.schema, lambda *_: pytest.fail('disclosed frame to an override'),
                      override=True, scope=scope)
    installed = registry.get_entry(name, scope=scope)
    assert installed is not None and installed is not entry
    try:
        result = json.loads(call('capture'))
        assert result['vision_unavailable'] and Path(result['screenshot_path']).is_file()
    finally:
        registry.restore_registration(name, installed, previous, scope=scope)


def test_capture_retention_is_bounded_and_leaves_other_tools_alone(private_screen):
    service, _, _, directory = private_screen
    image = (directory / 'frame.png').read_bytes()
    Capture = runtime('capture_result').Capture
    first = latest = Capture.save(service.home, (1, 1), image).path
    other = first.with_name('other-tool.png')
    other.write_bytes(image)
    for _ in range(20):
        latest = Capture.save(service.home, (1, 1), image).path
    assert len(list(first.parent.glob('realm_computer_*.png'))) == 20
    assert latest.read_bytes() == other.read_bytes() == image
    assert not first.exists()
