"""One Linux child subreaper inside the target, attached to its dispatch pipe.

This stdlib-only script is also sent to the pinned VM as an isolated python -c
program. Stderr is the supervisor protocol. Both command output streams go to
stdout; stdin never reaches the shell. No PID from a caller is accepted.
"""
import ctypes
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time


_CHILDREN = Path('/proc/thread-self/children')
_WAIT = os.WNOHANG | 0x40000000  # Linux __WALL includes non-SIGCHLD clone children


def kill_adopted():
    # Single thread and sole waiter. A direct child's PID cannot be reused
    # before *we* reap it. Re-open by pidfd, never signal a guessed group.
    for value in _CHILDREN.read_bytes().split():
        fd = os.pidfd_open(int(value))
        try:
            signal.pidfd_send_signal(fd, signal.SIGKILL)
        except ProcessLookupError:
            pass
        finally:
            os.close(fd)


def main():
    nonce, timeout, mode, cwd, command = sys.argv[1:]
    def report(message):
        os.write(2, f'{nonce} {message}\n'.encode('ascii'))

    # No shell exists before these probes and the caller's final GO. If the
    # transport dies before GO, the only thing that ran was this supervisor.
    prctl = ctypes.CDLL(None).prctl
    # A setuid descendant could otherwise become unsignalable by its reaper.
    if prctl(38, 1, 0, 0, 0) != 0 or prctl(36, 1, 0, 0, 0) != 0:  # NO_NEW_PRIVS + CHILD_SUBREAPER
        return 125
    # PID numbers obtained from procfs must belong to our PID namespace.
    # A host-mounted /proc inside a nested PID namespace is not usable.
    status = Path('/proc/self/status').read_bytes().splitlines()
    if not any(row.split() == [b'NSpid:', str(os.getpid()).encode()] for row in status):
        return 125
    _CHILDREN.read_bytes()
    fd = os.pidfd_open(os.getpid())
    try:
        signal.pidfd_send_signal(fd, 0)
    finally:
        os.close(fd)
    if cwd:
        os.chdir(os.environ['HOME'] if cwd == '~' else cwd)
    report('ready')
    if not select.select([0], [], [], 20)[0] or os.read(0, 1) != b'G':
        return 125
    lost = False
    def disconnected(*_):
        nonlocal lost
        lost = True
    for sig in (signal.SIGHUP, signal.SIGTERM):  # windows-footgun: ok — Linux target helper
        signal.signal(sig, disconnected)
    shell = subprocess.Popen(['/bin/bash', '-c', command], stdin=subprocess.DEVNULL,
                             stderr=1, start_new_session=True)
    deadline = time.monotonic() + int(timeout)
    reason = None
    try:
        report('started')
        while True:
            try:
                pid, status = os.waitpid(-1, _WAIT)
            except ChildProcessError:
                break  # kernel proof: no child (including adopted orphans) remains
            if pid:
                if pid == shell.pid:
                    shell.returncode = os.waitstatus_to_exitcode(status)
                continue
            if reason is None:
                if lost or select.select([0], [], [], .025)[0]:
                    reason = 'killed'  # EOF or cancel; the channel has no data/input verbs
                elif time.monotonic() >= deadline:
                    reason = 'timed_out'
                elif mode == 'foreground' and shell.returncode is not None:
                    reason = 'exited'  # use background=true to retain a daemon
            if reason:
                kill_adopted()
                time.sleep(.01)
    finally:
        # Even a failed acknowledgement or an unexpected helper exception is
        # not permission to abandon the target process tree.
        while True:
            try:
                pid, status = os.waitpid(-1, _WAIT)
            except ChildProcessError:
                break
            if not pid:
                kill_adopted()
                time.sleep(.01)
    code = 124 if reason == 'timed_out' else shell.returncode
    report(f'done {reason or "exited"} {code}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
