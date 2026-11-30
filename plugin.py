"""Standalone native Hermes registration. Nothing patches the host or prompt."""

import json
import logging
import shlex
from pathlib import Path

from hermes_constants import get_hermes_home
import runpy
import sys

def _load_runtime(name):
    binding = Path(__file__).resolve().parent / "realms/_binding.py"
    return runpy.run_path(str(binding))["load_runtime"](name)


def get_integration(home):
    return _load_runtime("integration").get_integration(home)


SCHEMA = {
    "name": "realm",
    "description": "Choose a private desktop when testing a GUI without disturbing the user; use neither kind for ordinary coding. Ordinary terminal, files, cwd and host authentication stay unchanged; there is nothing to exit after testing. Use on to select realm (labwc) or omarchy-vm (real Omarchy/Hyprland testing). Off disables agent target use without stopping the viewed desktop; it is not needed for host work. Use status first for both readiness checks, the caller session, the active desktop ID and Watch instructions; no GUI driver or web lookup is needed. Repair resets only this target's CUA connection; verify a fresh capture without replaying uncertain input or replacing the desktop. Watch is a manual action, not a model tool. Preserve work before stop or kind changes. Push/pull copy selected VM files. Never fall back to physical-desktop input or bypass human control. Load skill hermes-realms:realms; existing approvals apply.",
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["on", "off", "status", "size", "stop", "repair",
                         "push", "pull"],
            },
            "size": {"type": "string", "description": "WIDTHxHEIGHT for action=size"},
            "separate": {"type": "boolean", "description": "Delegated child only: on with separate=true selects its own private desktop instead of sharing the parent's selected desktop."},
            "kind": {
                "type": "string",
                "enum": ["realm", "omarchy-vm"],
                "description": "Desktop kind for action=on. realm (default) is a fast private labwc desktop; omarchy-vm is a disposable Omarchy guest in QEMU with its own kernel and disk.",
            },
            "path": {
                "type": "string",
                "description": "Host path for action=push, guest path for action=pull",
            },
            "destination": {
                "type": "string",
                "description": "Guest path for action=push, host path for action=pull",
            },
        },
        "required": ["action"],
        "additionalProperties": False,
    },
}


def _raw_command(args):
    """Render tool arguments as the equivalent slash-command text.

    One parser for both surfaces: whatever ``/realm ...`` accepts is exactly
    what the tool accepts, and neither can drift into having its own rules.
    """
    if not isinstance(args, dict) or set(args) - SCHEMA["parameters"]["properties"].keys():
        raise ValueError("Unsupported Realm arguments")
    action = args.get("action")
    if not isinstance(action, str) or action not in SCHEMA["parameters"]["properties"]["action"]["enum"]:
        raise ValueError("Unsupported agent action. Use realm_computer for capture; Watch is a manual action.")
    if action in ("push", "pull") and not args.get("path"):
        raise ValueError("VM transfer requires an explicit path")
    if action == "pull" and not args.get("destination"):
        raise ValueError("VM pull requires an explicit destination")
    arguments = {
        "size": [args.get("size", "")],
        "on": [{"omarchy-vm": "omarchy"}.get(args.get("kind", ""), args.get("kind", ""))],
        "push": [args.get("path", ""), args.get("destination", "")],
        "pull": [args.get("path", ""), args.get("destination", "")],
    }.get(action, [])
    if "separate" in args and (action != "on" or type(args["separate"]) is not bool):
        raise ValueError("separate must be a boolean for action=on")
    if action == "on" and "kind" in args and args["kind"] not in ("realm", "omarchy-vm"):
        raise ValueError("Unsupported Realm kind")
    if args.get("separate"):
        arguments.append("--separate")
    return shlex.join([action, *(value for value in arguments if value)])


def _register_degraded(ctx, exc):
    """Registration exceptions otherwise unload the plugin and silently drop its
    middleware, letting a conversation inside a Realm run on the host. Pause
    only conversations recorded as using a Realm, and say why."""
    try:
        degraded = _load_runtime("degraded").Degraded(get_hermes_home(), exc)
        middleware, respond = degraded.middleware, degraded.respond
    except Exception:
        # Not even the store reader loads: nobody can be told apart.
        cause = str(exc) or type(exc).__name__
        def middleware(*args, **identity):
            return respond()

        def respond(*args, **identity):
            return json.dumps({
                "error": "Realm permission storage is unavailable. Execution is paused; recover the original ownership store and reopen this backend. No guest was changed. Realms could not load: " + cause + ".",
                "error_code": "realms_store_unavailable",
            })
    ctx.register_middleware("tool_execution", middleware)
    # These surfaces only explain a refusal. Neither may roll back the guard.
    try:
        ctx.register_tool("realm", "realms", SCHEMA, respond, check_fn=lambda: sys.platform == "linux")
    except Exception:
        logging.getLogger(__name__).exception("Realm diagnostic tool unavailable")
    try:
        ctx.register_command("realm", respond, description="Realms could not load; /realm status shows why")
    except Exception:
        logging.getLogger(__name__).exception("Realm diagnostic command unavailable")


def register(ctx):
    # Probe dependencies and all required context methods before publishing
    # any executable entry point. Unsupported hosts get the guard, not tools.
    try:
        for method in ("register_cli_command", "register_tool", "register_command", "register_hook",
                       "register_middleware", "on_unload", "register_skill"):
            if not callable(getattr(ctx, method, None)):
                raise RuntimeError("Missing plugin capability: " + method)
        cli = _load_runtime("cli")
        private = _load_runtime("private_tools")
        status_text = _load_runtime("status_text")
        service = get_integration(get_hermes_home())
    except Exception as exc:
        _register_degraded(ctx, exc)
        return

    # A host rolls back registrations if register raises. Keep a working
    # denial even if an optional registration fails midway through activation.
    active = False
    def guard(*, tool_name, args, next_call, **identity):
        if not active:
            return json.dumps({"error": "Realms registration incomplete; execution paused"})
        # Complete the admission decision before invoking downstream. A host
        # exception after a side effect must not look like a preflight refusal.
        admitted = object()
        try:
            result = service.execution_middleware(tool_name=tool_name, args=args, next_call=lambda _: admitted, **identity)
        except Exception:
            return json.dumps({"error": "Realm authority unavailable; execution paused"})
        return next_call(args) if result is admitted else result
    ctx.register_middleware("tool_execution", guard)

    def run(raw, identity):
        try:
            if not active or Path(get_hermes_home()).resolve() != service.home:
                raise PermissionError("Realm profile unavailable")
            # Resolve dispatch metadata, never enroll an owner from an action.
            keys = {k: identity.get(k) for k in ("session_id", "task_id", "stored_session_id", "runtime_session_id")}
            if not keys["session_id"]:
                raise PermissionError("A proven conversation is required")
            owner, grant = service.owners.dispatch(**keys)
            if raw.strip() in ('', 'status'):
                return service.status(owner, session_id=keys['session_id'])
            if grant:
                parts = shlex.split(raw)
                if parts[:1] != ["on"] or "--separate" not in parts:
                    raise PermissionError("Only the parent conversation can manage the shared Realm")
                return service.child_select_separate(parts[1:], keys, grant)
            return service.command(raw, **keys, _agent=bool(identity.get("_agent")),
                                   platform=identity.get("platform"),
                                   surface="local" if identity.get("platform") in ("cli", "desktop", "tui") else "gateway")
        except Exception as exc:
            return {
                "error": str(exc)
                if isinstance(exc, (ValueError, PermissionError, RuntimeError))
                else "Realm operation failed; host fallback is disabled."
            }

    def command(raw, **identity):
        # A person reads one line for on/off/status/stop/size; --json (and every other action)
        # answers with the same JSON the realm tool returns.
        human, raw = status_text.slash_request(raw)
        result = run(raw, identity)
        if human and raw.strip() in ('', 'status') and not result.get('error'):
            return status_text.details(result)
        return status_text.render(result) if human else json.dumps(result)

    def tool(args, **identity):
        # Caller metadata and tool arguments cannot impersonate manual reenable.
        identity["_agent"] = True
        try:
            raw = _raw_command(args)
        except (ValueError, TypeError) as exc:
            return json.dumps({"error": str(exc)})
        return json.dumps(run(raw, identity))

    def lifecycle(callback):
        def scoped(**kw):
            if active and Path(get_hermes_home()).resolve() == service.home:
                return callback(**kw)
        return scoped

    def private_handler(name):
        def handle(args, *, session_id=None, task_id=None):
            try:
                if not active or Path(get_hermes_home()).resolve() != service.home:
                    raise PermissionError("Realm profile unavailable")
                result = private.execute(service, name, args, session_id=session_id, task_id=task_id)
                # The frame is already fenced and saved. Do not hold private
                # desktop/ownership locks while waiting for the vision service.
                if isinstance(result, private.Capture):
                    result = result.deliver(getattr(ctx, 'dispatch_tool', None), session_id=session_id, task_id=task_id)
                # A JSON string would deliver the PNG as text, not as pixels.
                return result if result.get('_multimodal') is True else json.dumps(result)
            except Exception as exc:
                return json.dumps({"error": str(exc) or "Private operation failed. No host fallback."})
        return handle

    try:
        ctx.register_cli_command("realms", "Manage private desktops", cli.configure_parser, cli.run)
        ctx.register_tool("realm", "realms", SCHEMA, tool, check_fn=lambda: sys.platform == "linux")
        for name, schema in private.SCHEMAS.items():
            ctx.register_tool(name, "realms", schema, private_handler(name), check_fn=lambda: sys.platform == "linux")
        ctx.register_command("realm", command, description="Manage this chat's private desktop; /realm status")
        ctx.register_hook("on_session_open", lifecycle(lambda session_id, reason, **kw:
                          service.bind(session_id=session_id, stored_session_id=session_id,
                                       session_origin="fresh" if reason == "create" else None)))
        ctx.register_hook("on_session_start", lifecycle(lambda session_id, **kw: service.bind(session_id=session_id)))
        ctx.register_hook("subagent_start", lifecycle(lambda parent_session_id, child_session_id, **kw:
                          service.child_started(parent_session_id=parent_session_id, child_session_id=child_session_id)))
        ctx.register_hook("subagent_stop", lifecycle(service.child_stopped))
        ctx.register_hook("post_compaction", lifecycle(service.compacted))
        ctx.register_hook("on_session_finalize", lifecycle(lambda session_id, **kw: service.finalize(session_id=session_id)))
        ctx.register_hook("on_session_reset", lifecycle(service.reset))
        ctx.on_unload(service.unload)
        if callable(register_footer := getattr(ctx, 'register_footer_item', None)):
            footer = _load_runtime('footer').FooterItem(service)
            register_footer('realm', snapshot=footer.snapshot, on_action=footer.on_action)
        ctx.register_skill("realms", Path(__file__).resolve().parent / "skills/realms/SKILL.md",
                           description="Use a private labwc desktop for app testing or an Omarchy VM for Hyprland and system tests.")
        active = True
    except Exception:
        logging.getLogger(__name__).exception("Realms activation incomplete; execution paused")
