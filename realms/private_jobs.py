"""Backend-local job capabilities. Never import or dispatch the host process tool."""
from contextlib import nullcontext
import contextvars
import os
from pathlib import Path
import re
import secrets
import selectors
import subprocess
import threading
import time

from .viewer_state import ControlAuthority


PROPERTIES = {
    'command': {'type': 'string'},
    'background': {'type': 'boolean', 'description': 'Returns a private job_id; guest termination requires a guest supervisor receipt.'},
    'timeout': {'type': 'integer', 'minimum': 1, 'description': 'Deadline in target seconds.'},
    'workdir': {'type': 'string', 'description': 'Absolute directory inside the target, for this command only.'},
    'action': {'type': 'string', 'enum': ['poll', 'log', 'kill']},
    'job_id': {'type': 'string'},
    'offset': {'type': 'integer', 'minimum': 0, 'description': 'Byte offset in the retained, redacted log.'},
}
MAX_LOG = 1_048_576
CAPACITY = 24
RETENTION = 300
UNCERTAIN = 'Private job termination could not be verified in the target. Inspect or stop the Realm; do not retry automatically.'


def validate(args):
    if 'action' in args:
        fields = {'action', 'job_id'}
        if (args['action'] not in ('poll', 'log', 'kill') or not fields <= args.keys()
                or set(args) - fields - ({'offset'} if args['action'] == 'log' else set())
                or not isinstance(args['job_id'], str) or not re.fullmatch('[a-f0-9]{32}', args['job_id'])
                or type(args.get('offset', 0)) is not int or args.get('offset', 0) < 0):
            raise ValueError('Invalid private job operation')
        return None
    if 'pty' in args:
        raise ValueError('Private PTY/input is unavailable; interactive input lacks per-command authorization')
    command = args.get('command')
    if (set(args) - {'command', 'background', 'workdir', 'timeout'} or not isinstance(command, str)
            or not command.strip() or len(command) > 12000 or '\0' in command
            or type(args.get('background', False)) is not bool):
        raise ValueError('Invalid private command or arguments')
    if 'workdir' in args:
        path = args['workdir']
        if not isinstance(path, str) or not path.startswith('/') or '\0' in path or len(path) > 4096:
            raise ValueError('Expected an absolute target workdir')
    if 'timeout' in args and (type(args['timeout']) is not int or args['timeout'] <= 0):
        raise ValueError('Expected a positive timeout in seconds')
    return command


def limits(home, args):
    import yaml
    try:
        with (home / 'config.yaml').open(encoding='utf-8') as stream:
            config = yaml.safe_load(stream) or {}
    except FileNotFoundError:
        config = {}
    def positive(value):
        if isinstance(value, bool) or not str(value).isascii() or not str(value).isdecimal() or int(value) < 1:
            raise ValueError('Invalid private terminal timeout or output limit')
        return int(value)
    timeout = positive(args.get('timeout', config.get('terminal', {}).get('timeout', os.environ.get('TERMINAL_TIMEOUT', 180))))
    ceiling = positive(os.environ.get('TERMINAL_MAX_FOREGROUND_TIMEOUT', 600))
    if timeout > (86400 if args.get('background') else min(86400, ceiling)):
        raise ValueError('Private command exceeds configured deadline ceiling; use a bounded background job')
    inline = positive(config.get('tool_output', {}).get('max_bytes', 50_000))
    return timeout, min(MAX_LOG, inline)


class Window:
    """Drain everything, keep only the first and last half-window in memory."""
    def __init__(self):
        self.head, self.tail = bytearray(), bytearray()
        self.total = 0

    def append(self, chunk):
        self.total += len(chunk)
        n = min(len(chunk), MAX_LOG // 2 - len(self.head))
        self.head.extend(chunk[:n])
        self.tail.extend(chunk[n:])
        del self.tail[:max(0, len(self.tail) - MAX_LOG // 2)]

    def snapshot(self):
        gap = b'\n[private log retention limit]\n' if self.total > MAX_LOG else b''
        return bytes(self.head) + gap + self.tail


def clip(data, limit):
    if len(data) <= limit:
        return data
    marker = b'\n[...]\n' if limit >= 12 else b''
    available = limit - len(marker)
    first = available // 2
    return data[:first] + marker + data[-(available-first):]


class Job:
    def __init__(self, context, args, settings, owner, session_id, check, parent, guest, target):
        if not context.command_prefix:
            raise PermissionError('Private launcher unavailable')
        self.timeout, self.inline = settings
        self.owner, self.session, self.check, self.parent = owner, session_id, check, parent
        self.id, self.nonce = secrets.token_hex(16), secrets.token_hex(16)
        self.target = target
        self.command = args['command']
        self.background = args.get('background', False)
        self.ready, self.launched, self.finished = threading.Event(), threading.Event(), threading.Event()
        self.lock = threading.Lock()
        self.window = Window()
        self.started = self.cancelled = False
        self.ended = None
        self.status = 'starting'
        self.code = None
        worker = Path(__file__).with_name('job_worker.py').read_text(encoding='utf-8')
        argv = [*context.command_prefix, '/usr/bin/python3', '-I', '-S', '-c', worker, self.nonce,
                str(self.timeout), 'background' if self.background else 'foreground', args.get('workdir', '~' if guest else ''), self.command]
        self.child = subprocess.Popen(argv, cwd=context.backend_cwd or '/', env=dict(context.env_set),
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      start_new_session=True, bufsize=0)
        assert self.child.stdin and self.child.stdout and self.child.stderr
        self.control, self.stdout, self.protocol = self.child.stdin, self.child.stdout, self.child.stderr
        try:
            ctx = contextvars.copy_context()
            threading.Thread(target=ctx.run, args=(self._monitor,), daemon=True, name='realm-job').start()
        except BaseException:
            self.cancel()  # No GO byte; no command can have run.
            self.child.kill()
            self.child.wait()
            self.stdout.close()
            self.protocol.close()
            raise

    def cancel(self):
        with self.lock:
            self.cancelled = True
            self.control.close()  # target-side reaper sees EOF even on backend process exit

    def go(self):
        with self.lock:
            if self.cancelled or not self.ready.is_set() or self.status != 'ready':
                raise RuntimeError('Private supervisor is unavailable; command not admitted')
            self.started = True
            self.control.write(b'G')
        # Hold dispatch authority through fork, not through command completion.
        if not self.launched.wait(2):
            raise RuntimeError(UNCERTAIN)

    def _monitor(self):
        until = time.monotonic() + 15 + self.timeout
        last_check = 0
        receipt = None
        lines = b''
        try:
            with selectors.DefaultSelector() as sel:
                for pipe in (self.stdout, self.protocol):
                    sel.register(pipe, selectors.EVENT_READ)
                while sel.get_map():
                    if time.monotonic() > until:
                        raise TimeoutError(UNCERTAIN)
                    for key, _ in sel.select(.2):
                        chunk = os.read(key.fd, 65536)
                        if not chunk:
                            sel.unregister(key.fd)
                        elif key.fileobj is self.stdout:
                            with self.lock:
                                self.window.append(chunk)
                        else:
                            lines += chunk
                            if len(lines) > 2048:
                                raise RuntimeError(UNCERTAIN)
                            while b'\n' in lines:
                                line, lines = lines.split(b'\n', 1)
                                parts = line.decode('ascii').split()
                                if parts == [self.nonce, 'ready'] and not self.ready.is_set():
                                    with self.lock:
                                        self.status = 'ready'
                                        self.ready.set()
                                elif parts == [self.nonce, 'started'] and self.started and not self.launched.is_set():
                                    self.status = 'running'
                                    self.launched.set()
                                elif (len(parts) == 4 and parts[:2] == [self.nonce, 'done'] and self.launched.is_set()
                                      and parts[2] in ('exited', 'killed', 'timed_out') and receipt is None):
                                    receipt = parts[2], int(parts[3])
                                else:
                                    raise RuntimeError(UNCERTAIN)
                    if self.launched.is_set() and not self.cancelled and time.monotonic() - last_check >= 1:
                        last_check = time.monotonic()
                        try:
                            self.check()
                        except Exception:
                            self.cancel()
                    if self.cancelled:
                        until = min(until, time.monotonic() + 5)
            if self.child.wait(timeout=3) != 0 or receipt is None or lines:
                raise RuntimeError(UNCERTAIN)
            self.status, self.code = receipt
        except Exception:
            # Ending a local launcher, especially SSH, is NOT a termination receipt.
            self.status = 'unverified'
        finally:
            self.cancel()
            if self.child.poll() is None:
                self.child.terminate()
                try:
                    self.child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.child.kill()
                    self.child.wait()
            self.stdout.close()
            self.protocol.close()
            self.ended = time.monotonic()
            self.finished.set()
            self.ready.set()

    def snapshot(self, action, offset=None):
        if self.status == 'unverified':
            raise RuntimeError(UNCERTAIN)
        result = {'status': self.status, 'exit_code': self.code, 'verified_target': self.target}
        if action != 'foreground':
            result['job_id'] = self.id
        if action in ('log', 'foreground'):
            from agent.redact import redact_terminal_output
            from tools.ansi_strip import strip_ansi
            with self.lock:
                raw, total = self.window.snapshot(), self.window.total
            data = redact_terminal_output(strip_ansi(raw.decode(errors='replace')), self.command, force=True).encode()
            if offset is not None:
                end = min(len(data), offset + self.inline)
                while end > offset and end < len(data) and data[end] & 0xC0 == 0x80:
                    end -= 1
                if end == offset < len(data):
                    raise ValueError('Configured byte cap is smaller than the next log character')
                result['output'] = data[offset:end].decode(errors='ignore')
                result['next_offset'] = end if end < len(data) else None
            else:
                result['output'] = clip(data, self.inline).decode(errors='ignore')
            result['truncated'] = total > MAX_LOG or len(data) > self.inline
            if action == 'foreground' and result['truncated']:
                result['job_id'] = self.id
        return result


def _table(service):
    return service.__dict__.setdefault('_private_jobs', {})  # callers hold service._lock


def prepare(service, lease, args, settings, owner, session_id, check, parent):
    table = _table(service)
    for key, old in list(table.items()):
        if old.ended is not None and time.monotonic() - old.ended >= RETENTION:
            del table[key]
    if len(table) >= CAPACITY:
        raise RuntimeError('Private job capacity reached; completed logs expire after five minutes')
    job = Job(lease.context, args, settings, owner, session_id, check, parent, service.kind(owner) == 'omarchy-vm',
              {'kind': lease.target_kind, 'id': lease.target_id})
    table[job.id] = job
    return job


def revoke(service, owner):
    for key, job in list(_table(service).items()):
        if owner in (job.owner, job.parent):
            job.cancel()
            del _table(service)[key]


def _authorized(service, job, fn, caller=None):
    parent = service.owners.activation_guard(job.parent) if job.parent != job.owner else nullcontext()
    with service._lock, parent, service.owners.activation_guard(job.owner), ControlAuthority.agent_dispatch(service.home / 'realms/viewer'):
        if caller and not caller():
            raise PermissionError('Private job caller changed')
        job.check()
        return fn()


def _result(service, job, action, offset=None, caller=None):
    # Redaction of a large log is not part of a dispatch critical section.
    # Do not release the result if control changed during formatting.
    result = job.snapshot(action, offset)
    return _authorized(service, job, lambda: result, caller)


def finish_launch(service, job):
    keep = False
    try:
        if not job.ready.wait(10) or job.status != 'ready':
            raise RuntimeError('Private target supervisor did not become ready; no command admitted. Check workdir and Linux supervision support.')
        _authorized(service, job, job.go)
        if job.background:
            result = _result(service, job, 'poll')
            keep = True
            return result
        if not job.finished.wait(job.timeout + 20):
            raise RuntimeError(UNCERTAIN)
        result = _result(service, job, 'foreground')
        keep = 'job_id' in result
        return result
    finally:
        if not keep:
            job.cancel()
            with service._lock:
                _table(service).pop(job.id, None)


def operate(service, args, owner, session_id, caller):
    with service._lock:
        job = _table(service).get(args['job_id'])
        if (not job or job.owner != owner or job.session != session_id
                or (job.ended is not None and time.monotonic() - job.ended >= RETENTION)):
            raise PermissionError('Private job unavailable to this conversation')
    action = args['action']
    if action == 'kill':
        _authorized(service, job, job.cancel, caller)
        if not job.finished.wait(7):
            raise RuntimeError(UNCERTAIN)
    return _result(service, job, action, args.get('offset'), caller)
