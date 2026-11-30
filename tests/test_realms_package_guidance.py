"""Doctor and refused setup give the same *manual* package recovery."""
import json
import platform
import shutil

import pytest
from test_realms_vm_release_pin import load

pytestmark = pytest.mark.platforms('linux')


@pytest.mark.parametrize('os_id,like,expected', [
    ('omarchy', 'arch', 'pacman -S --needed bubblewrap glib2 xorg-xwayland'),
    ('arch', '', 'pacman -S --needed bubblewrap glib2 xorg-xwayland'),
    ('ubuntu', 'debian', 'apt-get install bubblewrap libglib2.0-bin xwayland'),
    ('debian', '', 'apt-get install bubblewrap libglib2.0-bin xwayland'),
    ('alpine', '', None),
])
def test_regular_doctor_and_setup_error(tmp_path, monkeypatch, capsys, os_id, like, expected):
    integration = load('integration')
    monkeypatch.setattr(platform, 'freedesktop_os_release', lambda: {'ID': os_id, 'ID_LIKE': like})
    missing = ['Xwayland', 'bwrap', 'gdbus']
    monkeypatch.setattr(shutil, 'which', lambda name: None if name in missing else '/usr/bin/' + name)
    import os
    access = os.access
    monkeypatch.setattr(os, 'access', lambda path, mode: True if 'at-spi' in str(path) else access(path, mode))
    monkeypatch.setattr(load('manager'), 'scope_info', lambda _: {})
    service = integration.RealmIntegration(tmp_path / 'profile')
    owner = service.bind(session_origin='fresh', session_id='setup-owner', task_id='setup-task')
    service.owners.set_mode(owner, 'ask')
    assert load('cli').main(['--home', str(service.home), 'doctor']) == 1
    report = json.loads(capsys.readouterr().out)
    assert not report['ok'] and not report['driver_ready'] and not report['systemd_user']
    guidance = report['package_guidance']
    assert guidance['command'] == expected
    assert sorted(guidance['missing']) == sorted(missing)
    with pytest.raises(integration.SetupError) as err:
        service.command('on', session_id='setup-owner', task_id='setup-task')
    text = str(err.value)
    assert 'sudo' not in text and 'hermes realms install-driver' in text
    if expected:
        assert expected in text
    else:
        assert all(name in text for name in missing) and 'package manager' in text
        assert guidance['packages'] == ['bubblewrap', 'glib', 'xwayland']
        assert all(pkg in text for pkg in guidance['packages'])
        assert 'pacman -S' not in text and 'apt-get install' not in text
    assert service.owners.mode(owner, 'realm') == 'ask'


@pytest.mark.parametrize('os_id,expected', [('arch', 'pacman -S --needed openssh qemu-full'),
                                             ('ubuntu', 'apt-get install openssh-client qemu-system-x86 qemu-utils')])
def test_vm_doctor_and_setup_error(tmp_path, monkeypatch, os_id, expected):
    import os
    monkeypatch.setattr(platform, 'freedesktop_os_release', lambda: {'ID': os_id})
    monkeypatch.setattr(shutil, 'which', lambda name: None if name in ('ssh','scp','qemu-system-x86_64','qemu-img') else '/usr/bin/' + name)
    access = os.access
    monkeypatch.setattr(os, 'access', lambda path, mode: True if 'OVMF' in str(path) else access(path, mode))
    home = tmp_path / 'profile'
    doctor = load('vm_manager').VmManager(home).doctor()
    assert not doctor['ok'] and not doctor['base_image']['present']
    assert doctor['package_guidance']['command'] == expected
    message = load('integration').vm_setup_status(home)['message']
    assert expected in message and 'hermes realms vm install' in message and 'sudo' not in message
