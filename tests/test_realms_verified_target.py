from test_realms_subagents import child_api, selected_service

import pytest

pytestmark = pytest.mark.platforms("linux")


def test_child_observation_and_command_report_its_own_caller_and_target(child_api):
    _, _, call, hook, _ = child_api
    hook('subagent_start')
    status = call('child', 'realm', {'action': 'status'})
    assert status['session_id'] == 'child'
    result = call('child')
    assert result['output'] == 'child-output'
    assert result['verified_target'] == {'id': 'r-' + 'a' * 24, 'kind': 'realm'}
    hook('subagent_stop')
    assert 'verified_target' not in call('child')
