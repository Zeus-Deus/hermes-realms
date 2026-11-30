"""Explicit, foreground-only operations. Never dispatch a stock device tool."""
import json
import os
import selectors
import subprocess
import time

from .target_contexts import select_for
from . import private_computer


def _schema(name, description, properties, required):
    return {'name': name, 'description': description, 'parameters': {
        'type': 'object', 'properties': properties, 'required': required,
        'additionalProperties': False}}


SCHEMAS = {
    'realm_terminal': _schema('realm_terminal', 'Run a one-off foreground command on the selected private desktop after confirmation. No host fallback, PTY or background jobs.', {'command': {'type': 'string'}}, ['command']),
    'realm_computer': _schema('realm_computer', 'Capture the selected private desktop, then click, drag, type or press a key. A fresh capture is required before each input. No host fallback.', {
        'action': {'type': 'string', 'enum': list(private_computer.FIELDS)},
        **{key: {'type': 'integer'} for key in sorted(private_computer.COORDS)},
        'text': {'type': 'string'}, 'key': {'type': 'string'}}, ['action']),
}


def _consent(session_id, owner, kind, args):
    from tools.approval_context import reset_current_session_key, set_current_session_key
    from tools.approval_prompt import request_elicitation_consent
    token = set_current_session_key(session_id)
    try:
        if set(args) == {'command'}:
            from tools.approval import check_all_command_guards
            # Plugin-owned execution must not turn an operator deny into an
            # overridable question. Apply the stricter local policy to both
            # kinds, to the original command rather than a quoted launcher.
            verdict = check_all_command_guards(args['command'], 'local', has_host_access=True)
            if verdict.get('approved') is not True:
                raise PermissionError('Hermes command policy did not approve this private command. Nothing ran.')
        # JSON quoting makes newlines/control characters visible in the prompt.
        message = json.dumps({'conversation': owner, 'private_desktop': kind, 'operation': args}, ensure_ascii=True)
        if request_elicitation_consent(message, 'Allow this private Realm operation once?', surface='realms-operation') != 'accept':
            raise PermissionError('Realm operation not approved. Nothing ran.')
    finally:
        reset_current_session_key(token)


def _foreground(context, command, check):
    if not context.command_prefix:
        raise PermissionError('Private launcher unavailable')
    # The timeout runs inside the target, not just around the local SSH proxy.
    argv = [*context.command_prefix, '/usr/bin/timeout', '-k', '2', '30', '/bin/sh', '-c', command]
    check()
    child = subprocess.Popen(argv, cwd=context.backend_cwd or '/', env=dict(context.env_set),
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             start_new_session=True)
    output = bytearray()
    assert child.stdout is not None
    truncated = False
    try:
        end = time.monotonic() + 40
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout, selectors.EVENT_READ)
            while time.monotonic() < end:
                if not selector.select(min(0.5, max(0, end - time.monotonic()))):
                    continue
                data = os.read(child.stdout.fileno(), 65536)
                if not data:
                    break
                room = 65536 - len(output)
                truncated |= len(data) > room
                output.extend(data[:room])
            else:
                raise TimeoutError('Private command timed out; do not retry automatically')
        code = child.wait(timeout=max(0, end - time.monotonic()))
        check()
        return {'exit_code': code, 'output': output.decode(errors='replace'), 'truncated': truncated}
    finally:
        child.stdout.close()
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def execute(service, name, args, *, session_id, task_id=None):
    if name == 'realm_terminal' and set(args) == {'command'}:
        command = args['command']
        if not isinstance(command, str) or not command.strip() or len(command) > 12000 or '\0' in command:
            raise ValueError('Expected a nonempty foreground shell command (maximum 12000 characters)')
        purpose = 'terminal'
    elif name == 'realm_computer':
        private_computer.validate(args)
        purpose, command = 'cua', None
    else:
        raise ValueError('Unsupported private operation or arguments; no host fallback')
    if not session_id:
        raise PermissionError('A proven conversation is required')
    from contextlib import nullcontext
    identity = dict(session_id=session_id, task_id=task_id)
    owner, grant = service.owners.dispatch(**identity)

    def check_grant():
        if grant and service.owners.dispatch(**identity) != (owner, grant):
            raise PermissionError("Delegation changed; request a fresh private operation")
    selection = select_for(service, purpose, command=command, session_id=session_id, task_id=task_id)
    policy = private_computer.policy(session_id) if purpose == 'cua' else None
    _consent(session_id, owner, service.kind(owner), args)
    # For a separate desktop, lock the parent before the child's target lock.
    # Stop/continuation and parent Disable must serialize with final dispatch.
    parent_guard = service.owners.activation_guard(grant[0]) if grant and grant[0] != owner else nullcontext()
    with service._lock, parent_guard:
        check_grant()
        selection.check()
        lease = selection.realize(before_start=check_grant) if grant else selection.realize()
        def check():
            check_grant()
            selection.check()
            lease.check()
        check()
        with service.owners.activation_guard(owner):
            check()
            if purpose == 'cua':
                # Session IDs can survive a stop/continue cycle. Pixels from
                # one grant are not input authority for a later incarnation.
                if getattr(lease, 'frame_grant', None) != grant:
                    lease.frame = None
                    lease.frame_grant = grant
                return private_computer.use(service, owner, session_id, lease, selection, args, policy)
            from .viewer_state import ControlAuthority
            with ControlAuthority.agent_dispatch(service.home / 'realms/viewer'):
                return _foreground(lease.context, command, check)
