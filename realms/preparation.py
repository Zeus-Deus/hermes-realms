"""Explicit, profile-local setup. Never install packages or activate a conversation."""
from contextlib import contextmanager
from threading import Event, Thread
from types import SimpleNamespace
import stat
import subprocess
import time

from . import install_driver, setup_flow
from .config import effective_home
from .manager import Manager
from .prerequisites import manual_step
from .setup_plan import confined
from .vm_manager import VmManager

PROGRESS_INTERVAL = 5


@contextmanager
def base_progress(home, data, progress):
    """Report observed download sizes, never pretend a timer measures completion."""
    stopped = Event()
    started = time.monotonic()

    def observe():
        while not stopped.wait(PROGRESS_INTERVAL):
            message = 'Preparing signed Omarchy base'
            try:
                sizes = []
                for path in confined(home, data / 'iso').glob('omarchy-*.iso.part'):
                    info = path.lstat()
                    if stat.S_ISREG(info.st_mode):
                        sizes.append(info.st_size)
                if sizes:
                    message += f'; partial ISO files: {sum(sizes)} bytes on disk'
            except (OSError, ValueError):
                pass  # The installer, not this optional observer, owns the outcome.
            progress(f'{message} ({int(time.monotonic() - started)} s elapsed)')

    thread = Thread(target=observe, name='realms-base-progress', daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join()


@contextmanager
def exclusive(home):
    fd = setup_flow._lock(SimpleNamespace(home=home))
    try:
        yield
    finally:
        setup_flow._release(fd)


def prepare(home, vm, progress, *, stdout=None):
    home = effective_home(home)
    manager = Manager(home)
    progress('Checking regular Realm prerequisites')
    regular = manager.doctor()
    advice = manual_step(regular['package_guidance']).strip()
    if advice:
        progress(advice)
    if not regular['driver_ready']:
        install_driver.install(home=home, progress=lambda stage: progress('Pinned driver: ' + stage))
        regular = manager.doctor()
    missing = []
    if not regular['ok']:
        missing.append(advice or 'Run hermes realms doctor on the owning backend.')
    if vm:
        progress('Checking Omarchy VM prerequisites')
        manager = VmManager(home)
        report = manager.doctor()
        if report['base_install_ready']:
            progress('Downloading and verifying the signed ISO, then building the Omarchy base (allow 15–30 minutes or longer)')
            with base_progress(home, manager.data, progress):
                manager.install_base(stdout=stdout)
            report = manager.doctor()
        if not report['ok']:
            missing.append('; '.join(report['missing']) + '. ' + manual_step(report['package_guidance']))
    if missing:
        raise ValueError(' '.join(missing).strip())
    progress('Ready')


def start(service, owner, vm):
    # Hold the profile-wide lock from admission until the last verification. CLI,
    # other backends and the legacy setup worker all contend on the same lock.
    fd = setup_flow._lock(service)
    def update(state, message):
        service.preparation = (owner, {'state': state, 'message': message})
    def worker():
        try:
            prepare(service.home, vm, lambda stage: update('running', stage), stdout=subprocess.DEVNULL)
        except (ValueError, RuntimeError, OSError) as exc:
            update('blocked', str(exc)[:1000])
        except Exception:
            update('failed', 'Setup failed; run hermes realms setup on the owning backend for details.')
        else:
            update('ready', 'Ready')
        finally:
            setup_flow._release(fd)
    update('running', 'Checking prerequisites')
    try:
        Thread(target=worker, name='realms-setup', daemon=True).start()
    except BaseException:
        setup_flow._release(fd)
        update('failed', 'Setup could not start')
        raise
    return {'state': 'running'}
