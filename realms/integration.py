"""Trusted session ownership and plugin integration; no focused-session globals."""

from contextlib import contextmanager
from pathlib import Path
import os
import sqlite3
import uuid


class OwnerError(PermissionError):
    """The supplied identifiers do not name one registered conversation."""


class DelegationError(OwnerError):
    """The host session has no unambiguous active delegation."""


from .realm_state import permission_state  # noqa: E402  (stdlib-only; shared with degraded)


class _StoreLocks(dict):
    """One re-entrant lock per ownership store file within this process."""

    def __missing__(self, path):
        import threading
        return self.setdefault(path, threading.RLock())


_store_locks = _StoreLocks()


class OwnershipStore:
    """Profile-local cross-process aliases, populated only by trusted host hooks."""

    def __init__(self, home, *, readonly=False):
        self.root = Path(home).resolve() / "realms"
        self.path = self.root / "sessions.sqlite3"
        self.readonly = readonly
        self._backend = uuid.uuid4().hex
        self._conflicts = set()
        if readonly:
            return
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS owners (id TEXT PRIMARY KEY, mode TEXT);
                CREATE TABLE IF NOT EXISTS aliases (
                    kind TEXT NOT NULL, value TEXT NOT NULL, owner TEXT NOT NULL,
                    PRIMARY KEY(kind, value));
            """)
            db.execute("BEGIN IMMEDIATE")
            # Added after the initial schema: an existing profile's store has no
            # realm_kind column, and a migration is cheaper than a rebuild that
            # would orphan live realms.
            if "realm_kind" not in {
                row[1] for row in db.execute("PRAGMA table_info(owners)")
            }:
                db.execute("ALTER TABLE owners ADD COLUMN realm_kind TEXT")
            if "setup_generation" not in {
                row[1] for row in db.execute("PRAGMA table_info(owners)")
            }:
                db.execute("ALTER TABLE owners ADD COLUMN setup_generation INTEGER NOT NULL DEFAULT 0")
            if "requested_kind" not in {
                row[1] for row in db.execute("PRAGMA table_info(owners)")
            }:
                db.execute("ALTER TABLE owners ADD COLUMN requested_kind TEXT")
            for column in ("execution_contract", "permission_receipt", "setup_intent", "request_state"):
                if column not in {row[1] for row in db.execute("PRAGMA table_info(owners)")}:
                    # NULL is intentional: old writers must not mint new permissions.
                    db.execute(f"ALTER TABLE owners ADD COLUMN {column} TEXT")
            # A user decision covering many owners (see bulk_review).
            db.execute("CREATE TABLE IF NOT EXISTS review_decisions (scope TEXT PRIMARY KEY, receipt TEXT NOT NULL)")
            # Delegated subagent sessions. They share the delegating session's
            # owner, so their Realm ends with that session, not with them.
            db.execute("CREATE TABLE IF NOT EXISTS delegated (session_id TEXT PRIMARY KEY, parent_owner TEXT NOT NULL)")
            columns = {r[1] for r in db.execute("PRAGMA table_info(delegated)")}
            # Old links remain restrictions, never live grants. Only a new host
            # start creates a lease, local to the backend receiving the hook.
            for column in ("child_id", "lease"):
                if column not in columns:
                    db.execute(f"ALTER TABLE delegated ADD COLUMN {column} TEXT")
            db.execute("CREATE TABLE IF NOT EXISTS delegation_conflicts (session_id TEXT PRIMARY KEY)")
            db.execute("CREATE TABLE IF NOT EXISTS delegated_tasks (task_id TEXT PRIMARY KEY, child_id TEXT NOT NULL)")
            if "parent_owner" not in {row[1] for row in db.execute("PRAGMA table_info(owners)")}:
                # Set only on a subagent's opt-in separate Realm.
                db.execute("ALTER TABLE owners ADD COLUMN parent_owner TEXT")
        self.path.chmod(0o600)

    @contextmanager
    def activation_guard(self, owner):
        """Serialize lease check/start with teardown, across backend processes.

        Keep SQLite transactions short: startup can take minutes, and an open
        write transaction would block unrelated owners and nested owner reads.
        Callers hold their integration's RLock before taking this owner lock.
        """
        import fcntl  # windows-footgun: ok — Linux-only plugin
        import hashlib
        from .setup_plan import confined

        path = confined(self.root.parent, self.root / (
            "activation-" + hashlib.sha256(owner.encode()).hexdigest() + ".lock"
        ))
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)  # windows-footgun: ok — Linux-only plugin
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def setup_generation(self, owner, *, revoke=False):
        with self.connection(readonly=not revoke) as db:
            if revoke:
                db.execute("UPDATE owners SET setup_generation=setup_generation+1 WHERE id=?", (owner,))
            row = db.execute("SELECT setup_generation FROM owners WHERE id=?", (owner,)).fetchone()
            if row is None:
                raise OwnerError("Unregistered setup owner")
            return row[0]

    def _snapshot(self):
        """A private copy of the store, taken without writing it.

        Parallel subagents bind (a short write) while their siblings' tools
        read. The snapshot refuses a copy that meets a live journal or a
        changed file, and must: a changed store is never adopted mid-read.
        Same-process writers (sibling subagent threads) are therefore
        serialized with the read instead, so they cannot cause that refusal.
        """
        from .setup_plan import confined
        from .selection_store import read_snapshot
        with _store_locks[self.path], read_snapshot(confined(self.root.parent, self.path)) as db:
            yield db

    @contextmanager
    def connection(self, *, readonly=None):
        readonly = self.readonly if readonly is None else readonly
        if readonly:
            yield from self._snapshot()
            return
        from .selection_store import store_lock
        with _store_locks[self.path], store_lock(self.path, shared=False):
            db = sqlite3.connect(self.path, timeout=30)
            try:
                with db:
                    yield db
            finally:
                db.close()

    @staticmethod
    def identifiers(values):
        result = []
        for kind, value in values.items():
            if value is None or value == "":
                continue
            if kind not in (
                "session_id",
                "runtime_session_id",
                "stored_session_id",
                "task_id",
            ):
                raise OwnerError("Unsupported identity field")
            if (
                not isinstance(value, str)
                or value != value.strip()
                or "\0" in value
                or len(value) > 256
            ):
                raise OwnerError("Invalid session identity")
            result.append((kind, value))
        if not result:
            raise OwnerError("An active conversation is required")
        return result

    @staticmethod
    def _child(db, sid):
        return db.execute("SELECT parent_owner,child_id,lease FROM delegated WHERE session_id=?", (sid,)).fetchone()

    def _check_aliases(self, db, values, *, enroll=False):
        sid, task = values.get('session_id'), values.get('task_id')
        child = self._child(db, sid)
        for key in ('stored_session_id', 'runtime_session_id'):
            alias = values.get(key)
            if alias and alias != sid:
                other = self._child(db, alias)
                if (child or other) and (not child or not other or not child[1] or child[:2] != other[:2]):
                    raise DelegationError("Conflicting delegated session aliases")
        if task:
            claim = db.execute("SELECT child_id FROM delegated_tasks WHERE task_id=?", (task,)).fetchone()
            if claim and (not child or claim != (child[1],)):
                raise DelegationError("Conflicting delegated task alias")
            if child and not claim:
                if db.execute("SELECT 1 FROM aliases WHERE kind='task_id' AND value=?", (task,)).fetchone():
                    raise DelegationError("Existing task alias is not this child's")
                if enroll and child[1]:
                    db.execute("INSERT INTO delegated_tasks VALUES (?,?)", (task, child[1]))
        return child

    def quarantine(self, *sessions):
        """The host can dispatch even when a lifecycle hook failed. Never let a
        collided ID inherit the destination's rights; preserve compute and data.
        """
        sessions = {sid for sid in sessions if isinstance(sid, str) and sid}
        self._conflicts.update(sessions)  # fail closed even if storage failed
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            for sid in list(sessions):
                child = self._child(db, sid)
                if child:
                    if child[1]:
                        sessions.add(child[1])
                else:
                    row = db.execute("SELECT owner FROM aliases WHERE kind='session_id' AND value=?", (sid,)).fetchone()
                    if row:
                        sessions.add(row[0])
            db.executemany("INSERT OR IGNORE INTO delegation_conflicts VALUES (?)", [(sid,) for sid in sessions])

    def dispatch(self, *, allow_missing=False, **values):
        """Resolve every supplied identifier and the exact live child incarnation together."""
        ids = self.identifiers(values)
        if not values.get('session_id'):
            raise OwnerError("A proven conversation is required")
        with self.connection(readonly=True) as db:
            owner = self._resolve(db, ids, allow_missing)
            child = self._check_aliases(db, values)
            ids = (values['session_id'], owner, *(child[:2] if child else (None, None)))
            if self._conflicts.intersection(ids) or db.execute(
                    "SELECT 1 FROM delegation_conflicts WHERE session_id IN (?,?,?,?)", ids).fetchone():
                raise DelegationError("Conflicting session lifecycle; start a new conversation")
            if child and (not child[2] or not child[2].startswith(self._backend + ':')):
                raise DelegationError("Delegation ended or is not active in this backend")
            if child and owner not in (child[0], child[1]):
                raise DelegationError("Delegated owner changed")
            if child:
                generation, = db.execute("SELECT setup_generation FROM owners WHERE id=?", (child[0],)).fetchone()
                return owner, (*child, generation)
            return owner, None

    def bind(self, *, session_origin=None, parent_session_id=None, **values):
        """Bind trusted aliases to an owner.

        A delegated subagent (``parent_session_id`` from the host's identity
        snapshot) joins its delegating session's owner: same Realm, same
        permission state, never more. An unknown parent is refused rather than
        letting the subagent mint its own authority.
        """
        identifiers = self.identifiers(values)
        if not values.get("session_id"):
            raise OwnerError("A trusted conversation identity is required")
        if parent_session_id is None:
            # Nearly every tool call re-binds aliases it already has. Answer
            # that from a read so it never takes the store's write lock.
            try:
                with self.connection(readonly=True) as db:
                    self._check_aliases(db, values)
                    owners = {row[0] if row else None for kind, value in identifiers
                              for row in [db.execute("SELECT owner FROM aliases WHERE kind=? AND value=?",
                                                     (kind, value)).fetchone()]}
                    if len(owners) == 1 and None not in owners:
                        owner = next(iter(owners))
                        if db.execute("SELECT 1 FROM owners WHERE id=?", (owner,)).fetchone():
                            return owner
            except ValueError:
                # The snapshot refuses a hot journal left by a writer that died.
                # The write path below recovers it, as every bind always has.
                pass
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            parent_owner = canonical = None
            if parent_session_id is not None:
                row = db.execute("SELECT owner FROM aliases WHERE kind='session_id' AND value=?",
                                 (parent_session_id,)).fetchone()
                if row is None or self._child(db, parent_session_id):
                    raise OwnerError("Delegation requires a registered parent conversation")
                parent_owner = row[0]
                sid = values['session_id']
                existing = self._child(db, sid)
                if existing:
                    if existing[0] != parent_owner or not existing[1]:
                        raise OwnerError("Conflicting or legacy delegation; start a new subagent")
                    canonical = existing[1]
                else:
                    if db.execute("SELECT 1 FROM aliases WHERE kind='session_id' AND value=?", (sid,)).fetchone():
                        raise OwnerError("Cannot delegate an existing conversation")
                    canonical = sid
                db.execute("UPDATE delegated SET lease=NULL WHERE child_id=?", (canonical,))
                db.execute("INSERT OR REPLACE INTO delegated(session_id,parent_owner,child_id,lease) VALUES (?,?,?,?)",
                           (sid, parent_owner, canonical, self._backend + ':' + uuid.uuid4().hex))
            self._check_aliases(db, values, enroll=True)
            owners = {
                row[0]
                for kind, value in identifiers
                if (
                    row := db.execute(
                        "SELECT owner FROM aliases WHERE kind=? AND value=?",
                        (kind, value),
                    ).fetchone()
                )
            }
            if len(owners) > 1 or (parent_owner and not owners.issubset({parent_owner, canonical})):
                raise OwnerError("Conflicting session owners")
            owner = next(iter(owners)) if owners else (parent_owner or values["session_id"])
            fresh = session_origin == "fresh"
            created = db.execute("INSERT OR IGNORE INTO owners(id,execution_contract) VALUES (?,?)",
                                 (owner, "optional-targets-v1" if fresh else None)).rowcount
            db.executemany(
                "INSERT OR IGNORE INTO aliases(kind,value,owner) VALUES (?,?,?)",
                [(kind, value, owner) for kind, value in identifiers],
            )
            if created and not fresh:
                # An earlier chat first seen after the user's bulk decision.
                from .bulk_review import adopt_on_bind
                adopt_on_bind(db, self.root.parent, owner)
            return owner

    def resolve(self, *, allow_missing=False, **values):
        identifiers = self.identifiers(values)
        with self.connection(readonly=True) as db:
            return self._resolve(db, identifiers, allow_missing)

    @staticmethod
    def _resolve(db, identifiers, allow_missing):
        rows = [db.execute("SELECT owner FROM aliases WHERE kind=? AND value=?", (kind, value)).fetchone()
                for kind, value in identifiers]
        if allow_missing and all(row is None for row in rows):
            return None
        if any(row is None for row in rows) or len({row[0] for row in rows}) != 1:
            raise OwnerError("Unregistered or conflicting session owners")
        return rows[0][0]

    def delegated(self, session_id):
        """The owner a subagent session was delegated from, else None."""
        with self.connection(readonly=True) as db:
            row = db.execute("SELECT parent_owner FROM delegated WHERE session_id=?", (session_id,)).fetchone()
        return row[0] if row else None

    def separate_owners(self, owner):
        """Separate Realms that subagents of ``owner`` opted into."""
        with self.connection(readonly=True) as db:
            return [row[0] for row in db.execute("SELECT id FROM owners WHERE parent_owner=?", (owner,))]

    def separate(self, parent_owner, **values):
        """Move one subagent's aliases to its own owner, never above the parent.

        The new owner copies the parent's routing mode and is optional-targets
        only because the caller has already required that of the parent.
        """
        identifiers = self.identifiers(values)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            child = self._check_aliases(db, values, enroll=True)
            if not child or child[0] != parent_owner or not child[2] or not child[2].startswith(self._backend + ':'):
                raise OwnerError("Delegation is not active")
            owner = child[1]
            row = db.execute("SELECT parent_owner FROM owners WHERE id=?", (owner,)).fetchone()
            if row is not None and row[0] != parent_owner:
                raise OwnerError("Conflicting session owners")
            mode = db.execute("SELECT mode FROM owners WHERE id=?", (parent_owner,)).fetchone()
            db.execute("INSERT OR IGNORE INTO owners(id,execution_contract,mode,parent_owner) VALUES (?,?,?,?)",
                       (owner, "optional-targets-v1", mode[0] if mode else None, parent_owner))
            # Move only the proven lineage, never a sibling's or parent's aliases.
            db.execute("UPDATE aliases SET owner=? WHERE owner=? AND ((kind='task_id' AND value IN "
                       "(SELECT task_id FROM delegated_tasks WHERE child_id=?)) OR (kind IN "
                       "('session_id','stored_session_id','runtime_session_id') AND value IN "
                       "(SELECT session_id FROM delegated WHERE child_id=?)))", (owner, parent_owner, owner, owner))
            db.executemany("INSERT OR IGNORE INTO aliases(kind,value,owner) VALUES (?,?,?)",
                           [(kind, value, owner) for kind, value in identifiers])
        return owner

    def permission(self, owner):
        with self.connection(readonly=True) as db:
            row = db.execute("SELECT execution_contract,mode,permission_receipt,parent_owner FROM owners WHERE id=?",
                             (owner,)).fetchone()
        if row is None:
            raise OwnerError("Unregistered permission owner")
        contract, mode, receipt, parent = row
        state = permission_state(self.root.parent, owner, contract, mode, receipt)
        if parent is not None:
            # A subagent's separate Realm follows its parent live: a later hold
            # or /realm off on the parent applies to it too.
            held = self.permission(parent)
            if held["state"] != "optional":
                state = held["state"]
            if held["stored_mode"] == "host":
                mode = "host"
        return {"state": state, "contract": contract, "stored_mode": mode, "receipt": receipt}

    def mode(self, owner, default):
        with self.connection(readonly=True) as db:
            row = db.execute("SELECT o.mode,p.mode FROM owners o LEFT JOIN owners p ON p.id=o.parent_owner "
                             "WHERE o.id=?", (owner,)).fetchone()
        if row is None:
            return default
        # A parent turned off turns its subagents' separate Realms off too.
        return "host" if row[1] == "host" else row[0] or default

    def kind(self, owner, default):
        with self.connection(readonly=True) as db:
            row = db.execute(
                "SELECT realm_kind FROM owners WHERE id=?", (owner,)
            ).fetchone()
        return row[0] or default if row else default

    def aliases(self, owner):
        with self.connection(readonly=True) as db:
            return tuple(
                row[0]
                for row in db.execute(
                    "SELECT DISTINCT value FROM aliases WHERE owner=?", (owner,)
                )
            )

    def set_mode(self, owner, mode):
        if mode not in ("realm", "host", "ask"):
            raise ValueError("Invalid realm mode")
        with self.connection() as db:
            if mode == "host":
                # Disable cannot confer ordinary execution on a held legacy owner.
                db.execute("UPDATE owners SET execution_contract='legacy-held-v0' "
                           "WHERE id=? AND execution_contract IS NULL AND mode IS NOT 'host'", (owner,))
            db.execute("UPDATE owners SET mode=? WHERE id=?", (mode, owner))

    def set_kind(self, owner, kind):
        from .config import KINDS

        if kind is not None and kind not in KINDS:
            raise ValueError("Invalid realm kind")
        with self.connection() as db:
            db.execute("UPDATE owners SET realm_kind=? WHERE id=?", (kind, owner))

    def requested_kind(self, owner):
        with self.connection(readonly=True) as db:
            row = db.execute("SELECT requested_kind FROM owners WHERE id=?", (owner,)).fetchone()
        return row[0] if row else None

    def selection(self, owner):
        with self.connection(readonly=True) as db:
            return db.execute("SELECT realm_kind,requested_kind,request_state FROM owners WHERE id=?", (owner,)).fetchone()

    def request_kind(self, owner, kind, state=None):
        from .config import KINDS
        if kind not in KINDS:
            raise ValueError("Invalid requested realm kind")
        with self.connection() as db:
            db.execute("UPDATE owners SET requested_kind=?,request_state=? WHERE id=?", (kind, state, owner))


class SetupError(ValueError):
    """Missing prerequisites, safe to expose with administrative recovery steps."""


def setup_status(*, driver_executable=None, preflight=False):
    from .prerequisites import manual_step, native_tools, package_guidance
    import sys

    from .config import driver_path
    from .install_driver import execution_verified

    driver = driver_executable if driver_executable is not None else driver_path()
    missing = []
    if sys.platform != "linux":
        missing.append("Linux")
    if not (execution_verified(driver, preflight=True) if preflight else execution_verified(driver)):
        missing.append("pinned Cua driver (run hermes realms install-driver in this profile)")
    guidance = package_guidance(name for name, path in native_tools().items() if not path)
    missing.extend(guidance['missing'])
    return {
        "ready": not missing, "package_command": guidance['command'],
        "fix": "Run hermes realms setup on the owning backend.",
        "message": ("Realms setup required: " + "; ".join(missing) + ". " + manual_step(guidance)
                    + "Run hermes realms doctor in this profile; host fallback is disabled.")
        if missing else "Realms dependencies are available.",
    }


def requirements_available(*, driver_executable=None):
    return setup_status(driver_executable=driver_executable)["ready"]


def vm_setup_status(home=None):
    """Readiness of the Omarchy VM kind, reported separately from the labwc one.

    A profile with a working labwc realm and no VM base image is *ready* — it
    just cannot use the VM kind yet. Folding the two together would block the
    default realm on a 5 GB download nobody asked for.
    """
    from .vm_manager import preflight
    from .prerequisites import manual_step

    try:
        report = preflight(home)
    except (ValueError, OSError) as exc:
        return {"ready": False, "message": "Omarchy VM unavailable: " + str(exc) + ". Run hermes realms vm doctor in the owning profile."}
    if report["ok"]:
        return {"ready": True, "message": "Omarchy VM realm dependencies are available."}
    return {
        "ready": False, "package_command": report['package_guidance']['command'],
        "fix": "Run hermes realms setup --vm on the owning backend.",
        "message": (
            "Omarchy VM realm setup required: "
            + "; ".join(report["missing"])
            + ". " + manual_step(report["package_guidance"])
            + ("Run hermes realms vm install to build the base image; " if not report["base_image"]["present"] else "Run hermes realms vm doctor after correcting the missing prerequisites; ")
            + "host fallback is disabled."
        ),
    }


# Profile-keyed infrastructure only; current/focused identity never lives here.
_services = {}


def get_integration(home=None):
    from hermes_constants import get_hermes_home

    home = Path(home if home is not None else get_hermes_home()).resolve()
    if home not in _services:
        _services[home] = RealmIntegration(home)
    return _services[home]


# Keys stripped even if absent at registration: later ambient/shell snapshots
# must not resurrect a host display, portal, bus, driver or input endpoint.
HOST_ENV_KEYS = frozenset(
    {
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "XDG_RUNTIME_DIR",
        "DBUS_SESSION_BUS_ADDRESS",
        "DBUS_STARTER_ADDRESS",
        "DBUS_STARTER_BUS_TYPE",
        "AT_SPI_BUS_ADDRESS",
        "HYPRLAND_INSTANCE_SIGNATURE",
        "HYPRLAND_CMD",
        "SWAYSOCK",
        "I3SOCK",
        "YDOTOOL_SOCKET",
        "CUA_INJECT_SOCKET",
        "CUA_DRIVER_SOCKET",
        "CUA_DRIVER_RS_SOCKET",
        "CUA_DRIVER_RS_SESSION",
        "CUA_DRIVER_RS_STATE_DIR",
        "CUA_DRIVER_RS_PERMISSION_MODE",
        "CUA_DRIVER_PERMISSION_MODE",
        "CUA_DRIVER_RS_BYPASS_APPROVALS",
        "SESSION_MANAGER",
        "XAUTHORITY",
        "DESKTOP_STARTUP_ID",
        "XDG_ACTIVATION_TOKEN",
        "GTK_USE_PORTAL",
        "GTK_MODULES",
        "GTK3_MODULES",
        "GIO_EXTRA_MODULES",
        "QT_QPA_PLATFORMTHEME",
        "QT_PLUGIN_PATH",
        "GTK_PATH",
        "GDK_DEBUG",
        "PIPEWIRE_REMOTE",
        "PULSE_SERVER",
        "SSH_AUTH_SOCK",
        "GPG_AGENT_INFO",
    }
)


class RealmIntegration:
    def __init__(self, home):
        from .manager import Manager
        import threading

        self.manager = Manager(home)
        self.home = self.manager.home
        self.owners = OwnershipStore(self.home)
        from .config import driver_path

        self.driver_executable = driver_path(self.home)
        self._attachments = {}
        # Cold starts realized by a selection, so a subagent that selected the
        # same not-yet-started session Realm can use it (target_contexts).
        self._cold_starting = set()
        self._cold_starts = {}
        self._target_contexts = {}
        self._target_disposers = []
        self._lock = threading.RLock()
        from .windows import WindowCounter

        self._window_counter = WindowCounter()
        self._vm = None
        self._activation_config = None
        self.preparation = (None, None)
        self._setup_owners = set()
        self._setup_request_sources = {}
        self._unloaded = False
        import uuid
        self._permission_backend = uuid.uuid4().hex

    @property
    def vm(self):
        """The VM kind's manager, built on first use.

        Deferred because the labwc realm must keep working on a host with no
        QEMU at all, and because reading VM config costs a config load that
        every non-VM session would otherwise pay.
        """
        with self._lock:
            from .config import Config
            from .vm_manager import VmManager

            config = self._activation_config or Config.load(self.home)
            if self._vm is None or self._vm.config != config:
                self._vm = VmManager(self.home)
                # The constructor may observe a newer config. Only the captured
                # snapshot governs this startup; never retain a removed override.
                self._vm.config = config
            return self._vm

    def reserve_setup(self, owner):
        from .permission_transition import require_optional
        require_optional(self, owner)
        with self._lock, self.owners.activation_guard(owner):
            if self._unloaded:
                raise OwnerError("Realms integration has been unloaded")
            generation = self.owners.setup_generation(owner, revoke=True)
            self._setup_owners.add(owner)
            return generation

    def finish_setup(self, owner):
        with self._lock:
            self._setup_owners.discard(owner)

    def activate_setup(self, owner, kind, config, generation, identity):
        """Eager setup activation with revocable authority and a frozen config.

        Unlike plain /realm on, setup success means an owned desktop exists.
        The owner lock covers both the lease check and the complete activation;
        off/finalize either revoke first or wait and tear the new desktop down.
        """
        from .config import Config

        expected = Config(**config)
        with self._lock, self.owners.activation_guard(owner):
            from .permission_transition import require_optional
            require_optional(self, owner)
            if self._unloaded or self.owners.setup_generation(owner) != generation:
                raise OwnerError("Setup activation was revoked")
            if self.owners.resolve(session_id=owner, **identity) != owner:
                raise OwnerError("Setup ownership changed")
            if Config.load(self.home) != expected:
                raise SetupError("Setup configuration changed; prepare again")
            if kind == "omarchy-vm" and expected.vm.omarchy_vm_path:
                raise SetupError("Setup requires the pinned vendored VM installer")
            previous_config = self.manager.config
            self._activation_config = expected
            self.manager.config = expected
            try:
                self._activate(owner, [kind], eager=True)
            finally:
                self.manager.config = previous_config
                self._activation_config = None

    def kind(self, owner):
        return self.owners.kind(owner, self.manager.config.default_kind)

    def select_computer_use_target(self, *, session_id, task_id=None):
        from .target_contexts import select_for
        return select_for(self, "cua", session_id=session_id, task_id=task_id)

    def select_terminal_target(self, *, command, session_id, task_id=None):
        from .target_contexts import select_for
        return select_for(self, "terminal", command=command, session_id=session_id, task_id=task_id)

    def computer_use_context(self, *, session_id, task_id=None):
        """Resolve a private CUA target without replacing caller identity."""
        from .target_contexts import context_for
        owner = self.bind(session_id=session_id, task_id=task_id)
        return context_for(self, owner, "cua")

    def terminal_context(self, *, command, session_id, task_id=None):
        """Explicit named-target commands retain the canonical terminal policy."""
        from .target_contexts import context_for, _access_epoch
        from .host_guard import host_escape
        from .target_contexts import SessionExecutionError
        owner = self.bind(session_id=session_id, task_id=task_id)
        if self.kind(owner) == "realm" and (reason := host_escape(command)):
            raise SessionExecutionError(reason)
        context = context_for(self, owner, "terminal")
        record = self._attachments[owner]
        _access_epoch(self, owner, record[2])
        return context

    def execution_middleware(self, **kwargs):
        from .permission_transition import middleware
        return middleware(self, **kwargs)

    def bind(self, *, hermes_home=None, profile=None, surface=None, session_origin=None,
             parent_session_id=None, **identity):
        if hermes_home is not None and Path(hermes_home).resolve() != self.home:
            raise OwnerError("Profile ownership mismatch")
        if session_origin == "fresh":
            from .permission_transition import _resources
            if _resources(self, identity.get("session_id")):
                session_origin = "resume"
        return self.owners.bind(
            session_origin=session_origin,
            parent_session_id=parent_session_id,
            **{
                key: identity.get(key)
                for key in (
                    "session_id",
                    "stored_session_id",
                    "runtime_session_id",
                    "task_id",
                )
            }
        )

    def compacted(self, *, session_id, old_session_id, **context):
        if not old_session_id or session_id == old_session_id:
            return
        with self._lock:
            try:
                self._compact_alias(old_session_id, session_id)
            except Exception:
                self.owners.quarantine(old_session_id, session_id)
                raise

    def _compact_alias(self, old_session_id, session_id):
        self.owners.identifiers({"session_id": session_id})
        with self.owners.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if old_session_id in self.owners._conflicts or db.execute(
                    "SELECT 1 FROM delegation_conflicts WHERE session_id=?", (old_session_id,)).fetchone():
                raise OwnerError("Compaction source is ambiguous")
            old = db.execute("SELECT owner FROM aliases WHERE kind='session_id' AND value=?",
                             (old_session_id,)).fetchone()
            new = db.execute("SELECT owner FROM aliases WHERE kind='session_id' AND value=?",
                             (session_id,)).fetchone()
            child = self.owners._child(db, old_session_id)
            if not old or (new and (old != new or child != self.owners._child(db, session_id))):
                raise OwnerError("Compaction ownership mismatch")
            db.execute("INSERT OR IGNORE INTO aliases(kind,value,owner) VALUES ('session_id',?,?)",
                       (session_id, old[0]))
            if child:
                db.execute('INSERT OR IGNORE INTO delegated(session_id,parent_owner,child_id,lease) VALUES (?,?,?,?)',
                           (session_id, *child))
                db.execute('UPDATE delegated SET lease=NULL WHERE session_id=?', (old_session_id,))

    def child_started(self, *, parent_session_id, child_session_id):
        with self._lock:
            try:
                parent, _ = self.owners.dispatch(session_id=parent_session_id)
                with self.owners.activation_guard(parent):
                    return self.bind(session_id=child_session_id, parent_session_id=parent_session_id)
            except Exception:
                self.owners.quarantine(child_session_id)
                raise

    def child_select_separate(self, arguments, identity, grant):
        from .permission_transition import require_optional
        if arguments.count('--separate') != 1 or any(a not in ('--separate', 'omarchy', 'realm') for a in arguments):
            raise ValueError("Use on --separate [omarchy]")
        parent = grant[0]
        with self._lock, self.owners.activation_guard(parent):
            owner, current = self.owners.dispatch(**identity)
            if grant != current:
                raise OwnerError("Delegation changed")
            require_optional(self, owner)
            if self.owners.mode(owner, None) == 'host':
                raise OwnerError("Realm use is disabled for this conversation")
            separate = self.owners.separate(parent, **identity)
            return self._command_on(separate, [a for a in arguments if a != '--separate'], {**identity, '_agent': True})

    def child_stopped(self, *, parent_session_id, child_session_id, **kw):
        parent = self.owners.resolve(session_id=parent_session_id)
        if self.owners.delegated(parent_session_id):
            raise OwnerError("Delegation requires the owning parent")
        with self._lock, self.owners.activation_guard(parent), self.owners.connection() as db:
            if child_session_id is None:
                # An incomplete stop cannot identify which child is still live.
                db.execute('UPDATE delegated SET lease=NULL WHERE parent_owner=?', (parent,))
            else:
                db.execute('UPDATE delegated SET lease=NULL WHERE parent_owner=? AND child_id IN '
                           '(SELECT child_id FROM delegated WHERE session_id=?)', (parent, child_session_id))

    def records(self, owner):
        return [
            record for record in self.manager.list() if record["session_id"] == owner
        ]

    def vm_records(self, owner):
        return [r for r in self.vm.list() if r["session_id"] == owner]

    def _running_records(self, owner):
        records = self.vm_records(owner) if self.kind(owner) == "omarchy-vm" else self.records(owner)
        return [record for record in records if record.get("status") == "running"]

    def status(self, owner, *, session_id=None):
        from .lifecycle import RealmError
        from .permission_transition import held_status
        permission = self.owners.permission(owner)
        try:
            vm_setup = vm_setup_status(self.home)
        except RealmError as exc:
            # Observation can show the other kind; allocation must still raise
            # the original ownership error, not offer to install over the base.
            vm_setup = {"ready": False, "message": f"{exc}. Inspect the owning profile with hermes realms vm doctor."}
        job_owner, job = self.preparation
        info = {"preparation": job if owner == job_owner else None, "profile_home": str(self.home), "session_id": session_id,
                "setup": setup_status(driver_executable=self.driver_executable, preflight=True),
                "vm_setup": vm_setup,
                "watch": {"local": "For a live desktop, use /realm watch or the Watch button above the Desktop composer.",
                          "remote": "On the owning backend run hermes realms view ID over SSH. Run the printed SSH tunnel command on the viewing device and open the link there. Do not share the ticket."},
                "regular_isolation": "The private desktop shares the host filesystem, network and kernel. Use $TMPDIR for Realm-local temp files; absolute /tmp is shared with the host."}
        if permission["state"] != "optional":
            return {**held_status(self, owner, permission), **info, "selected_kind": None,
                    "active_target": None, "failed_requested_kind": None}
        from .status_snapshot import records
        rows = records(self, owner)
        stored, requested, outcome = self.owners.selection(owner)
        kind = stored or self.manager.config.default_kind
        mode = self.owners.mode(owner, self.manager.config.default_mode)
        live = [r for r in rows if r['kind'] == kind and r['state'] == 'live']
        active = {k: live[0][k] for k in ('kind', 'id')} if len(live) == 1 and mode == 'realm' else None
        selected = (stored or (kind if active else None)) if mode == 'realm' else None
        failed = requested if outcome == 'failed' or (outcome is None and requested and requested != kind) else None
        return {
            **info, "selected_kind": selected, "active_target": active,
            "failed_requested_kind": failed, "request_state": outcome,
            "requested": requested is not None or bool(rows),
            "permission": permission,
            "requested_kind": requested or (kind if rows else None),
            "mode": mode,
            "kind": kind,
            "realms": rows,
        }

    def watch(self, owner, realm_id):
        from .bridge import get_profile_viewer
        from .lifecycle import validate_live

        record = next((r for r in self.records(owner) if r["id"] == realm_id), None)
        if record is None:
            # A VM realm's viewer is QEMU's own VNC socket, which speaks the same
            # RFB the bridge already proxies for wayvnc.
            record = next(
                (r for r in self.vm_records(owner) if r["id"] == realm_id), None
            )
            if record is None:
                raise OwnerError("Realm ownership mismatch")
            self.vm.validate(realm_id)
        else:
            validate_live(record)
        viewer = get_profile_viewer(self.home).start()
        token = viewer.issue(realm_id, can_control=True, ttl=300)
        return {"url": viewer.origin + "/realms/" + realm_id + "/view#ticket=" + token}

    USAGE = (
        "Use /realm on [omarchy]|off|status|review [unused]|size WIDTHxHEIGHT|stop|repair|watch|shot"
        "|push SOURCE [DEST]|pull GUEST_PATH LOCAL_PATH"
    )

    def command(self, raw, **identity):
        import shlex

        owner = self.bind(**identity)
        parts = shlex.split(raw)
        action = parts[0] if parts else "status"
        if action not in ("status", "stop", "watch", "off", "review"):
            from .permission_transition import require_optional
            require_optional(self, owner)
        handler = self._COMMANDS.get(action)
        if handler is None:
            raise ValueError(self.USAGE)
        result = handler(self, owner, parts[1:], identity)
        return self.status(owner, session_id=identity.get("session_id")) if result is None else result

    def _command_on(self, owner, arguments, identity):
        """``/realm on`` selects private routing; ``/realm on omarchy`` its kind.

        The kind is a property of this conversation, so a later plain
        ``/realm on`` in the same chat keeps the kind that was chosen.
        Subagents share this Realm; ``--separate`` gives one its own.
        """
        if "--separate" in arguments:
            owner = self._separate(owner, identity)
            arguments = [a for a in arguments if a != "--separate"]
        with self._lock, self.owners.activation_guard(owner):
            # An explicit stored off differs from an unset profile default.
            from .permission_transition import require_optional
            require_optional(self, owner)
            # Check under the same lock as Disable, before revoking setup intent.
            if identity.get("_agent") and self.owners.mode(owner, None) == "host":
                raise OwnerError(
                    "Realm use is disabled for this conversation. The user must "
                    "re-enable it with /realm on or the desktop setup controls; "
                    "ordinary tools remain available."
                )
            self.owners.setup_generation(owner, revoke=True)
            record = self._activate(owner, arguments, agent=bool(identity.get('_agent')))
            if identity.get('_agent'):
                status = self.status(owner, session_id=identity.get('session_id'))
                target = status.get('active_target')
                if target and record and target['id'] == record['id']:
                    status['environment'] = self._environment(target)
                return status

    def _environment(self, target):
        keys = ('DISPLAY', 'WAYLAND_DISPLAY', 'HOME', 'USER')
        if target['kind'] == 'realm':
            import pwd
            env = self.manager.env(target['id'])
            return {**{k: env.get(k) for k in keys}, 'USER': pwd.getpwuid(os.getuid()).pw_name}
        # Read in the guest desktop account, not the host-side SSH wrapper.
        from .vm_launch import guest_script
        import json
        cmd = ['python3', '-I', '-S', '-c', 'import os,json; print(json.dumps({k:os.getenv(k) for k in ' + repr(keys) + '}))']
        reply = self.vm.guest_run(target['id'], ['sh', '-c', guest_script(cmd, '/')], timeout=20)
        if reply['returncode']:
            raise ValueError('Guest selected, but its desktop environment could not be verified')
        env = json.loads(reply['stdout'].strip().splitlines()[-1])
        return {k: env[k] for k in keys}

    def _separate(self, owner, identity):
        """A subagent's opt-in clean Realm, with at most its parent's authority."""
        from .permission_transition import require_optional
        session_id = identity.get("session_id")
        parent = self.owners.delegated(session_id) if session_id else None
        if parent is None:
            raise OwnerError("A separate Realm is only for a delegated subagent; this conversation's own Realm is its session Realm")
        with self._lock, self.owners.activation_guard(parent):
            require_optional(self, owner)
            if identity.get("_agent") and self.owners.mode(owner, None) == "host":
                raise OwnerError(
                    "Realm use is disabled for this conversation. The user must "
                    "re-enable it with /realm on or the desktop setup controls; "
                    "ordinary tools remain available."
                )
            return self.owners.separate(parent, **{
                key: identity.get(key) for key in ("session_id", "stored_session_id", "runtime_session_id", "task_id")})

    def _activate(self, owner, arguments, *, eager=False, agent=False):
        from .config import Config, KINDS

        if len(arguments) > 1:
            raise ValueError(self.USAGE)
        with self._lock:
            previous_kind = self.kind(owner)
            previous_mode = self.owners.mode(owner, self.manager.config.default_mode)
            requested = {"omarchy": "omarchy-vm"}.get(arguments[0], arguments[0]) if arguments else previous_kind
            if requested not in KINDS:
                raise ValueError("Use /realm on [omarchy]")

            prior_selected = self.owners.kind(owner, None)
            self.owners.request_kind(owner, requested, 'pending')
            try:
                # Check before retiring the old desktop or publishing a new kind.
                setup = vm_setup_status(self.home) if requested == "omarchy-vm" else setup_status(driver_executable=self.driver_executable)
                if not setup["ready"]:
                    raise SetupError(setup.get("fix", setup["message"]) if agent else setup["message"])
                if requested != previous_kind:
                    self._stop(owner)
                self.owners.set_kind(owner, requested)
                self.owners.set_mode(owner, "realm")
                try:
                    record = None
                    if requested == "omarchy-vm" or eager or agent:
                        # The model needs live diagnostics now. The human slash
                        # command can still opt into lazy regular allocation.
                        from .bridge import get_profile_viewer
                        get_profile_viewer(self.home)  # initialize control authority on activation, not on status
                        record = self.ready(owner)
                    if eager and Config.load(self.home) != self._activation_config:
                        raise SetupError("Setup configuration changed during startup; prepare again")
                except BaseException:
                    try:
                        self._stop(owner)
                    finally:
                        self.owners.set_kind(owner, prior_selected)
                        self.owners.set_mode(owner, previous_mode)
                    raise
            except BaseException:
                self.owners.request_kind(owner, requested, 'failed')
                raise
            self.owners.request_kind(owner, requested, 'selected')
            return record

    def _command_off(self, owner, arguments, identity):
        if arguments:
            raise ValueError(self.USAGE)
        with self._lock, self.owners.activation_guard(owner):
            self.owners.setup_generation(owner, revoke=True)
            self.owners.set_mode(owner, "host")
            from .target_contexts import release_targets
            # Disable agent use, not the human's desktop or its workspace.
            for separate in self.owners.separate_owners(owner):
                release_targets(self, separate)
            release_targets(self, owner)

    def _command_stop(self, owner, arguments, identity):
        self.stop(owner)

    def _command_status(self, owner, arguments, identity):
        return None

    def _command_review(self, owner, arguments, identity):
        from .permission_transition import review_manual
        if identity.get("_agent") or arguments not in ([], ["unused"], ["--all-unused"]):
            raise OwnerError("Permission conversion requires manual native review. "
                             "Use /realm review, or /realm review unused for every earlier chat with no Realm use")
        if arguments:
            # Typing this command is the user's decision for every such chat.
            from .bulk_review import release
            with self._lock:
                return release(self.home, provenance="slash-command")
        return review_manual(self, owner, identity)

    def _command_repair(self, owner, arguments, identity):
        from .target_contexts import _access_epoch, release_targets

        if arguments:
            raise ValueError("Use /realm repair (CUA connection only)")
        with self._lock:
            records = self._running_records(owner)
            if not records:
                raise ValueError("Realm is not running; repair never creates a replacement")
            for record in records:
                _access_epoch(self, owner, record["id"])
            release_targets(self, owner, purpose="cua")
        return {"message": "CUA connection reset; next computer-use reconnects"}

    def _command_size(self, owner, arguments, identity):
        from .target_contexts import _access_epoch

        if len(arguments) != 1:
            raise ValueError("Use /realm size WIDTHxHEIGHT")
        with self._lock, self.owners.activation_guard(owner):
            if self.kind(owner) != "realm":
                raise ValueError("Resize is available only for a selected regular Realm")
            records = self._running_records(owner)
            if not records:
                raise ValueError(
                    "Realm is not running; enable it and run a desktop action first"
                )
            _access_epoch(self, owner, records[0]["id"])
            self.manager.resize(records[0]["id"], arguments[0])

    def _command_shot(self, owner, arguments, identity):
        from .target_contexts import _access_epoch

        if arguments:
            raise ValueError("Use /realm shot (own-session capture only)")
        import hashlib
        import shutil
        import struct
        import tempfile

        records = self._running_records(owner)
        if not records:
            raise ValueError("Realm is not running; host fallback is disabled")
        realm_id = records[0]["id"]
        epoch = _access_epoch(self, owner, realm_id)
        capture = "grim"
        if self.kind(owner) == "realm":
            source = self.manager
            self.manager.env(realm_id)  # Validate before creating any artifact.
        else:
            source = self.vm
            self.vm.validate(realm_id)
            capture = "grim-in-guest"
        directory = Path(
            tempfile.mkdtemp(prefix="shot-", dir=self.manager.registry.root)
        )
        try:
            target = Path(source.shot(realm_id, directory / "screen.png"))
            target.chmod(0o600)
            data = target.read_bytes()
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError(
                    "Realm capture did not return a PNG; host fallback is disabled"
                )
            width, height = struct.unpack(">II", data[16:24])
            result = {
                "realm_id": realm_id,
                "path": str(target),
                "mime_type": "image/png",
                "width": width,
                "height": height,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "capture": capture,
                "fallback": True,
            }
            if _access_epoch(self, owner, realm_id) != epoch:
                raise PermissionError("Realm control changed during capture; pixels discarded")
            return result
        except BaseException:
            shutil.rmtree(directory)
            raise

    def _command_watch(self, owner, arguments, identity):
        records = self._running_records(owner)
        if not records:
            raise ValueError("Realm is not running")
        if identity.get("surface") == "gateway":
            raise ValueError(
                "Remote viewers require an explicit viewer tunnel; use the local desktop Watch action"
            )
        return self.watch(owner, records[0]["id"])

    def _command_push(self, owner, arguments, identity):
        """Copy a host path into the VM guest. Copying IS the boundary."""
        if not 1 <= len(arguments) <= 2:
            raise ValueError("Use /realm push SOURCE [GUEST_PATH]")
        return self._transfer('push', owner, arguments, identity)

    def _command_pull(self, owner, arguments, identity):
        if len(arguments) != 2:
            raise ValueError("Use /realm pull GUEST_PATH LOCAL_PATH")
        return self._transfer('pull', owner, arguments, identity)

    def _transfer(self, action, owner, arguments, identity):
        from .target_contexts import _access_epoch, compute_identity
        from .viewer_state import ControlAuthority
        def snapshot():
            record = self._vm_record(owner)
            return (record['id'], compute_identity(record), _access_epoch(self, owner, record['id']),
                    self.owners.setup_generation(owner))
        selected = snapshot()
        with self._lock, self.owners.activation_guard(owner), ControlAuthority.agent_dispatch(self.home / 'realms/viewer'):
            if selected != snapshot():
                raise OwnerError('VM or control changed; request a fresh transfer')
            transfer = self.vm.push if action == 'push' else self.vm.pull
            return transfer(selected[0], *arguments)

    def _vm_record(self, owner):
        records = self._running_records(owner) if self.kind(owner) == "omarchy-vm" else []
        if not records:
            raise ValueError(
                "No Omarchy VM realm is running for this conversation; "
                "use /realm on omarchy first"
            )
        return records[0]

    def _command_setup(self, owner, arguments, identity):
        if (identity.get('_agent') or identity.get('surface') != 'local'
                or self.owners.delegated(identity.get('session_id'))):
            raise OwnerError('Setup requires the owner on the backend CLI or Desktop')
        if arguments not in ([], ['vm']):
            raise ValueError('Use /realm setup [vm]')
        from .preparation import start
        return start(self, owner, bool(arguments))

    _COMMANDS = {
        "setup": _command_setup,
        "on": _command_on,
        "off": _command_off,
        "stop": _command_stop,
        "repair": _command_repair,
        "status": _command_status,
        "review": _command_review,
        "size": _command_size,
        "shot": _command_shot,
        "watch": _command_watch,
        "push": _command_push,
        "pull": _command_pull,
    }

    def _valid(self, record, owner):
        from .lifecycle import validate_live

        if self.owners.mode(owner, self.manager.config.default_mode) != "realm":
            return False
        current = next(
            (r for r in self.records(owner) if r["id"] == record["id"]), None
        )
        if current is None or current["generation"] != record["generation"]:
            return False
        validate_live(current)
        return True

    def ready(self, owner, *, before_start=None):
        """Start or reuse a private target without changing parent execution."""
        from .permission_transition import require_optional
        require_optional(self, owner)
        if self.owners.permission(owner)["receipt"] and self.owners.mode(owner, None) != "realm":
            raise OwnerError("Private testing is disabled or unselected; explicitly select it before target use")
        requested = self.owners.requested_kind(owner)
        if requested is not None and requested != self.kind(owner):
            raise SetupError("The requested target is not active; complete its setup or explicitly select another kind")
        if requested is None:
            self.owners.request_kind(owner, self.kind(owner))
        if self.kind(owner) == "omarchy-vm":
            return self._ready_vm(owner, before_start=before_start)
        with self._lock:
            if not self._running_records(owner):
                setup = setup_status(driver_executable=self.driver_executable)
                if not setup["ready"]:
                    raise SetupError(setup["message"])
            if before_start is not None:
                before_start()
            record = self.manager.start(owner, **({"before_start": before_start} if before_start else {}))
            self._attachments[owner] = (record["generation"], (), record["id"])
            return record

    def _vm_valid(self, record, owner):
        from .vm_manager import VmError
        from .target_contexts import compute_identity

        if self.owners.mode(owner, self.manager.config.default_mode) != "realm":
            return False
        if self.kind(owner) != "omarchy-vm":
            return False
        try:
            current = self.vm.validate(record["id"])
        except (OwnerError, VmError, OSError):
            return False
        return compute_identity(current) == compute_identity(record)

    def _ready_vm(self, owner, *, before_start=None):
        """VM lifetime belongs to the backend; ordinary tools stay on the host."""
        def before_allocate():
            setup = vm_setup_status(self.home)
            if not setup["ready"]:
                raise SetupError(setup["message"])

        with self._lock:
            if before_start is not None:
                before_start()
            record = self.vm.start(owner, before_allocate=before_allocate,
                                   **({"before_start": before_start} if before_start else {}))
            self._attachments[owner] = (record["generation"], (), record["id"])
            return record

    def input_allowed(self, realm_id):
        # A shared profile viewer authority must be available before input.
        from .bridge import get_profile_viewer

        return not get_profile_viewer(self.home).is_controlled(realm_id)

    def stop(self, owner, *, only=None):
        """Stop ``owner``'s realms; with ``only``, refuse unless that realm is still running.

        ``only`` is checked under the activation guard, so a realm that replaced the one the
        caller saw (a kind switch in another process) is never the one stopped.
        """
        # Legacy owners may predate activation locks. Refuse before creating
        # one, then recheck after acquiring it before any authority change.
        self.manager.preflight_stop(owner)
        with self._lock, self.owners.activation_guard(owner):
            if only is not None and not any(r["id"] == only for r in self._running_records(owner)):
                raise ValueError("Realm is not running")
            self.manager.preflight_stop(owner)
            self.owners.setup_generation(owner, revoke=True)
            self._stop(owner)

    def _stop(self, owner):
        """Teardown while the caller holds the owner activation guard."""
        from .target_contexts import release_targets

        with self._lock:
            records = self.manager.preflight_stop(owner)
            release_targets(self, owner)
            self._attachments.pop(owner, None)
            self._cold_starts.pop(owner, None)
            for record in records:
                from .bridge import get_profile_viewer

                get_profile_viewer(self.home).revoke(record["id"])
                self.manager.stop(record["id"])
            if self._vm is None and self.kind(owner) != "omarchy-vm":
                return
            from .vm_manager import VmError

            try:
                for record in self.vm_records(owner):
                    from .bridge import get_profile_viewer

                    get_profile_viewer(self.home).revoke(record["id"])
                    self.vm.stop(record["id"])
            except (VmError, OwnerError, OSError, ValueError):
                import logging

                logging.getLogger(__name__).exception("VM realm teardown failed")

    def reset(self, **identity):
        """A context reset is not a teardown boundary — keep the realm.

        ``on_session_reset`` means "same session, fresh context" (``/new``,
        ``/clear``, or simply the gateway building this session's agent). The
        realm was asked for explicitly and may hold minutes of work, so it
        outlives the transcript that happens to be in front of it; only
        ``finalize`` ends it. Reaping is never lost by keeping it: real
        finalize, the per-guest systemd owner watcher, and idle expiry all
        still apply.

        Reconciliation is the one thing worth doing here, and only when a
        ``VmManager`` already exists: a reset on a labwc-only host must not be
        what finally constructs one, because the ``vm`` property is deferred
        precisely so a host with no QEMU never pays for it.
        """
        if self._vm is None:
            return
        from .vm_manager import VmError

        try:
            self.vm.list()
        except (VmError, OwnerError, OSError, ValueError):
            import logging

            logging.getLogger(__name__).warning(
                "VM realm reconciliation on reset failed", exc_info=True)

    def finalize(self, **identity):
        keys = {
            key: identity.get(key)
            for key in (
                "session_id",
                "stored_session_id",
                "runtime_session_id",
                "task_id",
            )
        }
        if keys["session_id"] and self.owners.delegated(keys["session_id"]):
            # A subagent finishing is not the session ending: the Realm, shared
            # or separate, belongs to the delegating session.
            parent = self.owners.delegated(keys['session_id'])
            self.child_stopped(parent_session_id=parent, child_session_id=keys['session_id'])
            return
        owner, _ = self.owners.dispatch(allow_missing=True, **keys)
        if owner is not None:
            with self._lock:
                self.child_stopped(parent_session_id=keys['session_id'], child_session_id=None)
                for separate in self.owners.separate_owners(owner):
                    self.stop(separate)
                self.stop(owner)
                self._setup_request_sources.pop(owner, None)

    def unload(self):
        from .bridge import close_profile_viewer

        with self._lock:
            # Closing the shared viewer affects even unattached recovery rows.
            # Refuse the entire unload before any owner's authority is revoked.
            self.manager.preflight_stop()
            self._unloaded = True
            try:
                # An installer may not have attached a desktop yet. Revoke those
                # pending owners too; aliases intentionally outlive unloading.
                for owner in self._setup_owners | set(self._attachments):
                    self.stop(owner)
            finally:
                for dispose in self._target_disposers:
                    dispose()
                self._target_disposers.clear()
                if _services.get(self.home) is self:
                    del _services[self.home]
                close_profile_viewer(self.home)

    def pre_tool(self, *, tool_name, args, **identity):
        # Registration/discovery must not allocate a target or retarget normal
        # terminal/file work. Slow target startup runs at the explicit tool body.
        if tool_name in ("computer_use", "realm"):
            self.bind(**identity)
        return None
