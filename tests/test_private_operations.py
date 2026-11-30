"""Per-action consent precedes allocation; replacement is not approval."""
import pytest

from realms_test_paths import runtime
from test_realms_target_selection import selected_service  # noqa: F401


@pytest.mark.parametrize('decision', ['accept', 'decline', 'revoke'])
def test_private_foreground_command(selected_service, monkeypatch, decision):
    from tools import approval_prompt
    service, owner, starts, record, persist, authority = selected_service
    calls = []
    def consent(message, description, **kwargs):
        assert 'printf' in message and not starts
        calls.append(message)
        if decision == 'revoke':
            service.owners.setup_generation(owner, revoke=True)
        return 'decline' if decision == 'decline' else 'accept'
    monkeypatch.setattr(approval_prompt, 'request_elicitation_consent', consent)
    private = runtime('private_tools')
    args = {'command': 'printf "%s" "${SSH_AUTH_SOCK-unset}"'}
    monkeypatch.setenv('SSH_AUTH_SOCK', '/foreign')
    if decision == 'accept':
        result = private.execute(service, 'realm_terminal', args, session_id='parent', task_id='task')
        assert result['output'] == 'unset' and result['exit_code'] == 0
        assert starts
    else:
        with pytest.raises((PermissionError, RuntimeError)):
            private.execute(service, 'realm_terminal', args, session_id='parent', task_id='task')
        assert not starts
    assert len(calls) == 1


def test_private_tool_does_not_accept_target_or_identity_arguments(selected_service):
    service, _, starts, *_ = selected_service
    for name, args in [('realm_terminal', {'command': 'true', 'background': True}),
                       ('realm_computer', {'action': 'capture', 'session_id': 'other'})]:
        with pytest.raises(ValueError):
            runtime('private_tools').execute(service, name, args, session_id='parent')
    assert not starts
