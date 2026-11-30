"""Human control and background requests fence the plugin-owned command path."""
import shlex
import pytest
from realms_test_paths import runtime
from test_realms_target_selection import selected_service  # noqa: F401


@pytest.mark.parametrize('transition', ['unchanged', 'takeover', 'handback'])
@pytest.mark.parametrize('background', [False, True])
def test_private_command_epoch(selected_service, monkeypatch, tmp_path, transition, background):
    service, owner, starts, record, persist, authority = selected_service
    from tools import approval
    marker = tmp_path / 'effect'
    persist()
    prompts = []
    def consent(*args, **kw):
        prompts.append(True)
        if transition != 'unchanged':
            assert authority.acquire(record['id'], record['generation'], 'human')
            if transition == 'handback':
                authority.release(record['id'], 'human')
        return {'approved': True}
    monkeypatch.setattr(approval, 'check_all_command_guards', consent)
    args: dict = {'command': 'touch ' + shlex.quote(str(marker))}
    if background:
        args['background'] = True
    tools = runtime('private_tools')
    if transition != 'unchanged':
        with pytest.raises((ValueError, PermissionError, RuntimeError)):
            tools.execute(service, 'realm_terminal', args, session_id=owner)
        assert not marker.exists()
    elif background:
        import time
        handle = tools.execute(service, 'realm_terminal', args, session_id=owner)['job_id']
        for _ in range(50):
            if tools.execute(service, 'realm_terminal', {'action': 'poll', 'job_id': handle}, session_id=owner)['status'] == 'exited':
                break
            time.sleep(.02)
        assert marker.is_file()
    else:
        assert tools.execute(service, 'realm_terminal', args, session_id=owner)['exit_code'] == 0
        assert marker.is_file()
    assert prompts == [True]
