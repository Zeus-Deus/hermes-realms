"""Observe this owner's materialized targets without reconciling, adopting or starting them."""
from .lifecycle import LegacyExportRequired, RealmError, scope_info, validate_live
from .permission_transition import _resources
from .viewer_state import ControlAuthority
from .vm_manager import VmManager, validate_vm_record


def records(service, owner):
    rows = []
    for item in _resources(service, owner, include_record=True):
        kind, r = item['kind'], item['record']
        state = r['status']
        vm = kind == 'omarchy-vm'
        error = r.get('recovery_reason') if vm else r.get('cleanup_note')
        if not vm and 'workspace_dir' not in r and not error:
            error = str(LegacyExportRequired(r))
        stats = windows = None
        controlled = False
        if state == 'running':
            try:
                if vm:
                    validate_vm_record(r)
                    unit = scope_info(r['unit'])
                    if (unit.get('ActiveState') != 'active' or not r.get('invocation_id')
                            or unit.get('InvocationID') != r['invocation_id']
                            or not r.get('cgroup') or unit.get('ControlGroup') != r['cgroup']):
                        raise RealmError('VM unit is not the recorded live invocation')
                    stats = VmManager.record_stats(r)
                else:
                    validate_live(r)
                    windows = service._window_counter.count(r)
                state = 'live'
            except (OSError, ValueError, RealmError) as exc:
                state, error = 'unverified', str(exc)
            if state == 'live':
                try:
                    ControlAuthority.read_agent_epoch(service.home / 'realms/viewer', r['id'])
                except PermissionError:
                    controlled = True
        row = dict(id=r['id'], kind=kind, state=state, size=r.get('size'),
                   window_count=windows, controlled=controlled, error=error)
        if vm:
            row.update(stats=stats, memory_mb=r.get('memory'), network=r.get('network'))
        rows.append(row)
    return rows
