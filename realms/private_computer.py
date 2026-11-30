"""Lease-scoped private driver. No default socket, machine-wide daemon or input retry."""
import base64
import hashlib
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import secrets
import signal
import struct
import subprocess
import tempfile
import time

from .vm_cua import _private_directory
from .capture_result import Capture


FIELDS = {'capture': (), 'click': ('x', 'y'), 'type': ('text',), 'key': ('key',),
          'drag': ('from_x', 'from_y', 'to_x', 'to_y'), 'scroll': ('direction',)}
COORDS = {'x', 'y', 'from_x', 'from_y', 'to_x', 'to_y'}


MAX_BATCH = 8


def freeze(args):
    if not isinstance(args, dict):
        raise ValueError('Expected a private desktop request')
    args = dict(args)
    if args.get('action') != 'batch':
        validate(args)
        return args
    steps = args.get('actions')
    if set(args) != {'action', 'actions'} or not isinstance(steps, list) or not 1 <= len(steps) <= MAX_BATCH:
        raise ValueError('A batch needs 1–8 input actions')
    frozen = []
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError('Expected an input action')
        step = dict(step)
        validate(step)
        if step['action'] == 'capture' or 'capture_after' in step:
            raise ValueError('A batch captures only at the end')
        if frozen and step['action'] not in ('key', 'type'):
            raise ValueError('Only the first batch action may use the pointer; inspect another frame first')
        frozen.append(step)
    return {'action': 'batch', 'actions': frozen}


def validate(args):
    action = args.get('action')
    optional = {'click': {'button', 'click_count'}, 'scroll': {'amount'}}.get(action, set())
    if action != 'capture':
        optional = optional | {'capture_after'}
    if (action not in FIELDS or not set(FIELDS[action]) <= args.keys()
            or args.keys() - {'action', *FIELDS[action]} - optional):
        raise ValueError('Unsupported private desktop action or arguments')
    if (type(args.get('capture_after', False)) is not bool or args.get('button', 'left') not in ('left','middle','right')
            or type(args.get('click_count', 1)) is not int or args.get('click_count', 1) not in (1, 2)
            or type(args.get('amount', 3)) is not int or not 1 <= args.get('amount', 3) <= 50
            or args.get('direction', 'down') not in ('up','down','left','right')):
        raise ValueError('Invalid private input options')
    for k in FIELDS[action]:
        v = args[k]
        if k in COORDS:
            if type(v) is not int or not 0 <= v < 8192:
                raise ValueError('Invalid screen coordinate')
        elif not isinstance(v, str) or not 0 < len(v) <= (64 if k == 'key' else 2048) or '\0' in v:
            raise ValueError('Invalid keyboard input')


def bypass(session_id):
    from tools.approval import is_approval_bypass_active_for_session
    from tools.approval_context import get_current_session_key
    key = get_current_session_key(default='')
    return is_approval_bypass_active_for_session(session_id) or bool(key and is_approval_bypass_active_for_session(key))


def policy(session_id):
    from hermes_cli.config import load_config_readonly
    cfg = load_config_readonly().get('computer_use', {})
    mode = cfg.get('permission_mode', 'standard')
    if mode not in ('standard', 'bounded'):
        raise PermissionError('Unsupported computer use policy')
    manifest = cfg.get('capability_manifest')
    data = None
    if manifest:
        path = Path(manifest).expanduser()
        if not path.is_absolute() or not path.is_file():
            raise PermissionError('A readable absolute capability manifest is required')
        with path.open('rb') as stream:
            data = stream.read(1024 * 1024 + 1)
        if not data or len(data) > 1024 * 1024:
            raise PermissionError('Invalid capability manifest')
    elif mode == 'bounded':
        raise PermissionError('Bounded computer use requires a capability manifest')
    return ('unrestricted' if bypass(session_id) else mode), data


def _image(reply):
    b64 = reply.get('screenshot_png_b64')
    if not isinstance(b64, str) or len(b64) > 24 * 1024 * 1024:
        raise ValueError('Driver did not return bounded inline pixels')
    data = base64.b64decode(b64, validate=True)
    if data[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR':
        raise ValueError('Not a private PNG screenshot')
    width, height = struct.unpack('>II', data[16:24])
    if not 0 < width <= 8192 or not 0 < height <= 8192:
        raise ValueError('Invalid capture size')
    return (width, height), data


def use(service, owner, session_id, lease, selection, args, approved_policy, check_grant):
    from .viewer_state import ControlAuthority
    launch = lease.context.computer_use
    if not launch:
        raise PermissionError('No private computer-use launcher')
    runtime = _private_directory(launch.runtime_dir)
    binary = Path(launch.driver_command)
    if binary.parent != runtime or binary.resolve(strict=True) != binary:
        raise PermissionError('Driver launcher is not in the private runtime')
    endpoint = runtime / ('hc-' + secrets.token_hex(6) + '.sock')
    env = {**lease.context.env_set, 'PATH': '/usr/bin:/bin', 'CUA_DRIVER_RS_TELEMETRY_ENABLED': '0'}
    mode, data = approved_policy
    epoch = ControlAuthority.read_agent_epoch(service.home / 'realms/viewer', launch.session_name)
    batch = args['action'] == 'batch'
    steps = args['actions'] if batch else ([] if args['action'] == 'capture' else [args])
    inputs = bool(steps)
    def check():
        check_grant(); lease.check(); selection.check()
        if policy(session_id) != approved_policy:
            raise PermissionError('Computer-use policy changed; approve a fresh request')
    check()
    desktop = launch.desktop_attestor() if launch.desktop_attestor else (env.get('DISPLAY'), env.get('WAYLAND_DISPLAY'))
    previous = lease.frame
    lease.frame = None  # any failed or ambiguous request disarms input
    binding = (epoch, desktop, session_id, approved_policy)
    if inputs:
        if previous is None or previous[0] != binding:
            raise PermissionError('A fresh private capture is required before input')
        width, height = previous[1]
        if any(step[k] >= (width if k.endswith('x') else height) for step in steps for k in COORDS & step.keys()):
            raise ValueError('Coordinate is outside the captured screen')
    key = binding, getattr(lease, 'frame_grant', None)
    cached = lease.driver
    if cached and (cached[0] != key or cached[1].poll() is not None):
        lease.close_driver()
        if inputs:
            raise PermissionError('Private driver changed; capture before input')
    if lease.driver is None:
        lifetime = _driver(binary, runtime, endpoint, mode, data, launch, env)
        server, common = lifetime.__enter__()
        lease.driver = (key, server, common, lifetime)
    _, server, common, _ = lease.driver
    try:
        def call(name, body):
            check()
            if server.poll() is not None:
                raise RuntimeError('Private driver stopped')
            result = subprocess.run([str(binary), 'call', name, json.dumps(body), *common],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    cwd=runtime, env=env, timeout=15, check=True)
            reply = json.loads(result.stdout)
            if not isinstance(reply, dict) or reply.get('error') or reply.get('isError') or reply.get('is_error'):
                raise RuntimeError('Private driver refused; do not replay input')
            return reply
        def attest():
            check()
            if launch.desktop_attestor and launch.desktop_attestor() != desktop:
                raise PermissionError('Guest desktop changed')
        for step in steps:
            with ControlAuthority.agent_dispatch(service.home / 'realms/viewer'):
                attest()
                name = {'key': 'press_key', 'type': 'type_text'}.get(step['action'], step['action'])
                body = {k: step[k] for k in FIELDS[step['action']]}
                if name == 'click':
                    body['button'] = step.get('button', 'left')
                    if step.get('click_count') == 2:
                        name = 'double_click'
                if name == 'scroll':
                    body['amount'] = step.get('amount', 3)
                call(name, {**body, 'target': {'kind': 'desktop', 'display_id': 'primary'}, 'session': launch.session_name})
                check()
        if inputs and not batch and not args.get('capture_after'):
            return {'action': args['action'], 'message': 'Input sent. Capture to verify the effect.'}
        with ControlAuthority.agent_dispatch(service.home / 'realms/viewer'):
            attest()
            call('set_config', {'session': launch.session_name, 'key': 'capture_scope', 'value': 'desktop'})
            size, pixels = _image(call('get_desktop_state', {'session': launch.session_name}))
            check()
            # As on stock Hermes, omit up to two identical frames. Never
            # share that observation across a grant, control epoch or session.
            identity = key, hashlib.sha256(pixels).digest()
            last, streak = lease.last_capture or (None, 0)
            repeats = streak + 1 if identity == last and streak < 2 else 0
            result = Capture.save(service.home, size, pixels, unchanged=bool(repeats))
            lease.last_capture = (identity, repeats) if result.path else None
            lease.frame = (binding, size) if result.path else None
            return result
    except Exception as exc:
        lease.close_driver()
        if batch:
            raise RuntimeError(f'Batch stopped: {exc}. Some input may have landed; capture before doing more, do not replay.') from exc
        raise
    except BaseException:
        lease.close_driver()
        raise


@contextmanager
def _driver(binary, runtime, endpoint, mode, data, launch, env):
    common = ['--socket', str(endpoint)]
    flags = ['--embedded', *common, '--no-permissions-gate', '--permission-mode', mode]
    if mode == 'unrestricted':
        flags.append('--dangerously-bypass-approvals')
    if launch.no_overlay:
        flags.append('--no-overlay')
    elif launch.theme:
        flags.extend(['--cursor-theme', launch.theme])
    # The driver is never permitted to look for a system service. Its outer
    # deadline also bounds orphan lifetime if the backend exits ungracefully.
    with ExitStack() as stack:
        if data is not None:
            with tempfile.NamedTemporaryFile(dir=runtime, prefix='hc-manifest-', suffix='.json', delete=False) as manifest:
                stack.callback(Path(manifest.name).unlink, missing_ok=True)
                manifest.write(data)
            flags += ['--capability-manifest', manifest.name, '--approve-capability-manifest']
        server = subprocess.Popen(['/usr/bin/timeout', '-k', '3', '45', str(binary), 'serve', *flags],
                                  env=env, cwd=runtime, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            until = time.monotonic() + 12
            while server.poll() is None and time.monotonic() < until:
                status = subprocess.run([str(binary), 'status', *common], env=env, cwd=runtime,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4)
                if status.returncode == 0:
                    break
                time.sleep(.1)
            else:
                raise RuntimeError('Private driver did not become ready')
            yield server, common
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    os.killpg(server.pid, signal.SIGKILL)
                    server.wait()
            if endpoint.is_socket():
                endpoint.unlink(missing_ok=True)
