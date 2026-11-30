"""Information a conversation needs before choosing or reporting a target."""
import json

import pytest
from realms_test_paths import runtime
from test_realms_slash_summary import LIVE, realm

pytestmark = pytest.mark.platforms('linux')


def test_vm_preflight_does_not_initialize_storage(tmp_path):
    profile = tmp_path / 'unused'
    result = runtime('integration').vm_setup_status(profile)
    assert not result['ready'] and 'hermes realms vm install' in result['message']
    assert not profile.exists()


def test_status_is_passive_and_explains_both_choices_to_the_human(realm, monkeypatch):
    service = realm.service
    def forbidden(*args):
        pytest.fail('status reconciled compute')
    monkeypatch.setattr(service.manager, '_reconcile_locked', forbidden)
    line = realm.slash('status')
    assert 'Regular:' in line and 'Omarchy VM:' in line and 'cli-chat' in line
    assert '/realm watch' in line and 'hermes realms view' in line
    assert service._vm is None and not (service.home / 'realms/viewer').exists()


def test_held_chat_can_inspect_prerequisites_without_granting_a_target(realm):
    service = realm.service
    held = service.bind(session_id='before-upgrade')
    status = service.status(held, session_id='before-upgrade')
    assert status['permission']['state'] == 'legacy-pending'
    assert status['setup']['ready'] and status['vm_setup']['ready']
    assert status['active_target'] is None and status['selected_kind'] is None
    assert service.owners.permission(held)['state'] == 'legacy-pending'


def test_status_before_selection_and_after_failed_switch(realm, monkeypatch):
    integration = runtime('integration')
    vm = {'ready': False, 'message': 'Run hermes realms vm install'}
    monkeypatch.setattr(integration, 'vm_setup_status', lambda home: vm)
    status = realm.tool(action='status')
    assert status['vm_setup'] == vm and status['setup']['ready']
    assert status['selected_kind'] is None and status['active_target'] is None
    monkeypatch.setattr(realm.service, 'ready', lambda owner: realm.go_live())
    assert realm.tool(action='on')['selected_kind'] == 'realm'
    assert 'error' in realm.tool(action='on', kind='omarchy-vm')
    status = realm.tool(action='status')
    assert status['session_id'] == 'cli-chat' and status['profile_home'] == str(realm.service.home)
    assert status['selected_kind'] == 'realm' and status['failed_requested_kind'] == 'omarchy-vm'
    assert status['active_target'] == {'kind': 'realm', 'id': LIVE}
    assert '/realm watch' in status['watch']['local'] and 'composer' in status['watch']['local']
    assert 'SSH' in status['watch']['remote'] and 'hermes realms view' in status['watch']['remote']
    assert '#ticket=' not in json.dumps(status)
    assert all(word in status['regular_isolation'] for word in ('filesystem', 'kernel', 'network', 'TMPDIR', '/tmp'))


def test_unsuccessful_request_matching_default_is_not_selected(realm, monkeypatch):
    service = realm.service
    realm.ready['value'] = False
    assert 'error' in realm.tool(action='on')
    realm.ready['value'] = True  # installing later is not a successful selection
    status = runtime('integration').RealmIntegration(service.home).status('cli-chat')
    assert status['selected_kind'] is None and status['failed_requested_kind'] == 'realm'
    assert not status['active_target']
    assert 'starts when needed' not in realm.slash('status')
