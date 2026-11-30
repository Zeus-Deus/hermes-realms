"""Private terminal behavior on an inert launcher with real Linux descendants."""
from pathlib import Path
import shlex
import threading
import time

import pytest
from realms_test_paths import runtime
from test_realms_target_selection import selected_service  # noqa: F401
from test_realms_subagents import child_api  # noqa: F401


@pytest.fixture
def terminal(selected_service, monkeypatch):
    from tools import approval_prompt
    service, owner, *_ = selected_service
    service.owners.set_mode(owner, 'realm')
    monkeypatch.setattr(approval_prompt, 'request_elicitation_consent', lambda *args, **kw: 'accept')
    def run(session_id='parent', **args):
        return runtime('private_tools').execute(service, 'realm_terminal', args, session_id=session_id)
    return run


def until(fn, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := fn():
            return result
        time.sleep(.025)
    raise AssertionError('condition did not become true before deadline')


def test_kill_ack_reaps_detached_descendant_not_another_job(terminal, tmp_path):
    marker = tmp_path / 'descendant'
    command = 'setsid /bin/sh -c ' + shlex.quote(f'echo $$ > {marker}; exec sleep 15') + ' & printf attached; wait'
    other = terminal(command='sleep 15', background=True)['job_id']
    job = terminal(command=command, background=True)['job_id']
    try:
        pid = until(lambda: marker.exists() and marker.read_text().strip())
        assert until(lambda: terminal(action='log', job_id=job)['output']) == 'attached'
        assert terminal(action='kill', job_id=job)['status'] == 'killed'
        assert not Path(f'/proc/{pid}').exists()
        assert terminal(action='poll', job_id=other)['status'] == 'running'
    finally:
        terminal(action='kill', job_id=other)


def test_stale_log_and_other_chat_are_refused(terminal, selected_service):
    service, owner, starts, record, _, authority = selected_service
    job = terminal(command='printf private', background=True)['job_id']
    until(lambda: terminal(action='poll', job_id=job)['status'] == 'exited')
    service.bind(session_origin='fresh', session_id='other')
    with pytest.raises((PermissionError, RuntimeError)):
        terminal('other', action='log', job_id=job)
    assert authority.acquire(record['id'], record['generation'], 'human')
    authority.release(record['id'], 'human')
    for action in ('poll', 'log', 'kill'):
        with pytest.raises((PermissionError, RuntimeError)):
            terminal(action=action, job_id=job)
    assert len(starts) == 1


def test_foreground_wait_does_not_block_control_or_leak_output_after_handback(terminal, selected_service, tmp_path):
    service, owner, starts, record, _, authority = selected_service
    started, finish = tmp_path / 'started', tmp_path / 'finish'
    outcome = []
    def run():
        try:
            outcome.append(terminal(command=f'touch {started}; while ! test -f {finish}; do sleep .02; done; printf secret'))
        except Exception as exc:
            outcome.append(exc)
    thread = threading.Thread(target=run)
    thread.start()
    try:
        until(started.exists)
        assert service._lock.acquire(timeout=.5), 'service lock held while command runs'
        service._lock.release()
        assert authority.acquire(record['id'], record['generation'], 'human')
        authority.release(record['id'], 'human')
    finally:
        finish.touch()
        thread.join(5)
    assert len(outcome) == 1 and isinstance(outcome[0], (PermissionError, RuntimeError))


def test_profile_deadline_workdir_and_bounded_head_tail(terminal, selected_service, tmp_path):
    service = selected_service[0]
    (service.home / 'config.yaml').write_text('terminal: {timeout: 1}\ntool_output: {max_bytes: 90}\n')
    cwd = tmp_path / 'space in directory'
    cwd.mkdir()
    result = terminal(command="printf 'head\\033[31m'; printf '%04000d' 0; printf 'tail\\033[0m'", workdir=str(cwd))
    assert result['output'].startswith('head') and result['output'].endswith('tail')
    assert '\x1b' not in result['output'] and len(result['output'].encode()) <= 90 and result['truncated']
    assert terminal(command='pwd', workdir=str(cwd))['output'].strip() == str(cwd)
    assert terminal(command='sleep 4; printf late')['exit_code'] == 124
    assert terminal(command='sleep 1.1; printf ready', timeout=3)['output'] == 'ready'


def test_guest_job_requires_a_target_reaping_receipt(terminal, selected_service, tmp_path):
    service, owner, starts, record, *_ = selected_service
    service.owners.set_kind(owner, 'omarchy-vm')
    record.update(id='v-' + 'a' * 24, compute_generation='c' * 32)
    with pytest.raises(ValueError, match='PTY'):
        terminal(command='true', pty=True)
    assert not starts
    job = terminal(command='printf guest; exec sleep 15', background=True, workdir=str(tmp_path))['job_id']
    assert until(lambda: terminal(action='log', job_id=job).get('output')) == 'guest'
    assert terminal(action='kill', job_id=job)['status'] == 'killed'


def test_kind_race_cannot_admit_background_to_guest(terminal, selected_service, monkeypatch):
    service, owner, starts, record, *_ = selected_service
    jobs = runtime('private_jobs')
    real_limits = jobs.limits
    def kind_changes(*args):
        value = real_limits(*args)
        service.owners.set_kind(owner, 'omarchy-vm')
        record.update(id='v-' + 'a' * 24, compute_generation='c' * 32)
        return value
    monkeypatch.setattr(jobs, 'limits', kind_changes)
    with pytest.raises((PermissionError, RuntimeError), match='guest|changed'):
        terminal(command='printf wrong_kind', background=True)
    assert not starts


def test_readable_overflow_pages_and_secret_redaction(terminal, selected_service):
    service = selected_service[0]
    (service.home / 'config.yaml').write_text('tool_output: {max_bytes: 17}\n')
    text = 'λ😀' * 40
    result = terminal(command='printf %s ' + shlex.quote(text))
    offset = 0
    pages = []
    while offset is not None:
        page = terminal(action='log', job_id=result['job_id'], offset=offset)
        pages.append(page['output'])
        assert len(page['output'].encode()) <= 17
        offset = page['next_offset']
    assert ''.join(pages) == text
    (service.home / 'config.yaml').write_text('tool_output: {max_bytes: 256}\n')
    secret = 'sk-' + 'AbC9' * 12
    protected = terminal(command='printf %s ' + secret)
    assert secret not in protected['output'] and secret[:10] not in protected['output']


def test_clean_transport_exit_without_target_receipt_is_not_success(terminal, selected_service, tmp_path, monkeypatch):
    import sys
    service, owner, _, record, *_ = selected_service
    service.owners.set_kind(owner, 'omarchy-vm')
    record.update(id='v-' + 'a' * 24, compute_generation='c' * 32)
    proxy = tmp_path / 'drop_receipt.py'
    # Real byte relay, not a simulated job or a fabricated acknowledgement.
    proxy.write_text("import os, subprocess, sys\np = subprocess.Popen(sys.argv[1:], stderr=subprocess.PIPE)\n"
                     "os.write(2, p.stderr.readline())\nos.write(2, p.stderr.readline())\np.stderr.read()\nsys.exit(p.wait())")
    contexts = runtime('target_contexts')
    monkeypatch.setitem(contexts._BUILDERS, 'omarchy-vm', lambda *args: contexts.PrivateLaunch(
        command_prefix=(sys.executable, str(proxy)), env_set={'HOME': str(tmp_path)}, backend_cwd='/'))
    marker = tmp_path / 'executed'
    with pytest.raises(RuntimeError, match='not be verified'):
        terminal(command=f'touch {marker}')
    assert marker.exists()


def test_revoking_lease_drains_tree_and_forgets_handle(terminal, selected_service, tmp_path):
    service, owner, *_ = selected_service
    marker = tmp_path / 'revoked'
    job = terminal(command=f'echo $$ > {marker}; exec sleep 15', background=True)['job_id']
    pid = until(lambda: marker.exists() and marker.read_text().strip())
    with service._lock:
        runtime('target_contexts').release_targets(service, owner)
    until(lambda: not Path(f'/proc/{pid}').exists())
    with pytest.raises(PermissionError):
        terminal(action='log', job_id=job)


def test_backend_death_closes_job_channel_and_reaps_orphan(tmp_path):
    import subprocess
    import sys
    from realms_test_paths import PLUGIN_ROOT
    # The intermediate dispatch process deliberately exits without running
    # any Python cleanup. Only the kernel closing its write fd revokes this job.
    marker = tmp_path / 'orphan'
    command = 'setsid /bin/sh -c ' + shlex.quote(f'echo $$ > {marker}; exec sleep 15') + ' & exit 0'
    dispatcher = """
import os, subprocess, sys, time
p = subprocess.Popen(sys.argv[1:-1], stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                     stdout=subprocess.DEVNULL, bufsize=0)
assert p.stderr.readline() == b'n ready\\n'
p.stdin.write(b'G')
assert p.stderr.readline() == b'n started\\n'
end = time.monotonic() + 4
while not os.path.exists(sys.argv[-1]) and time.monotonic() < end:
    time.sleep(.01)
os._exit(0 if os.path.exists(sys.argv[-1]) else 1)
"""
    subprocess.run([sys.executable, '-c', dispatcher, sys.executable, '-I', '-S',
                    str(PLUGIN_ROOT / 'realms/job_worker.py'), 'n', '12', 'background',
                    str(tmp_path), command, str(marker)], check=True, timeout=6)
    pid = marker.read_text().strip()
    assert pid.isdecimal()
    until(lambda: not Path(f'/proc/{pid}').exists())


def test_options_cannot_bypass_original_command_deny(terminal, selected_service):
    service, owner, starts, *_ = selected_service
    (service.home / 'config.yaml').write_text('approvals: {mode: "off", deny: ["printf forbidden"]}\n')
    with pytest.raises(PermissionError, match='command policy'):
        terminal(command='printf forbidden', background=True, timeout=2)
    assert not starts


def test_log_authority_does_not_survive_profile_limit_change(terminal, selected_service):
    service = selected_service[0]
    job = terminal(command='printf lots-of-private-text', background=True)['job_id']
    until(lambda: terminal(action='poll', job_id=job)['status'] == 'exited')
    (service.home / 'config.yaml').write_text('tool_output: {max_bytes: 2}\n')
    with pytest.raises((PermissionError, RuntimeError), match='changed'):
        terminal(action='log', job_id=job)


def test_registered_job_handle_stays_with_issuing_child_grant(child_api, tmp_path):
    service, mgr, call, hook, starts = child_api
    marker = tmp_path / 'child-job'
    hook('subagent_start')
    launched = call('child', args={'command': f'echo $$ > {marker}; printf mine; exec sleep 15', 'background': True})
    handle = launched['job_id']
    pid = until(lambda: marker.exists() and marker.read_text().strip())
    log = {'action': 'log', 'job_id': handle}
    assert until(lambda: call('child', args=log).get('output')) == 'mine'
    assert call('parent', args=log).get('error')
    hook('subagent_stop')
    hook('subagent_start')
    assert call('child', args=log).get('error')
    until(lambda: not Path(f'/proc/{pid}').exists())


def test_mutated_request_cannot_replace_the_checked_command(selected_service, terminal, monkeypatch, tmp_path):
    from tools import approval
    service, owner, *_ = selected_service
    marker = tmp_path / 'not-approved'
    args = {'command': 'printf original', 'timeout': 3}
    check = approval.check_all_command_guards
    def after_guard(command, *a, **kw):
        verdict = check(command, *a, **kw)
        args['command'] = f'touch {marker}'
        return verdict
    monkeypatch.setattr(approval, 'check_all_command_guards', after_guard)
    result = runtime('private_tools').execute(service, 'realm_terminal', args, session_id='parent')
    assert result['output'] == 'original' and not marker.exists()
