"""Official Hermes setup is manual; an old fork receipt cannot schedule a turn."""
import json

import pytest
from test_realms_permission_transition import registered  # noqa: F401
from test_realms_setup_flow import fixture_plan, wait_job, load


@pytest.mark.parametrize("outcome", ["succeeded", "failed"])
def test_manual_setup_does_not_adopt_fork_continuation(registered, monkeypatch, outcome):
    service, manager = registered
    flow = load("setup_flow")
    manager.invoke_hook("on_session_open", session_id="chat", reason="create", platform="desktop")
    assert service.owners.resolve(stored_session_id="chat") == "chat"
    # A prior backend's pending source-bound request. Never adopt or delete it.
    intent = json.dumps({"home": str(service.home), "owner": "chat", "kind": "realm",
                         "generation": service.owners.setup_generation("chat"), "surface": "desktop"})
    with service.owners.connection() as db:
        db.execute("UPDATE owners SET setup_intent=? WHERE id='chat'", (intent,))
    monkeypatch.setattr(flow, "build_plan", fixture_plan)
    def install(*args, **kwargs):
        if outcome == "failed":
            raise ValueError("fixture installation failed")
    monkeypatch.setattr(flow, "install_plan", install)
    monkeypatch.setattr(flow, "verify_ready", lambda *args: None)
    monkeypatch.setattr(service, "activate_setup", lambda *args: None)
    plan = flow.prepare(service, "chat", "realm")
    job = flow.start(service, "chat", "realm", plan["consent"], {"stored_session_id": "chat"})
    result = wait_job(flow, service, "chat", job)
    assert result["state"] == outcome
    assert result["continuation"] == "none"
    assert "continuation" not in flow._read(service, job["id"])
    with service.owners.connection(readonly=True) as db:
        assert db.execute("SELECT setup_intent FROM owners WHERE id='chat'").fetchone() == (intent,)
