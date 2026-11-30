"""Selection is inert; realization retains owner, incarnation and control authority."""
import json
from pathlib import Path
import runpy

import pytest
from realms_test_paths import HERMES_ROOT, PLUGIN_ROOT

pytestmark = pytest.mark.platforms("linux")
ROOT = HERMES_ROOT


def test_guest_transport_resolves_key_in_callers_home(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys
    from types import SimpleNamespace
    from realms_test_paths import runtime

    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('SSH_AUTH_SOCK', '/unrelated/agent')
    vm = SimpleNamespace(command_prefix=lambda _: (sys.executable, '-I', '-c'))
    launch = runtime('target_contexts')._vm_context(SimpleNamespace(vm=vm), 'owner', {'id': 'guest'}, 'terminal')
    code = "import os,pathlib; assert 'SSH_AUTH_SOCK' not in os.environ; print(pathlib.Path.home())"
    assert subprocess.check_output([*launch.command_prefix, code], env=launch.env_set, text=True).strip() == os.environ['HOME']


@pytest.fixture
def selected_service(tmp_path, monkeypatch):
    from realms_test_paths import runtime
    SessionExecutionContext = runtime("target_contexts").PrivateLaunch
    ComputerUseLaunchContext = runtime("target_contexts").DriverLaunch
    home = tmp_path / "profile"
    monkeypatch.setenv("HERMES_HOME", str(home))
    load = runpy.run_path(str(PLUGIN_ROOT / "realms/_binding.py"))["load_runtime"]
    service = load("integration").get_integration(home)
    owner = service.bind(session_origin="fresh", session_id="parent", task_id="task")
    contexts = load("target_contexts")
    starts = []
    record = {"id": "r-" + "a" * 24, "generation": "b" * 32, "status": "running",
              "home": str(home), "session_id": owner, "workspace_dir": str(tmp_path / "workspace")}
    def persist():
        (home / "realms" / (record["id"] + ".json")).write_text(json.dumps(record), encoding="utf-8")
    def ready(_, *, before_start=None):
        if before_start is not None:
            before_start()
        starts.append(True)
        persist()
        service._attachments[owner] = (record["generation"], (), record["id"])
        return dict(record)
    monkeypatch.setattr(service, "ready", ready)
    monkeypatch.setattr(service, "_valid", lambda *_: True)
    monkeypatch.setattr(service, "_vm_valid", lambda *_: True)
    def builder(s, o, r, purpose):
        return SessionExecutionContext(command_prefix=("/usr/bin/env",), backend_cwd=str(tmp_path))
    monkeypatch.setitem(contexts._BUILDERS, "realm", builder)
    monkeypatch.setitem(contexts._BUILDERS, "omarchy-vm", builder)
    authority = load("bridge").get_profile_viewer(home).authority
    yield service, owner, starts, record, persist, authority
    # No native teardown: the records describe inert test transports only.
    contexts.release_targets(service, owner)


@pytest.mark.parametrize("purpose", ["cua", "terminal"])
@pytest.mark.parametrize("state", ["cold", "live", "stopped", "vm-cold", "vm-live"])
@pytest.mark.parametrize("transition", ["none", "stop", "disable", "kind", "handback", "replacement", "profile", "owner"])
def test_selection_never_provisions_or_revives_stale_authority(selected_service, monkeypatch, purpose, state, transition):
    from realms_test_paths import runtime
    SessionExecutionError = runtime("target_contexts").SessionExecutionError
    service, owner, starts, record, persist, authority = selected_service
    if state.startswith("vm-"):
        service.owners.set_kind(owner, "omarchy-vm")
        record["id"] = "v-" + "a" * 24
        record["compute_generation"] = "c" * 32
    if state in ("live", "vm-live", "stopped"):
        record["status"] = "stopped" if state == "stopped" else "running"
        persist()
    method = service.select_computer_use_target if purpose == "cua" else service.select_terminal_target
    kwargs = {"session_id": "parent", "task_id": "task"}
    if purpose == "terminal":
        kwargs["command"] = "printf inert"
    before = {p.name: p.read_bytes() for p in (service.home / "realms").glob("*.json")}
    selection = method(**kwargs)
    selection.check()
    assert starts == [] and not service._target_contexts and not service._attachments
    assert before == {p.name: p.read_bytes() for p in (service.home / "realms").glob("*.json")}
    if transition == "stop":
        service.owners.setup_generation(owner, revoke=True)
    elif transition == "disable":
        service.owners.set_mode(owner, "host")
    elif transition == "kind":
        service.owners.set_kind(owner, "realm" if state.startswith("vm-") else "omarchy-vm")
    elif transition == "handback":
        if state in ("cold", "vm-cold"):
            # An intervening activation is not the operation's authorized cold start.
            persist()
        assert authority.acquire(record["id"], record["generation"], "human")
        authority.release(record["id"], "human")
    elif transition == "replacement":
        record["generation"] = "d" * 32
        persist()
    elif transition == "profile":
        monkeypatch.setenv("HERMES_HOME", str(service.home / "other"))
    elif transition == "owner":
        with service.owners.connection() as db:
            db.execute("UPDATE aliases SET owner='other' WHERE value='task'")
    if transition != "none":
        with pytest.raises(SessionExecutionError):
            selection.realize()
        assert starts == []
    else:
        record["status"] = "running"
        lease = selection.realize()
        selection.check()
        lease.check()
        assert bool(starts) == (state not in ("live", "vm-live"))
        assert authority.acquire(record["id"], record["generation"], "human")
        authority.release(record["id"], "human")
        with pytest.raises(SessionExecutionError):
            selection.check()
        lease.check()


def test_parallel_subagents_cold_selecting_the_session_realm_share_its_start(selected_service):
    """Two subagents that both need the not-yet-started session Realm must end up in
    the same one: the later one uses its sibling's start instead of refusing it as a
    replacement. A record appearing any other way is still refused."""
    from realms_test_paths import runtime
    SessionExecutionError = runtime("target_contexts").SessionExecutionError
    service, owner, starts, record, persist, authority = selected_service
    service.bind(session_origin="fresh", session_id="child", task_id="child-task", parent_session_id="parent")
    first = service.select_terminal_target(command="printf a", session_id="parent", task_id="task")
    second = service.select_terminal_target(command="printf b", session_id="child", task_id="child-task")
    third = service.select_terminal_target(command="printf c", session_id="child", task_id="child-task")
    lease = first.realize()
    second.check()
    assert second.realize() is lease
    service.owners.setup_generation(owner, revoke=True)  # a stop between them
    with pytest.raises(SessionExecutionError):
        third.realize()


@pytest.mark.parametrize("name,args", [("realm_terminal", {"command": "printf private"}), ("realm_computer", {"action": "click", "x": 0, "y": 0})])
@pytest.mark.parametrize("decision", ["declined", "stop", "handback"])
def test_registered_private_operation_cannot_outlive_consent(selected_service, monkeypatch, name, args, decision):
    from types import SimpleNamespace
    from tools import approval
    service, owner, starts, record, persist, authority = selected_service
    handlers = {}
    ctx = SimpleNamespace(**{key: (lambda *a, **kw: None) for key in (
        "register_cli_command", "register_command", "register_middleware", "register_hook", "register_skill", "on_unload")})
    ctx.register_tool = lambda n, group, schema, handler, **kw: handlers.update({n: handler})
    runpy.run_path(str(PLUGIN_ROOT / "plugin.py"))["register"](ctx)
    asked = []
    def consent(*a, **kw):
        asked.append(True)
        assert not starts and not service._target_contexts
        if decision == "stop":
            service.owners.setup_generation(owner, revoke=True)
        if decision == "handback":
            persist()
            assert authority.acquire(record["id"], record["generation"], "human")
            authority.release(record["id"], "human")
        return {"approved": decision != "declined"}
    monkeypatch.setattr(approval, "request_tool_approval" if name == "realm_computer" else "check_all_command_guards", consent)
    monkeypatch.setattr(approval, "is_approval_bypass_active_for_session", lambda sid: False)
    assert json.loads(handlers[name](args, session_id=owner, task_id="task"))["error"]
    assert asked == [True] and not starts
