"""Owner preparation and first-use answers on the official command/tool surfaces."""
import json
from threading import Event

from realms_test_paths import runtime
from test_realms_slash_summary import LIVE, realm


def test_prepare_installs_driver_even_when_packages_need_an_admin(tmp_path, monkeypatch, capsys):
    import platform
    monkeypatch.setattr(platform, 'freedesktop_os_release', lambda: {'ID':'debian'})
    monkeypatch.setattr(runtime('prerequisites'), 'native_tools', lambda: {'bwrap': None})
    calls = []
    monkeypatch.setattr(runtime('install_driver'), 'install', lambda *, home, progress: calls.append(home))
    assert runtime('cli').main(['--home', str(tmp_path), 'setup']) == 1
    assert calls == [tmp_path]
    result = capsys.readouterr()
    assert 'apt-get install' in result.out + result.err


def test_owner_setup_is_async_single_flight_and_not_a_model_action(realm, monkeypatch):
    entered, finish = Event(), Event()
    def install(*, home, progress):
        entered.set(); assert finish.wait(5)
    monkeypatch.setattr(runtime('install_driver'), 'install', install)
    assert realm.tool(action='setup').get('error')
    try:
        started = json.loads(realm.slash('setup'))
        assert started['state'] == 'running' and entered.wait(2)
        assert realm.tool(action='status')['preparation']['state'] == 'running'
        assert 'error' in json.loads(realm.slash('setup'))
    finally:
        finish.set()


def test_selection_returns_scoped_diagnostics(realm, monkeypatch):
    service = realm.service
    def start(owner):
        realm.go_live(); return {'id': LIVE}
    monkeypatch.setattr(service, 'ready', start)
    monkeypatch.setattr(service.manager, 'env', lambda rid: {'DISPLAY': ':8', 'WAYLAND_DISPLAY':'private', 'HOME':'/private/home', 'SECRET':'omit'})
    result = realm.tool(action='on')
    assert result['active_target'] == {'kind':'realm', 'id':LIVE}
    diag = result['environment']
    assert diag['HOME'] == '/private/home' and diag['WAYLAND_DISPLAY'] == 'private'
    assert diag['USER'] and diag['DISPLAY'] == ':8' and 'SECRET' not in diag
    assert '/realm watch' in result['watch']['local'] and result['setup']['ready']


def test_doctor_names_optional_vm_before_use(tmp_path, capsys):
    runtime('cli').main(['--home', str(tmp_path), 'doctor'])
    result = capsys.readouterr()
    assert json.loads(result.out)['vm_setup']['ready'] is False
    assert 'hermes realms setup --vm' in result.err


def test_unready_before_request_in_optional_footer():
    item = runtime('footer').describe({'requested': False, 'mode': 'host', 'vm_setup': {'ready':False}, 'setup': {'ready':False}})
    assert 'hermes realms setup' in item['label'] and 'Omarchy' in item['label'] and not item['actions']


def test_vm_install_reports_live_download_bytes(tmp_path, monkeypatch):
    prep = runtime('preparation')
    from types import SimpleNamespace
    installed = False
    updates = []
    observed = Event()
    def install(**kwargs):
        nonlocal installed
        iso = tmp_path / 'iso'
        iso.mkdir()
        (iso / 'omarchy-4.1.0.iso.part').write_bytes(b'x' * 4096)
        assert observed.wait(1), updates
        installed = True
    def progress(line):
        updates.append(line)
        if '4096 bytes' in line:
            observed.set()
    monkeypatch.setattr(prep, 'PROGRESS_INTERVAL', .01, raising=False)
    monkeypatch.setattr(prep, 'Manager', lambda _: SimpleNamespace(doctor=lambda: {
        'ok': True, 'driver_ready': True, 'package_guidance': {'command': None, 'missing': []}}))
    monkeypatch.setattr(prep, 'VmManager', lambda _: SimpleNamespace(data=tmp_path, install_base=install,
        doctor=lambda: {'ok': installed, 'base_install_ready': not installed}))
    prep.prepare(tmp_path, True, progress)
    assert updates[-1] == 'Ready'
