"""Delegated subagents share their session's Realm and never exceed the parent."""
import json
import runpy
import threading

import pytest
from realms_test_paths import PLUGIN_ROOT

pytestmark = pytest.mark.platforms("linux")


def load(name):
    return runpy.run_path(str(PLUGIN_ROOT / "realms/_binding.py"))["load_runtime"](name)


@pytest.fixture
def service(tmp_path, monkeypatch):
    home = tmp_path / "profile"
    monkeypatch.setenv("HERMES_HOME", str(home))
    return load("integration").RealmIntegration(home)


def _record(service, owner, suffix="a"):
    record = {"id": "r-" + suffix * 24, "generation": "b" * 32, "status": "running",
              "home": str(service.home), "session_id": owner}
    (service.home / "realms" / (record["id"] + ".json")).write_text(json.dumps(record), encoding="utf-8")
    return record


def _middleware(service, **identity):
    calls = []
    result = service.execution_middleware(tool_name="terminal", args={"command": "true"},
                                          next_call=lambda args: calls.append(args) or "ran", **identity)
    return result, calls


def test_concurrent_subagents_join_the_parents_realm_owner(service):
    parent = service.bind(session_origin="fresh", session_id="parent", task_id="parent-task")
    owners, errors = [], []

    def start(index):
        try:
            owners.append(service.bind(session_origin="fresh", session_id=f"child-{index}",
                                       parent_session_id="parent"))
        except Exception as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    threads = [threading.Thread(target=start, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == [] and owners == [parent] * 4
    record = _record(service, parent)
    # Each child's own task alias still resolves to the one session Realm.
    for index in range(4):
        assert _middleware(service, session_id=f"child-{index}", task_id=f"child-task-{index}")[0] == "ran"
        assert service.owners.resolve(session_id=f"child-{index}", task_id=f"child-task-{index}") == parent
        resources = load("permission_transition")._resources(service, service.owners.resolve(session_id=f"child-{index}"))
        assert [row["id"] for row in resources] == [record["id"]]


def test_reads_during_sibling_writes_are_not_mistaken_for_a_permission_hold(service):
    """Parallel subagents bind (write) while their siblings' tools read the owner store.
    A read waits for a sibling's in-flight write to finish instead of reporting a legacy hold."""
    service.bind(session_origin="fresh", session_id="parent")
    for index in range(4):
        service.bind(session_origin="fresh", session_id=f"child-{index}", parent_session_id="parent")
    stop = threading.Event()
    denied = []

    def writer():
        index = 0
        while not stop.is_set():
            index += 1
            service.bind(session_origin="fresh", session_id=f"late-{index}", parent_session_id="parent")

    def reader(index):
        for turn in range(150):
            result, _ = _middleware(service, session_id=f"child-{index}", task_id=f"child-task-{index}-{turn}")
            if result != "ran":
                denied.append(result)

    writers = [threading.Thread(target=writer) for _ in range(2)]
    readers = [threading.Thread(target=reader, args=(i,)) for i in range(4)]
    for thread in writers + readers:
        thread.start()
    for thread in readers:
        thread.join()
    stop.set()
    for thread in writers:
        thread.join()
    assert denied == []


def test_subagent_never_gets_more_than_its_parent(service):
    held = service.bind(session_id="old-parent")  # not fresh: legacy permissions pending
    assert service.owners.permission(held)["state"] == "legacy-pending"
    assert service.bind(session_origin="fresh", session_id="child", parent_session_id="old-parent") == held
    result, calls = _middleware(service, session_id="child", task_id="child-task")
    assert calls == [] and json.loads(result)["error_code"] == "legacy_permission_review_required"

    disabled = service.bind(session_origin="fresh", session_id="host-parent")
    service.owners.set_mode(disabled, "host")
    service.bind(session_origin="fresh", session_id="host-child", parent_session_id="host-parent")
    with pytest.raises(PermissionError, match="disabled"):
        service.command("on", session_id="host-child", _agent=True)
    with pytest.raises(PermissionError, match="disabled"):
        service.command("on --separate", session_id="host-child", _agent=True)


def test_subagent_of_an_unknown_parent_is_refused_not_given_its_own_authority(service):
    with pytest.raises(PermissionError):
        service.bind(session_origin="fresh", session_id="orphan", parent_session_id="never-bound")
    result, calls = _middleware(service, session_id="orphan", task_id="orphan-task")
    assert calls == [] and json.loads(result)["error_code"] == "realms_session_unbound"


def test_session_with_no_record_reports_unbound_honestly(service):
    result, calls = _middleware(service, session_id="skipped-start", task_id="task")
    payload = json.loads(result)
    assert calls == []
    assert payload["error_code"] == "realms_session_unbound"
    assert "not been converted" not in payload["error"]


def test_realm_outlives_subagents_and_ends_with_the_session(service, monkeypatch):
    parent = service.bind(session_origin="fresh", session_id="parent")
    service.bind(session_origin="fresh", session_id="child", parent_session_id="parent")
    stopped = []
    monkeypatch.setattr(service, "stop", stopped.append)
    service.finalize(session_id="child")
    assert stopped == []
    service.finalize(session_id="parent")
    assert stopped == [parent]


def test_separate_realm_is_opt_in_and_still_ends_with_the_session(service, monkeypatch):
    parent = service.bind(session_origin="fresh", session_id="parent")
    service.owners.set_mode(parent, "ask")
    service.bind(session_origin="fresh", session_id="child", parent_session_id="parent")
    activated = []
    monkeypatch.setattr(service, "_activate", lambda owner, arguments, **kw: activated.append((owner, arguments)))
    service.command("on --separate", session_id="child", task_id="child-task", _agent=True)
    separate = service.owners.resolve(session_id="child", task_id="child-task")
    assert separate != parent and activated == [(separate, [])]
    assert service.owners.resolve(session_id="parent") == parent
    # Its own Realm, but no more than the parent: same conversion state and routing.
    assert service.owners.permission(separate)["state"] == "optional"
    assert service.owners.mode(separate, None) == "ask"

    with pytest.raises(PermissionError, match="subagent"):
        service.command("on --separate", session_id="parent", _agent=True)

    stopped = []
    monkeypatch.setattr(service, "stop", stopped.append)
    service.finalize(session_id="child")
    assert stopped == []
    service.finalize(session_id="parent")
    assert sorted(stopped) == sorted([parent, separate])


def test_separate_realm_follows_the_parent_being_turned_off(service, monkeypatch):
    parent = service.bind(session_origin="fresh", session_id="parent")
    service.bind(session_origin="fresh", session_id="child", parent_session_id="parent")
    monkeypatch.setattr(service, "_activate", lambda owner, arguments, **kw: service.owners.set_mode(owner, "realm"))
    service.command("on --separate", session_id="child", task_id="child-task", _agent=True)
    separate = service.owners.resolve(session_id="child", task_id="child-task")
    assert separate != parent and service.owners.mode(separate, None) == "realm"

    service.command("off", session_id="parent")
    assert service.owners.mode(separate, None) == "host"
    with pytest.raises(PermissionError, match="disabled"):
        service.command("on", session_id="child", task_id="child-task", _agent=True)
    with pytest.raises(Exception, match="disabled"):
        service.select_computer_use_target(session_id="child", task_id="child-task")


def test_separate_realm_follows_a_parent_permission_hold(service):
    parent = service.bind(session_origin="fresh", session_id="parent")
    service.bind(session_origin="fresh", session_id="child", parent_session_id="parent")
    separate = service._separate(parent, {"session_id": "child", "task_id": "child-task"})
    with service.owners.connection() as db:
        db.execute("UPDATE owners SET execution_contract=NULL WHERE id=?", (parent,))
    assert service.owners.permission(parent)["state"] == "legacy-pending"
    assert service.owners.permission(separate)["state"] == "legacy-pending"
    result, calls = _middleware(service, session_id="child", task_id="child-task")
    assert calls == [] and json.loads(result)["error_code"] == "legacy_permission_review_required"

from test_realms_target_selection import selected_service  # noqa: E402,F401


@pytest.fixture
def child_api(selected_service, monkeypatch):
    from hermes_cli.plugins import discover_plugins, get_plugin_manager
    from model_tools import handle_function_call
    from realms_test_paths import install_user_plugin
    from tools import approval_prompt
    service, owner, starts, record, persist, _ = selected_service
    install_user_plugin(service.home)
    (service.home / 'config.yaml').write_text('plugins: {enabled: [hermes-realms]}')
    discover_plugins(force=True)
    mgr = get_plugin_manager()
    monkeypatch.setattr(approval_prompt, 'request_elicitation_consent', lambda *a, **k: 'accept')
    integration = load('integration')
    monkeypatch.setattr(integration, 'setup_status', lambda **kw: {'ready': True})
    # Real SQLite, lifecycle, tool dispatcher and subprocess; only compute is inert.
    def ready(owned, *, before_start=None):
        if before_start:
            before_start()
        starts.append(owned)
        record['session_id'] = owned
        persist()
        return dict(record)
    monkeypatch.setattr(service, 'ready', ready)
    service.owners.set_mode(owner, 'realm')
    def call(sid, name='realm_terminal', args=None, **kw):
        return json.loads(handle_function_call(name, args or {'command': 'printf child-output'}, session_id=sid, **kw))
    def hook(event, sid='child', parent='parent'):
        mgr.invoke_hook(event, parent_session_id=parent, child_session_id=sid)
    yield service, mgr, call, hook, starts
    # The inert transport is deliberately not a native lifecycle record.
    (service.home / 'realms' / (record['id'] + '.json')).unlink(missing_ok=True)


@pytest.mark.parametrize('separate', [False, True])
def test_trusted_dispatch_stop_and_continuation(child_api, separate):
    service, mgr, call, hook, starts = child_api
    assert call('child').get('error')
    hook('subagent_start')
    mgr.invoke_hook('post_compaction', old_session_id='child', session_id='next-child')
    if separate:
        result = call('next-child', 'realm', {'action': 'on', 'separate': True}, task_id='child-task')
        assert result.get('mode') == 'realm', result
    owner = service.owners.resolve(session_id='next-child')
    assert (owner != 'parent') == separate
    assert service.owners.resolve(session_id='child') == owner
    assert call('next-child', task_id='child-task').get('output') == 'child-output'
    assert starts == [owner]
    for name, args in [('computer_use', {'action': 'capture'}), ('realm', {'action': 'stop'})]:
        assert call('next-child', name, args).get('error')
    hook('subagent_stop', 'child')  # either side of compaction names the same child
    assert call('next-child').get('error') and call('child').get('error')
    rows = load('permission_transition')._resources(service, owner)
    assert [row['state'] for row in rows] == ['running']
    hook('subagent_start', 'next-child')  # explicit continuation keeps its separate owner
    assert call('next-child').get('output') == 'child-output'
    assert call('child').get('error')


def test_shared_owner_does_not_make_siblings_or_parent_aliases_interchangeable(child_api):
    service, mgr, call, hook, starts = child_api
    for sid in ('child', 'sibling', 'unrelated'):
        hook('subagent_start', sid)
    assert call('sibling', 'realm', {'action':'status'}, task_id='sibling-task').get('mode') == 'realm'
    for task in ('task', 'sibling-task'):
        result = call('child', 'realm', {'action':'on','separate':True}, task_id=task)
        assert result.get('error'), result
        assert service.owners.resolve(task_id=task) == 'parent'
    mgr.invoke_hook('post_compaction', old_session_id='child', session_id='sibling')
    hook('subagent_stop', 'child')
    # The host may keep dispatching with the collided destination ID even if
    # a hook raises. Neither ambiguous identity is safe; the third one is.
    assert call('sibling').get('error') and call('child').get('error')
    assert call('unrelated').get('output') == 'child-output'


@pytest.mark.parametrize('change', ['disable', 'hold', 'stop', 'stop-continue'])
@pytest.mark.parametrize('separate', [False, True])
def test_child_selected_before_revocation_never_launches(child_api, monkeypatch, change, separate):
    service, mgr, call, hook, starts = child_api
    hook('subagent_start')
    if separate:
        result = call('child', 'realm', {'action':'on','separate':True})
        assert result.get('mode') == 'realm', result
    private = load('private_tools')
    original = private.select_for
    crossed = []
    def select(*a, **kw):
        selection = original(*a, **kw)
        crossed.append(True)
        if change == 'disable':
            service.command('off', session_id='parent')
        elif change == 'hold':
            with service.owners.connection() as db:
                db.execute("UPDATE owners SET execution_contract=NULL WHERE id='parent'")
        else:
            hook('subagent_stop')
            if change == 'stop-continue':
                hook('subagent_start')
        return selection
    monkeypatch.setattr(private, 'select_for', select)
    # Separate 'on' already started its own desktop. Revocation must not launch anything further.
    expected = [service.owners.resolve(session_id='child')] if separate else []
    assert starts == expected
    assert call('child').get('error') and crossed == [True] and starts == expected

def test_two_delegated_cold_commands_share_one_target(child_api, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    service, mgr, call, hook, starts = child_api
    private = load('private_tools')
    original = private.select_for
    barrier = threading.Barrier(2, timeout=15)
    def cold(*args, **kw):
        selected = original(*args, **kw)
        assert not starts
        barrier.wait()
        return selected
    monkeypatch.setattr(private, 'select_for', cold)
    for child in ('left', 'right'):
        hook('subagent_start', child)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(call, ('left', 'right')))
    assert [r.get('output') for r in results] == ['child-output', 'child-output'], results
    assert set(starts) == {'parent'}
    assert len(load('permission_transition')._resources(service, 'parent')) == 1


def test_only_current_backend_hook_authorizes_private_dispatch(child_api):
    service, mgr, call, hook, starts = child_api
    hook('subagent_start')
    second = load('integration').RealmIntegration(service.home)
    with pytest.raises(PermissionError, match='not active'):
        second.owners.dispatch(session_id='child')
    second.child_started(parent_session_id='parent', child_session_id='child')
    assert call('child').get('error') and not starts
    service.bind(session_origin='fresh', session_id='other')
    hook('subagent_stop', parent='other')
    assert second.owners.dispatch(session_id='child')[0] == 'parent'
    second.child_stopped(parent_session_id='parent', child_session_id='child')
    with pytest.raises(PermissionError):
        second.owners.dispatch(session_id='child')

@pytest.mark.parametrize('collision', ['different-parent', 'existing-conversation', 'unknown-parent'])
def test_failed_start_cannot_leave_preexisting_dispatch_authority(child_api, collision):
    service, mgr, call, hook, starts = child_api
    if collision == 'different-parent':
        hook('subagent_start')
        service.bind(session_origin='fresh', session_id='other')
        hook('subagent_start', parent='other')
    else:
        service.bind(session_origin='fresh', session_id='child')
        service.owners.set_mode('child', 'realm')
        hook('subagent_start', parent='missing' if collision == 'unknown-parent' else 'parent')
    # The host logs a hook error and continues. It is the dispatch itself
    # that must now fail, including after a start/open or compaction callback.
    mgr.invoke_hook('on_session_open', session_id='child', reason='create', platform='cli')
    mgr.invoke_hook('post_compaction', old_session_id='child', session_id='next-child')
    assert call('child').get('error') and call('next-child').get('error') and not starts

def test_ambiguous_finalize_cannot_stop_an_existing_conversation(child_api, monkeypatch):
    service, mgr, call, hook, starts = child_api
    service.bind(session_origin='fresh', session_id='child')
    hook('subagent_start')  # collides with an existing independent owner
    stopped = []
    monkeypatch.setattr(service, 'stop', stopped.append)
    mgr.invoke_hook('on_session_finalize', session_id='child')
    assert stopped == []
