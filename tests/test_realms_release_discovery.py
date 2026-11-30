"""Exercise discovery against a disposable HTTP origin, never GitHub or KVM."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest
from test_realms_vm_release_pin import load, rig, A

pytestmark = pytest.mark.platforms("linux")


def row(tag, *, draft=False, prerelease=False):
    return dict(tag_name=tag, draft=draft, prerelease=prerelease)


@pytest.fixture
def origin():
    paths, heads = [], {}
    entries = [row('v4.0.2'), row('4.0.10'), row('v4.1.0'), row('v9.0.0', draft=True),
               row('v10.0.0', prerelease=True), row('v80.0.0-rc1'), row('../99.0.0')]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            parts = urlsplit(self.path)
            paths.append(('GET', parts.path))
            assert parts.path == '/releases'
            args = parse_qs(parts.query)
            size, page = int(args['per_page'][0]), int(args['page'][0])
            data = json.dumps(entries[(page - 1) * size:page * size]).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(data)

        def do_HEAD(self):
            paths.append(('HEAD', self.path))
            if heads.get(self.path) == 'disconnect':
                self.close_connection = True
                return
            self.send_response(heads.get(self.path, 404))
            self.end_headers()

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}', entries, heads, paths
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize('status', [200, 403, 429, 500, 404, 'disconnect'])
def test_select_newest_stable_complete_pair_or_stop(origin, status):
    url, entries, heads, paths = origin
    # Make the newest pair cross a page boundary. An incomplete newer release
    # and a lower-numbered complete pair must not hide it.
    entries[:0] = [row('v1.0.0')] * 100
    for version in ('4.0.2', '4.0.10', '4.1.0'):
        heads[f'/omarchy-{version}.iso'] = 200
    heads['/omarchy-4.1.0.iso.sig'] = status
    heads['/omarchy-4.0.10.iso.sig'] = 200
    discover = load('vm_release').newest_signed_release
    if status in {200, 404}:
        expected = '4.1.0' if status == 200 else '4.0.10'
        assert discover(releases=url + '/releases', images=url) == expected
    else:
        with pytest.raises((OSError, ValueError)):
            discover(releases=url + '/releases', images=url)
    probes = [p for method, p in paths if method == 'HEAD']
    assert probes == ['/omarchy-4.1.0.iso', '/omarchy-4.1.0.iso.sig'] + (
        ['/omarchy-4.0.10.iso', '/omarchy-4.0.10.iso.sig'] if status == 404 else [])


def test_missing_iso_is_skipped_but_no_pair_is_an_error(origin):
    url, entries, heads, paths = origin
    entries[:] = [row('v4.0.3'), row('4.0.2')]
    heads['/omarchy-4.0.3.iso.sig'] = 200
    heads['/omarchy-4.0.2.iso'] = 200
    with pytest.raises(ValueError, match='ISO and a signature'):
        load('vm_release').newest_signed_release(releases=url + '/releases', images=url)
    assert [p for method, p in paths if method == 'HEAD'] == [
        '/omarchy-4.0.3.iso', '/omarchy-4.0.2.iso', '/omarchy-4.0.2.iso.sig']


def test_cli_exact_signed_version(rig, monkeypatch):
    manager, home = rig
    monkeypatch.setattr(load('vm_manager'), 'VmManager', lambda _: manager)
    assert load('cli').main(['vm', 'install', '--version', A]) == 0
    assert manager.base_status()['iso'] == f'omarchy-{A}.iso'
    assert 'latest' not in (home / 'effects').read_text()


@pytest.mark.parametrize('signed', [False, True])
def test_local_iso_also_requires_signature_and_never_deletes_user_file(rig, signed):
    manager, home = rig
    local = home / 'local.iso'
    local.write_bytes(b'local input')
    if signed:
        local.with_suffix('.iso.sig').write_bytes(b'invalid signature')
        (home / 'bad-signature').touch()
    with pytest.raises(load('vm_manager').VmError, match='install failed'):
        manager.install_base(iso=local)
    assert local.read_bytes() == b'local input'
    assert not manager.base_status()['present']
    assert 'prepared' not in (home / 'effects').read_text()


def test_signed_local_cli_input_is_data_even_when_its_name_starts_with_dash(rig, monkeypatch):
    manager, home = rig
    monkeypatch.chdir(home)
    local = home / '-image.iso'
    local.write_bytes(b'local input')
    local.with_suffix('.iso.sig').write_bytes(b'test signature')
    monkeypatch.setattr(load('vm_manager'), 'VmManager', lambda _: manager)
    assert load('cli').main(['vm', 'install', '--iso=-image.iso']) == 0
    effects = (home / 'effects').read_text()
    assert f'--verify {local}.sig {local}' in effects
    assert 'latest' not in effects and 'download ' not in effects
    assert manager.base_status()['iso'] == '-image.iso'


def test_auto_receipt_uses_selected_iso_not_unrelated_cache(rig):
    manager, _ = rig
    cache = manager.data / 'iso'
    cache.mkdir(parents=True)
    (cache / 'omarchy-9.9.9.iso').touch()
    assert manager.install_base()['iso'] == 'omarchy-4.0.3.iso'


def test_unpinned_custom_installer_cannot_bypass_verification(rig):
    from dataclasses import replace
    manager, _ = rig
    manager.config = replace(manager.config, vm=replace(manager.config.vm, omarchy_vm_path='/bin/true'))
    with pytest.raises(load('vm_manager').VmError, match='vendored'):
        manager.install_base()
