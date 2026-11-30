"""Explicit private operations. Never dispatch a stock device tool."""
import json

from .target_contexts import select_for
from .capture_result import Capture
from . import private_computer, private_jobs


def _schema(name, description, properties, required):
    return {'name': name, 'description': description, 'parameters': {
        'type': 'object', 'properties': properties, 'required': required,
        'additionalProperties': False}}


INPUT_FIELDS = {
    **{key: {'type': 'integer'} for key in sorted(private_computer.COORDS)},
    'button': {'enum': ['left', 'middle', 'right']}, 'click_count': {'enum': [1, 2]},
    'direction': {'enum': ['up','down','left','right']}, 'amount': {'type': 'integer', 'minimum': 1, 'maximum': 50},
    'text': {'type': 'string'}, 'key': {'type': 'string'}}
INPUT_ACTIONS = [action for action in private_computer.FIELDS if action != 'capture']
SCHEMAS = {
    'realm_terminal': _schema('realm_terminal', 'Run command on the selected private target (children inherit it); background=true returns job_id for action=poll/log/kill. No PTY or host fallback.', private_jobs.PROPERTIES, []),
    'realm_computer': _schema('realm_computer', 'Capture first. For a known sequence use action=batch, actions=[{action:click,x,y},{action:type,text},{action:key,key}]; one final screenshot. Only the first step may use the pointer. Inspect before uncertain input. No host fallback or blind replay. Captures may use configured auxiliary vision.', {
        'action': {'type': 'string', 'enum': [*private_computer.FIELDS, 'batch']},
        **INPUT_FIELDS,
        'capture_after': {'type':'boolean', 'description':'Return the screen after a single input.'},
        'actions': {'type':'array', 'minItems':1, 'maxItems':private_computer.MAX_BATCH,
                    'items': {'type':'object', 'properties': {'action':{'enum':INPUT_ACTIONS}, **INPUT_FIELDS},
                              'required':['action'], 'additionalProperties':False}}}, ['action']),
}


def _consent(session_id, owner, kind, args):
    from tools.approval_context import get_current_session_key, reset_current_session_key, set_current_session_key
    from tools.approval import check_all_command_guards, request_tool_approval
    # Keep the host's actual gateway approval queue. Plain CLI dispatch may
    # have no key yet; in that case bind this specific conversation.
    token = set_current_session_key(get_current_session_key(default='') or session_id)
    try:
        if 'command' in args:
            verdict = check_all_command_guards(args['command'], 'local', has_host_access=True)
            if verdict.get('approved') is not True:
                raise PermissionError('Hermes command policy did not approve this private command. Nothing ran.')
        elif args['action'] != 'capture' and not private_computer.bypass(session_id):
            reason = json.dumps({'conversation': owner, 'private_desktop': kind, 'operation': args}, ensure_ascii=True)
            verdict = request_tool_approval('realm_computer', reason, rule_key=f"realms:{kind}:{args['action']}:desktop")
            if verdict.get('approved') is not True:
                raise PermissionError('Private desktop input not approved. Nothing ran.')
    finally:
        reset_current_session_key(token)


def execute(service, name, args, *, session_id, task_id=None):
    if name == 'realm_terminal':
        # Every admitted terminal field is scalar. Keep exactly the values the
        # guards see, even if a dispatcher retains its mutable request dict.
        if not isinstance(args, dict):
            raise ValueError('Expected a private terminal request object')
        args = dict(args)
        command = private_jobs.validate(args)
        purpose = 'terminal'
    elif name == 'realm_computer':
        args = private_computer.freeze(args)
        purpose, command = 'cua', None
    else:
        raise ValueError('Unsupported private operation or arguments; no host fallback')
    if not session_id:
        raise PermissionError('A proven conversation is required')
    from contextlib import nullcontext
    identity = dict(session_id=session_id, task_id=task_id)
    owner, grant = service.owners.dispatch(**identity)

    def check_grant():
        if service.owners.dispatch(**identity) != (owner, grant):
            raise PermissionError("Delegation changed; request a fresh private operation")
    settings = kind = None
    if purpose == 'terminal':
        if command is None:
            return private_jobs.operate(service, args, owner, session_id, lambda: service.owners.dispatch(**identity) == (owner, grant))
        kind = service.kind(owner)
        settings = private_jobs.limits(service.home, args)
    selection = select_for(service, purpose, command=command, session_id=session_id, task_id=task_id)
    policy = private_computer.policy(session_id) if purpose == 'cua' else None
    operations = [{'command': command}] if purpose == 'terminal' else args.get('actions', [args])
    approved_kind = service.kind(owner)
    for operation in operations:
        _consent(session_id, owner, approved_kind, operation)
    # For a separate desktop, lock the parent before the child's target lock.
    # Stop/continuation and parent Disable must serialize with final dispatch.
    parent_guard = service.owners.activation_guard(grant[0]) if grant and grant[0] != owner else nullcontext()
    with service._lock, parent_guard:
        check_grant()
        selection.check()
        if settings is not None and service.kind(owner) != kind:
            raise PermissionError('Private terminal selection changed')
        lease = selection.realize(before_start=check_grant) if grant else selection.realize()
        def check():
            check_grant()
            selection.check()
            lease.check()
            if settings is not None and private_jobs.limits(service.home, args) != settings:
                raise PermissionError('Private terminal limits changed; request a fresh operation')
        check()
        with service.owners.activation_guard(owner):
            check()
            if purpose == 'cua':
                # Session IDs can survive a stop/continue cycle. Pixels from
                # one grant are not input authority for a later incarnation.
                if getattr(lease, 'frame_grant', None) != grant:
                    lease.frame = None
                    lease.frame_grant = grant
                from dataclasses import replace
                target = {"kind": lease.target_kind, "id": lease.target_id}
                result = private_computer.use(service, owner, session_id, lease, selection, args, policy, check_grant)
                return (replace(result, verified_target=target) if isinstance(result, Capture)
                        else {**result, 'verified_target': target})
            # The helper is inert until finish_launch checks the same selection
            # again and sends GO. No authority lock spans command completion.
            assert settings is not None
            job = private_jobs.prepare(service, lease, args, settings, owner, session_id, check,
                                       grant[0] if grant else owner)
    return private_jobs.finish_launch(service, job)
