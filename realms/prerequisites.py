"""Read-only package advice for the owning backend, never an installer."""
import os
from pathlib import Path
import platform
import shutil

from .setup_plan import NATIVE_TOOLS, PACKAGES

_ARCH = {**{Path(name).name: package for name, package in PACKAGES.items()},
         'OVMF_CODE.4m.fd': 'edk2-ovmf', 'OVMF_VARS.4m.fd': 'edk2-ovmf'}
_DEBIAN = {**_ARCH, 'gdbus': 'libglib2.0-bin', 'Xwayland': 'xwayland',
           'dbus-daemon': 'dbus-daemon', 'qemu-system-x86_64': 'qemu-system-x86',
           'qemu-img': 'qemu-utils', 'ssh': 'openssh-client', 'scp': 'openssh-client',
           'OVMF_CODE.4m.fd': 'ovmf', 'OVMF_VARS.4m.fd': 'ovmf', 'pacman': None}

_GENERIC = {**_ARCH, 'gdbus': 'glib', 'Xwayland': 'xwayland',
            'qemu-system-x86_64': 'qemu', 'qemu-img': 'qemu',
            'OVMF_CODE.4m.fd': 'OVMF', 'OVMF_VARS.4m.fd': 'OVMF'}


def native_tools():
    return {Path(name).name: (name if os.access(name, os.X_OK) else None)
            if name.startswith('/') else shutil.which(name) for name in NATIVE_TOOLS}


def package_guidance(missing):
    missing = sorted(set(missing))
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        release = {}
    family = (release.get('ID', '') + ' ' + release.get('ID_LIKE', '')).lower().split()
    names, prefix = _GENERIC, None
    if {'arch', 'omarchy'}.intersection(family):
        names, prefix = _ARCH, 'pacman -S --needed'
    elif {'debian', 'ubuntu'}.intersection(family):
        names, prefix = _DEBIAN, 'apt-get install'
    packages = sorted({pkg for item in missing if (pkg := names.get(Path(item).name))})
    return {'missing': missing, 'packages': packages,
            'command': ' '.join([prefix, *packages]) if prefix and packages else None}


def manual_step(guidance):
    if guidance['command']:
        return 'Have the backend administrator run: ' + guidance['command'] + '. '
    if guidance['missing']:
        return 'Use your package manager to provide: ' + ', '.join(guidance['packages'] or guidance['missing']) + '. '
    return ''
