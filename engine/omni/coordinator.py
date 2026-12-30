"""The single owner of everything Omni runs.

Each project has one lock, one state and at most one operation in flight.
Operations run on their own threads; the dashboard only ever asks for one and
then watches. Nothing here trusts a PID, port or name as proof of ownership:
Omni only stops processes inside job objects it created itself.
"""

from __future__ import annotations

import http.client
import logging
import os
import re
import threading
import time
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import psutil

from . import launch, needs, net, paths, stack
from .db import Database
from .events import Hub
from .launch import LaunchError
from .logs import DiskWriter, ServiceLog, pump, service_folder
from .models import Definition, Service
from .pictures import Pictures
from .redact import Redactor
from .registry import ApiError, Registry
from .winproc import ManagedProcess

log = logging.getLogger("omni")

SETTLE_SECONDS = 2.0      # how long a service without a check must survive
HISTORY_SAMPLES = 90      # three minutes of load, one sample every two seconds
ALIVE = ("starting", "running", "restarting", "stopping")
ACTIVE = ("starting", "running", "degraded", "stopping", "installing")
SETUP_LOG = "~setup"       # can't clash: service names start with a letter or digit


class Cancelled(Exception):
    pass


class ServiceFailed(Exception):
    pass


def explain_exit(code: int | None) -> str:
    known = {
        0: "finished by itself",
        0xC000013A: "was interrupted",
        0x40010004: "was closed by Windows, as happens when its window closes or you sign out or shut down",
        0xC0000142: "couldn't start because Windows was shutting down or out of resources",
        0xC00000FD: "crashed (stack overflow)",
        0xC0000005: "crashed (access violation)",
        0xC0000135: "couldn't start because a DLL is missing",
        0xC0000409: "crashed (stack corruption)",
    }
    if code is None:
        return "stopped"
    return known.get(code) or f"exited with code {code if code < 0x80000000 else hex(code)}"


class Operation:
    def __init__(self, project_id: str, kind: str):
        self.id = uuid.uuid4().hex[:12]
        self.project_id, self.kind = project_id, kind
        self.status = "running"
        self.steps: list[dict] = []
        self.error: str | None = None
        self.issues: list[dict] = []
        self.run_id: int | None = None
        self.created_at = time.time()
        self.cancel = threading.Event()
        self.done = threading.Event()

    def step(self, key: str, label: str, status: str, detail: str = "") -> None:
        entry = {"key": key, "label": label, "status": status, "detail": detail}
        for index, existing in enumerate(self.steps):
            if existing["key"] == key:
                self.steps[index] = entry
                return
        self.steps.append(entry)

    def view(self) -> dict:
        return {k: getattr(self, k) for k in
                ("id", "project_id", "kind", "status", "steps", "error", "issues", "run_id", "created_at")}


class ServiceRun:
    """One service within one run."""

    def __init__(self, spec: Service, output: ServiceLog):
        self.spec, self.log = spec, output
        self.state = "waiting"
        self.process: ManagedProcess | None = None
        self.exit_code: int | None = None
        self.failure: str | None = None
        self.verified = False
        self.started_at = self.ready_at = self.ended_at = None
        self.restarts = 0
        self.restart_times: list[float] = []
        self.listening: list[str] = []
        self.ports: list[int] = []
        self.metrics: dict | None = None
        self.cpu_mark: tuple[float, float] | None = None

    @property
    def alive(self) -> bool:
        return self.process is not None and self.state in ALIVE

    def view(self) -> dict:
        return {
            "name": self.spec.name, "state": self.state, "pid": self.process.pid if self.alive else None,
            "exit_code": self.exit_code, "failure": self.failure, "verified": self.verified,
            "started_at": self.started_at, "ready_at": self.ready_at, "ended_at": self.ended_at,
            "restarts": self.restarts, "listening": self.listening, "metrics": self.metrics,
        }


class Run:
    def __init__(self, run_id: int, revision_id: int, definition: Definition, overrides: dict, trigger: str):
        self.id, self.revision_id, self.definition = run_id, revision_id, definition
        self.overrides, self.trigger = overrides, trigger
        self.started_at = time.time()
        self.ready_at: float | None = None
        self.ended_at: float | None = None
        self.failure: str | None = None
        self.services: dict[str, ServiceRun] = {}
        self.stopping = threading.Event()


class ProjectState:
    def __init__(self, project_id: str):
        self.id = project_id
        self.lock = threading.RLock()
        self.state = "stopped"
        self.run: Run | None = None
        self.operation: Operation | None = None
        self.issues: list[dict] = []      # why the last start was blocked
        self.attention: dict | None = None  # port owner noticed while stopped
        self.review_needed = False
        self.stuck = False                # cleanup failed; block new launches
        self.survey: needs.Survey | None = None  # what the project needs, as last looked up
        self.surveyed_at = 0.0
        self.setup_log: ServiceLog | None = None
        self.history: deque[dict] = deque(maxlen=HISTORY_SAMPLES)  # recent load, for the charts


class Coordinator:
    def __init__(self, db: Database, hub: Hub, logs_root: Path, omni_port: int):
        self.db, self.hub, self.logs_root, self.omni_port = db, hub, logs_root, omni_port
        self.registry = Registry(db)
        self.writer = DiskWriter()
        self._projects: dict[str, ProjectState] = {}
        self._operations: dict[str, Operation] = {}
        self._reserved: dict[int, str] = {}
        self._lock = threading.Lock()
        self._closing = threading.Event()
        self._beat = 0.0
        self.pictures = Pictures(logs_root.parent / "pictures", lambda: paths.TAKE_PICTURES and bool(db.setting("pictures", True)),
                                 lambda pid: self.state(pid).state in ("running", "degraded"), self.publish)
        self.db.mark_interrupted()
        for target, name in ((self._log_loop, "log-batches"), (self._monitor_loop, "monitor"),
                             (self._schedule_loop, "schedules")):
            threading.Thread(target=self._forever, args=(target,), name=name, daemon=True).start()

    def _forever(self, body) -> None:
        while not self._closing.is_set():
            try:
                body()
            except Exception:
                if self._closing.is_set():
                    return
                log.exception("Background task %s failed", body.__name__)
                self._closing.wait(2)

    # -- lookup and views ----------------------------------------------------

    def state(self, project_id: str) -> ProjectState:
        with self._lock:
            return self._projects.setdefault(project_id, ProjectState(project_id))

    def view(self, project_id: str) -> dict:
        project = self.registry.get(project_id)
        definition, _, revision = self.registry.approved(project)
        st = self.state(project_id)
        with st.lock:
            run = st.run
            shown = st.state
            if shown == "stopped":
                if st.issues or st.review_needed:
                    shown = "blocked"
                elif st.attention:
                    shown = "external" if st.attention["likely"] else "blocked"
            live = {n: s.view() for n, s in run.services.items()} if run else {}
            return {
                "id": project["id"], "name": project["name"], "root": project["root"], "mode": project["mode"],
                "created_at": project["created_at"], "overrides": project["overrides"],
                "definition": definition.model_dump(),
                "revision": {"id": revision["id"], "created_at": revision["created_at"]},
                "state": shown, "stuck": st.stuck, "issues": st.issues, "attention": st.attention,
                "review_needed": st.review_needed,
                "commands": {s.name: launch.describe(s) for s in definition.services},
                "services": live,
                "run": {
                    "id": run.id, "revision_id": run.revision_id, "trigger": run.trigger, "failure": run.failure,
                    "started_at": run.started_at, "ready_at": run.ready_at, "ended_at": run.ended_at,
                } if run else None,
                "last_run": self.db.last_run(project_id),
                "needs": st.survey.items if st.survey else [],
                "operation": st.operation.view() if st.operation else None,
                "picture": self.pictures.stamp(project_id),
                "stack": stack.of(definition, project["root"]),
                "seq": self.hub.seq,
            }

    def publish(self, project_id: str) -> None:
        try:
            # Built and sent under one lock, so an older snapshot can't overtake a newer one.
            with self.state(project_id).lock:
                self.hub.publish("project", self.view(project_id))
        except ApiError:
            self.hub.publish("project_removed", {"id": project_id})

    def operation(self, operation_id: str) -> dict:
        op = self._operations.get(operation_id)
        if not op:
            raise ApiError(404, "not_found", "That operation is no longer tracked.")
        return op.view()

    def active_projects(self) -> list[dict]:
        out = []
        for st in list(self._projects.values()):
            if st.state in ACTIVE or st.stuck or self._survivors(st):
                project = self.db.project(st.id)
                if project:
                    out.append({"id": st.id, "name": project["name"], "state": st.state})
        return out

    @staticmethod
    def _survivors(st: ProjectState) -> list[ServiceRun]:
        return [s for s in st.run.services.values() if s.alive] if st.run else []

    def require_idle(self, project_id: str, action: str) -> None:
        st = self.state(project_id)
        if st.state in ACTIVE or st.stuck:
            raise ApiError(409, "busy", f"Stop the project before you {action}.")

    def require_settled(self, project_id: str) -> None:
        st = self.state(project_id)
        if st.operation and st.operation.status == "running":
            raise ApiError(409, "busy", "Wait for the current start or stop to finish, then save again.")

    def forget(self, project_id: str) -> None:
        with self._lock:
            self._projects.pop(project_id, None)
        self.pictures.forget(project_id)

    def refresh(self, project_id: str) -> None:
        """After an edit or approval: clear old blockers and look again."""
        st = self.state(project_id)
        with st.lock:
            st.issues = []
        self._survey(st)
        self._look(st)
        self.publish(project_id)

    # -- operations ----------------------------------------------------------

    def _begin(self, st: ProjectState, kind: str, body) -> Operation:
        """Register an operation and run it on its own thread. Caller holds the lock."""
        op = Operation(st.id, kind)
        st.operation = op
        with self._lock:
            self._operations[op.id] = op
            for old in list(self._operations)[:-300]:
                if self._operations[old].done.is_set():
                    del self._operations[old]

        def work():
            try:
                body(op)
                if op.status == "running":
                    op.status = "succeeded"
            except Cancelled:
                op.status = "cancelled"
            except (LaunchError, ServiceFailed) as error:
                op.status, op.error = "failed", str(error)
            except Exception as error:
                log.exception("%s failed for %s", kind, st.id)
                op.status, op.error = "failed", f"Omni hit an unexpected problem: {error}"
                with st.lock:
                    if st.state == "installing":
                        st.state = "stopped"
                    elif st.state in ("starting", "stopping"):
                        st.state = "degraded" if self._survivors(st) else "failed"
            finally:
                op.done.set()
                self.publish(st.id)

        threading.Thread(target=work, name=f"{kind}-{st.id}", daemon=True).start()
        self.publish(st.id)
        return op

    def start(self, project_id: str, trigger: str = "dashboard") -> Operation:
        self.registry.get(project_id)
        st = self.state(project_id)
        with st.lock:
            if self._closing.is_set():
                raise ApiError(409, "closing", "Omni is closing.")
            current = st.operation
            if current and current.status == "running":
                if current.kind in ("start", "restart"):
                    return current  # a double click joins the start already underway
                raise ApiError(409, "busy", "Wait for the install to finish." if current.kind == "setup"
                               else "The project is still stopping.")
            if st.state == "running" and current:
                return current
            if st.stuck:
                raise ApiError(409, "stuck", "Some processes from the last run couldn't be closed. Press Stop to try again.")
            if self._survivors(st):
                raise ApiError(409, "busy", "Some services are still running. Stop or restart the project.")
            st.state = "starting"
            return self._begin(st, "start", lambda op: self._start(st, op, trigger))

    def stop(self, project_id: str) -> Operation:
        self.registry.get(project_id)
        st = self.state(project_id)
        with st.lock:
            current = st.operation
            pending = current if current and current.status == "running" else None
            if pending and pending.kind == "stop":
                return pending
            if pending:
                pending.cancel.set()
                if st.run:
                    st.run.stopping.set()
            elif not self._survivors(st) and not st.stuck:
                if st.state in ("failed", "degraded"):
                    st.state = "stopped"
                    self.publish(st.id)
                op = Operation(project_id, "stop")
                op.status = "succeeded"
                op.done.set()
                self._operations[op.id] = op
                return op

            def body(op: Operation):
                if pending:
                    label = "Cancel the install" if pending.kind == "setup" else "Cancel the start"
                    op.step("cancel", label, "active")
                    self.publish(st.id)
                    pending.done.wait()
                    op.step("cancel", label, "done")
                self._stop(st, op)

            st.state = "stopping"
            return self._begin(st, "stop", body)

    def restart(self, project_id: str) -> Operation:
        self.registry.get(project_id)
        st = self.state(project_id)
        with st.lock:
            if st.operation and st.operation.status == "running":
                if st.operation.kind == "restart":
                    return st.operation
                raise ApiError(409, "busy", "Wait for the current start or stop to finish.")

            def body(op: Operation):
                self._stop(st, op)
                if op.cancel.is_set():
                    raise Cancelled
                with st.lock:
                    st.state = "starting"
                self._start(st, op, "restart")

            st.state = "stopping"
            return self._begin(st, "restart", body)

    def restart_service(self, project_id: str, name: str) -> Operation:
        self.registry.get(project_id)
        st = self.state(project_id)
        with st.lock:
            if st.operation and st.operation.status == "running":
                raise ApiError(409, "busy", "Wait for the current start or stop to finish.")
            run = st.run
            if not run or name not in run.services or st.state not in ("running", "degraded"):
                raise ApiError(409, "not_running", "Start the project first.")
            svc = run.services[name]

            def body(op: Operation):
                key, label = f"svc:{name}", f"Restart {name}"
                op.step(key, label, "active", "Stopping")
                self.publish(st.id)
                # Off the books while it's down, so its exit isn't treated as a crash.
                if svc.process and not self._stop_service(st, svc):
                    st.stuck = True
                    raise ServiceFailed(f"{name} couldn't be closed.")
                op.step(key, label, "active", "Starting")
                try:
                    if svc.spec.port and (owner := net.describe_owner(svc.spec.port)):
                        raise ServiceFailed(f"Port {svc.spec.port} is now used by {owner['name'] or 'another program'}.")
                    self._launch(st, run, svc)
                    self._await_ready(st, run, svc, op.cancel)
                    op.step(key, label, "done")
                except Cancelled:
                    self._stop_service(st, svc)
                    op.step(key, label, "cancelled")
                    raise
                except (ServiceFailed, LaunchError) as error:
                    self._stop_service(st, svc)
                    self._mark_failed(run, svc, str(error))
                    op.step(key, label, "failed", str(error))
                    raise
                finally:
                    self._settle(st, run)

            return self._begin(st, "restart_service", body)

    # -- installing ----------------------------------------------------------

    def setup(self, project_id: str, then_start: bool = False) -> Operation:
        """Install what the project is missing. Only ever asked for by the user.

        then_start: start the project once everything installed, as one operation.
        """
        self.registry.get(project_id)
        st = self.state(project_id)
        with st.lock:
            if self._closing.is_set():
                raise ApiError(409, "closing", "Omni is closing.")
            current = st.operation
            if current and current.status == "running" and current.kind == "setup":
                return current
            if st.state in ACTIVE or st.stuck or self._survivors(st):
                raise ApiError(409, "busy", "Stop the project before installing.")
            st.state = "installing"

            def body(op: Operation):
                self._setup(st, op)
                if not then_start:
                    return
                if op.cancel.is_set():
                    raise Cancelled
                with st.lock:
                    st.state = "starting"
                op.kind = "start"
                self._start(st, op, "dashboard")

            return self._begin(st, "setup", body)

    def _setup(self, st: ProjectState, op: Operation) -> None:
        project = self.registry.get(st.id)
        definition, _, _ = self.registry.approved(project)
        output = st.setup_log = ServiceLog(service_folder(self.logs_root, st.id, SETUP_LOG), None, 0)
        self.hub.publish("logs_cleared", {"project_id": st.id}, watch=st.id)
        done: set[str] = set()
        try:
            # Installing one thing can reveal the next, so look again afterwards.
            for _ in range(4):
                found = needs.survey(project["root"], definition, project["overrides"])
                tasks = [t for t in found.tasks if t.key not in done]
                if not tasks:
                    break
                for task in tasks:
                    op.step(task.key, task.label, "waiting")
                for task in tasks:
                    op.step(task.key, task.label, "active")
                    self.publish(st.id)
                    try:
                        self._run_task(op, task, output)
                    except Cancelled:
                        op.step(task.key, task.label, "cancelled")
                        raise
                    except Exception as error:
                        op.step(task.key, task.label, "failed", str(error))
                        raise
                    op.step(task.key, task.label, "done")
                    done.add(task.key)
            if not done:
                op.step("nothing", "Nothing was missing", "done")
            output.note("Finished.")
        finally:
            self._survey(st)
            with st.lock:
                if st.state == "installing":  # a Stop in progress sets its own state
                    st.state = "stopped"
                    st.issues = []

    def _run_task(self, op: Operation, task: needs.Task, output: ServiceLog) -> None:
        output.note(f"Running: {task.display}")
        if task.copy:
            source, target = task.copy
            if not target.exists():
                try:
                    target.write_bytes(source.read_bytes())
                except OSError as error:
                    raise ServiceFailed(f"{target.name} couldn't be created: {error.strerror}.") from None
            return
        try:
            process = ManagedProcess(task.cmdline, task.cwd, needs.task_environment(), task.application)
        except OSError as error:
            raise ServiceFailed(f"Windows couldn't start it: {error.strerror or error}") from None
        mark = len(output.tail())
        readers = [threading.Thread(target=pump, args=(fd, stream, output), daemon=True)
                   for fd, stream in ((process.stdout, "out"), (process.stderr, "err"))]
        for reader in readers:
            reader.start()
        try:
            while not process.wait(0.2):
                if op.cancel.is_set() or self._closing.is_set():
                    output.note("Cancelled.")
                    raise Cancelled
            code = process.exit_code
        finally:
            process.terminate()  # nothing an installer started may outlive it
            process.wait(5)
            for reader in readers:
                reader.join(2)
            process.close()
        if code:
            lines = [line["x"].strip() for line in output.tail()[mark:]]
            said = [s for s in lines if re.match(r"(ERROR|error|npm error)\b", s)]
            reason = next((s for s in said if "npm error code" not in s), output.last_error)
            # uv gives its headline first and the reason on the next line, such as which package wasn't found.
            if reason in lines:
                after = next((s for s in lines[lines.index(reason) + 1:] if s), "")
                if after.startswith(("╰─▶", "cause:", "Because", "Caused by")):
                    reason = f"{reason}. {after.lstrip('╰─▶ ').removeprefix('cause: ')}"
            raise ServiceFailed(f"{task.label} {explain_exit(code)}." + (f" {reason[:300]}" if reason else ""))

    def _survey(self, st: ProjectState) -> bool:
        """Look up again what the project needs. True if that changed."""
        project = self.db.project(st.id)
        if not project:
            return False
        definition, _, _ = self.registry.approved(project)
        try:
            found = needs.survey(project["root"], definition, project["overrides"])
        except Exception:  # odd files in a project must not take the monitor down
            log.exception("Looking up what %s needs failed", st.id)
            found = needs.Survey()
        before, st.survey, st.surveyed_at = st.survey, found, time.monotonic()
        return not before or before.items != found.items

    def needs(self, project_id: str) -> list[dict]:
        self.registry.get(project_id)
        st = self.state(project_id)
        if self._survey(st):
            self.publish(project_id)
        return st.survey.items

    # -- starting ------------------------------------------------------------

    def _start(self, st: ProjectState, op: Operation, trigger: str) -> None:
        project = self.registry.get(st.id)
        op.step("checks", "Check the project", "active")
        self.publish(st.id)
        definition, _, revision = self.registry.approved(project)

        review = self.registry.review(project)
        with st.lock:
            st.issues, st.attention, st.review_needed = [], None, review["needed"]
        if review["needed"]:
            self._blocked(st, op, review["error"] or "The project's launch instructions changed. Review them first.")

        with self._lock:
            # Checked and reserved together so two projects can't claim one port.
            issues = launch.preflight(definition, project["root"], project["overrides"], self.omni_port, self._reserved)
            blocking = [i for i in issues if i["level"] == "block"]
            if not blocking:
                ports = [s.port for s in definition.services if s.port]
                self._reserved.update({port: definition.name for port in ports})
        op.issues = issues
        if blocking:
            with st.lock:
                st.issues = blocking
            first = blocking[0]
            prefix = f"{first['service']}: " if first["service"] else ""
            self._blocked(st, op, prefix + first["message"])
        warnings = [i for i in issues if i["level"] == "warn"]
        op.step("checks", "Check the project", "warning" if warnings else "done",
                " ".join(f"{w['service']}: {w['message']}" if w["service"] else w["message"] for w in warnings))

        run = Run(self.db.add_run(st.id, revision["id"], trigger), revision["id"], definition,
                  project["overrides"], trigger)
        writer = self.writer if self.db.setting("disk_logs", True) else None
        for spec in definition.ordered():
            run.services[spec.name] = ServiceRun(
                spec, ServiceLog(service_folder(self.logs_root, st.id, spec.name), writer, run.id))
        op.run_id = run.id
        with st.lock:
            st.run = run

        if definition.open_editor and trigger in ("dashboard", "workspace"):
            op.step("editor", "Open VS Code", "active")
            self.publish(st.id)
            try:
                launch.open_editor(self.db.setting("editor_path"), project["root"])
                op.step("editor", "Open VS Code", "done")
            except (LaunchError, OSError) as error:
                op.step("editor", "Open VS Code", "warning", str(error))

        for name in run.services:
            op.step(f"svc:{name}", f"Start {name}", "waiting")
        self.publish(st.id)

        problem = self._start_services(st, op, run)
        if problem is not None:
            with st.lock:
                st.state = "stopping"
            self.publish(st.id)
            clean = self._stop_all(st, op, run, rollback=True)
            cancelled = op.cancel.is_set()
            self._finish_run(st, run, "cancelled" if cancelled else "failed", None if cancelled else problem)
            with st.lock:
                st.stuck = not clean
                st.state = "failed" if not cancelled or not clean else "stopped"
            if cancelled:
                raise Cancelled
            raise ServiceFailed(problem)

        with st.lock:
            run.ready_at = time.time()
        self.db.update_run(run.id, result="running", ready_at=run.ready_at)
        url = definition.url
        if url and definition.open_browser and trigger in ("dashboard", "workspace"):
            try:
                launch.open_url(url)
                op.step("website", "Open the website", "done", url)
            except OSError as error:
                op.step("website", "Open the website", "warning", str(error))
        self._settle(st, run)
        self.pictures.ask(st.id, url)

    def _blocked(self, st: ProjectState, op: Operation, message: str) -> None:
        op.step("checks", "Check the project", "failed", message)
        with st.lock:
            st.state = "stopped"
        raise LaunchError(message)

    def _start_services(self, st: ProjectState, op: Operation, run: Run) -> str | None:
        """Start services in dependency order, independent ones in parallel.

        Returns None when everything is ready, otherwise the first problem.
        """
        ready = {name: threading.Event() for name in run.services}
        abort = threading.Event()
        problems: list[str] = []

        def stopped() -> bool:
            return abort.is_set() or op.cancel.is_set()

        def one(svc: ServiceRun):
            name = svc.spec.name
            key, label = f"svc:{name}", f"Start {name}"
            try:
                for dep in svc.spec.depends_on:
                    while not ready[dep].wait(0.05):
                        if stopped():
                            raise Cancelled
                if stopped():
                    raise Cancelled
                op.step(key, label, "active", "Starting")
                self._launch(st, run, svc)
                op.step(key, label, "active", self._waiting_for(svc.spec))
                self.publish(st.id)
                self._await_ready(st, run, svc, op.cancel, abort)
                op.step(key, label, "done", "" if svc.verified else "Running, but there's no health check")
                ready[name].set()
            except Cancelled:
                op.step(key, label, "cancelled")
            except Exception as error:
                if not isinstance(error, (ServiceFailed, LaunchError)):
                    log.exception("Starting %s failed", name)
                message = str(error)
                problems.append(f"{name}: {message}")
                self._mark_failed(run, svc, message)
                op.step(key, label, "failed", message)
                abort.set()
            self.publish(st.id)

        threads = [threading.Thread(target=one, args=(svc,), name=f"start-{svc.spec.name}", daemon=True)
                   for svc in run.services.values()]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if problems:
            return problems[0]
        if op.cancel.is_set():
            return "Cancelled"
        # Something that was ready may have died while its dependents started.
        lost = next((s for s in run.services.values() if s.state not in ("running", "completed")), None)
        return f"{lost.spec.name}: {lost.failure or 'It stopped during startup.'}" if lost else None

    @staticmethod
    def _waiting_for(spec: Service) -> str:
        return {
            "http": f"Waiting for an answer on port {spec.port}",
            "tcp": f"Waiting for port {spec.port}",
            "exit": "Waiting for it to finish",
            "none": "Checking that it keeps running",
        }[spec.probe]

    def _launch(self, st: ProjectState, run: Run, svc: ServiceRun) -> None:
        project = self.registry.get(st.id)
        plan = launch.build_plan(svc.spec, project["root"], run.overrides)
        svc.log.redact = Redactor(plan.given)
        svc.log.note(f"Starting: {plan.display}")
        try:
            process = ManagedProcess(plan.cmdline, plan.cwd, plan.env, plan.application)
        except OSError as error:
            raise ServiceFailed(f"Windows couldn't start it: {error.strerror or error}") from None
        with st.lock:
            svc.process, svc.state = process, "starting"
            svc.exit_code = svc.failure = svc.ended_at = svc.ready_at = None
            svc.verified, svc.listening, svc.ports, svc.cpu_mark = False, [], [], None
            svc.started_at = time.time()
            svc.log.stopping = False
        self.publish(st.id)
        self.db.save_run_service(run.id, svc.view())
        for fd, stream in ((process.stdout, "out"), (process.stderr, "err")):
            threading.Thread(target=pump, args=(fd, stream, svc.log), name=f"read-{process.pid}", daemon=True).start()

    def _await_ready(self, st: ProjectState, run: Run, svc: ServiceRun, cancel: threading.Event,
                     abort: threading.Event | None = None) -> None:
        spec, process, probe = svc.spec, svc.process, svc.spec.probe
        began = time.monotonic()
        seen = "nothing was listening on the port"
        while True:
            if cancel.is_set() or run.stopping.is_set() or (abort and abort.is_set()):
                raise Cancelled
            elapsed = time.monotonic() - began
            if process.exited:
                code = process.exit_code
                if probe == "exit" and code == 0:
                    process.terminate()
                    svc.state, svc.verified, svc.exit_code = "completed", True, 0
                    svc.ready_at = svc.ended_at = time.time()
                    break
                time.sleep(0.15)  # let the last output arrive
                hint = f" Last error: {svc.log.last_error}" if svc.log.last_error else ""
                if code == 0 and not hint:
                    hint = (" It may be a one-off script rather than a server. If that's expected,"
                            " set Ready when to \"It finishes (one-off task)\" in Edit.")
                raise ServiceFailed(f"It {explain_exit(code)} before it was ready.{hint}")
            if probe == "none":
                if elapsed >= SETTLE_SECONDS:
                    svc.state, svc.ready_at = "running", time.time()
                    break
            elif probe in ("http", "tcp"):
                mine = net.listening_in(process.pids())
                on_port = [item for item in mine if item.port == spec.port]
                if on_port:
                    hosts = net.probe_hosts(on_port)
                    if not hosts:
                        seen = f"it listens on {on_port[0].ip}, which isn't a localhost address"
                    for host in hosts:
                        good, seen = net.probe_tcp(host, spec.port) if probe == "tcp" \
                            else net.probe_http(host, spec.port, spec.readiness.path)
                        if good:
                            svc.state, svc.verified, svc.ready_at = "running", True, time.time()
                            svc.listening = self._addresses(mine)
                            svc.ports = sorted({i.port for i in mine})
                            break
                    if svc.verified:
                        break
                elif mine:
                    others = ", ".join(str(p) for p in sorted({i.port for i in mine}))
                    seen = f"it is listening on port {others} instead of {spec.port}"
                else:
                    owner = next((i for i in net.listeners() if i.port == spec.port), None)
                    if owner:
                        raise ServiceFailed(f"Another program took port {spec.port} while this was starting.")
            if elapsed >= spec.readiness.timeout:
                what = "It didn't finish" if probe == "exit" else "It wasn't ready"
                detail = "" if probe == "exit" else f": {seen}"
                raise ServiceFailed(f"{what} within {spec.readiness.timeout} seconds{detail}.")
            time.sleep(0.2)
        svc.log.note("Finished." if svc.state == "completed"
                     else "Ready." if svc.verified else "Running. There's no health check for this service.")
        self.db.save_run_service(run.id, svc.view())
        if svc.state == "running":
            # Until now this loop noticed exits; from here on a watcher does.
            threading.Thread(target=self._watch, args=(st, run, svc, process),
                             name=f"watch-{process.pid}", daemon=True).start()

    @staticmethod
    def _addresses(found: list[net.Listener]) -> list[str]:
        return sorted({f"[{i.ip}]:{i.port}" if ":" in i.ip else f"{i.ip}:{i.port}" for i in found})

    def _mark_failed(self, run: Run, svc: ServiceRun, message: str) -> None:
        if svc.process and svc.process.exited:
            svc.exit_code = svc.process.exit_code
        svc.state, svc.failure = "failed", message
        svc.ended_at = svc.ended_at or time.time()
        svc.log.note(message)
        self.db.save_run_service(run.id, svc.view())

    # -- while running -------------------------------------------------------

    def _watch(self, st: ProjectState, run: Run, svc: ServiceRun, process: ManagedProcess) -> None:
        """Wait for a service to exit and react if nobody asked it to."""
        process.wait()
        with st.lock:
            # During start and stop, those operations handle the exit themselves.
            if svc.process is not process or svc.state != "running" or run.stopping.is_set():
                return
            svc.state = "exiting"
        process.terminate()  # leftovers without their parent
        time.sleep(0.15)
        process.close()
        if run.stopping.is_set():
            svc.state = "stopped"
            return
        code = process.exit_code
        svc.exit_code, svc.ended_at, svc.metrics, svc.listening = code, time.time(), None, []
        if code == 0 and svc.spec.probe == "none":
            svc.state = "completed"
            svc.log.note("Finished.")
            self.db.save_run_service(run.id, svc.view())
            self._settle(st, run)
            return
        self._mark_failed(run, svc, f"It {explain_exit(code)} unexpectedly.")
        if not self._auto_restart(st, run, svc):
            self._settle(st, run)

    def _auto_restart(self, st: ProjectState, run: Run, svc: ServiceRun) -> bool:
        """Bounded recovery, only when the user turned it on. True if recovered."""
        policy = svc.spec.restart
        while policy.enabled and run.ready_at and not run.stopping.is_set() and not self._closing.is_set():
            now = time.time()
            svc.restart_times = [t for t in svc.restart_times if now - t < policy.window_minutes * 60]
            if len(svc.restart_times) >= policy.max_attempts:
                svc.log.note(f"Not restarting again: {policy.max_attempts} restarts in "
                             f"{policy.window_minutes} minutes is the limit.")
                return False
            delay = min(2 ** len(svc.restart_times), 30)
            svc.restart_times.append(now)
            svc.restarts += 1
            svc.state = "restarting"
            svc.log.note(f"Restarting in {delay} seconds (attempt {len(svc.restart_times)} of {policy.max_attempts}).")
            self._settle(st, run)
            if run.stopping.wait(delay):
                svc.state = "stopped"
                return False
            try:
                with st.lock:
                    if run.stopping.is_set():
                        svc.state = "stopped"
                        return False
                    self._launch(st, run, svc)
                self._await_ready(st, run, svc, run.stopping)
                self._settle(st, run)
                return True
            except Cancelled:
                return False  # the stop in progress cleans up
            except (ServiceFailed, LaunchError) as error:
                self._stop_service(st, svc)
                self._mark_failed(run, svc, str(error))
        return False

    def _settle(self, st: ProjectState, run: Run) -> None:
        """Work out the project's state from its services."""
        ended = None
        with st.lock:
            if st.run is not run or run.stopping.is_set() or run.ended_at or not run.ready_at:
                return
            states = [s.state for s in run.services.values()]
            if all(s in ("running", "completed") for s in states):
                st.state = "running" if "running" in states else "stopped"
                if st.state == "stopped":
                    ended = ("completed", None)
            elif any(s in ALIVE for s in states):
                st.state = "degraded"
            else:
                st.state = "failed"
                failed = next((s for s in run.services.values() if s.failure), None)
                ended = ("failed", f"{failed.spec.name}: {failed.failure}" if failed else None)
        if ended:
            self._finish_run(st, run, *ended)
        self.publish(st.id)

    # -- stopping ------------------------------------------------------------

    def _stop(self, st: ProjectState, op: Operation) -> None:
        run = st.run
        if run and (not run.ended_at or self._survivors(st) or st.stuck):
            run.stopping.set()
            clean = self._stop_all(st, op, run)
            self._finish_run(st, run, "stopped" if clean else "failed",
                             None if clean else "Some processes couldn't be closed.")
            with st.lock:
                st.stuck = not clean
                st.state = "stopped" if clean else "failed"
            if not clean:
                raise ServiceFailed("Some processes couldn't be closed. Press Stop to try again.")
        else:
            with st.lock:
                st.state = "stopped"

    def _stop_all(self, st: ProjectState, op: Operation, run: Run, rollback: bool = False) -> bool:
        """Stop in reverse dependency order. True when every job is empty."""
        run.stopping.set()
        clean = True
        for svc in reversed(list(run.services.values())):
            if not svc.process or (svc.state in ("stopped", "completed") and not svc.process.active()):
                if svc.state in ("waiting", "restarting"):
                    svc.state = "stopped"
                continue
            name, quiet = svc.spec.name, svc.state == "failed" and not svc.process.active()
            key = f"stop:{name}"
            if not quiet:
                op.step(key, f"Stop {name}", "active")
                self.publish(st.id)
            ok = self._stop_service(st, svc)
            clean &= ok
            if not ok or not quiet:
                op.step(key, f"Stop {name}", "done" if ok else "failed", "" if ok else "Processes are still running")
            self.db.save_run_service(run.id, svc.view())
            self.publish(st.id)
        return clean

    def _stop_service(self, st: ProjectState, svc: ServiceRun) -> bool:
        """Ask nicely, then end the job. True once nothing is left in it."""
        process, spec, failed = svc.process, svc.spec, svc.state == "failed"
        if not process:
            return True
        if not failed:
            svc.state = "stopping"
            self.publish(st.id)
        began, grace = time.monotonic(), spec.stop.grace

        def emptied(until: float) -> bool:
            while process.active():
                if time.monotonic() >= until:
                    return False
                time.sleep(0.05)
            return True

        forced = False
        if process.active() and spec.stop.method != "kill":
            svc.log.note("Stopping.")
            svc.log.stopping = True
            method = spec.stop.method
            if method == "http":
                self._call_shutdown(svc, spec.stop.url or "", min(grace, 5) or 1)
            else:
                # Ctrl+C lets Python run its cleanup and is what Node servers
                # listen for. Ctrl+Break follows for anything that ignores it.
                process.signal("ctrl_break" if method == "ctrl_break" else "ctrl_c")
            if method in ("auto", "ctrl_c") and not emptied(began + grace * 0.6):
                process.signal("ctrl_break")
            emptied(began + grace)
        if process.active():
            forced = spec.stop.method != "kill"
            process.terminate()
        done = emptied(time.monotonic() + 5)
        if done:
            process.wait(2)
            if forced:
                svc.log.note("It didn't close in time, so Omni ended it.")
            elif not failed:
                svc.log.note("Stopped.")
            if not failed:
                svc.exit_code, svc.state = process.exit_code, "stopped"
            svc.ended_at = svc.ended_at or time.time()
            process.close()
        else:
            svc.state, svc.failure = "failed", "Windows couldn't end its processes."
        svc.metrics, svc.listening = None, []
        return done

    @staticmethod
    def _call_shutdown(svc: ServiceRun, url: str, timeout: float) -> None:
        parts = urlsplit(url)
        kind = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        conn = kind(parts.hostname, parts.port, timeout=timeout)
        try:
            path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
            conn.request("POST", path, body=b"", headers={"Connection": "close"})
            conn.getresponse().read(1024)
        except (OSError, http.client.HTTPException) as error:
            svc.log.note(f"The shutdown address didn't answer ({type(error).__name__}).")
        finally:
            conn.close()

    def _finish_run(self, st: ProjectState, run: Run, result: str, failure: str | None) -> None:
        with st.lock:
            run.ended_at, run.failure = time.time(), failure
            for svc in run.services.values():
                if svc.state == "waiting":
                    svc.state = "stopped"
                svc.ended_at = svc.ended_at or run.ended_at
                self.db.save_run_service(run.id, svc.view())
        self.db.update_run(run.id, result=result, failure=failure, ended_at=run.ended_at)
        with self._lock:
            for svc in run.services.values():
                self._reserved.pop(svc.spec.port, None)

    # -- logs ----------------------------------------------------------------

    def service_tail(self, project_id: str, name: str) -> dict:
        st = self.state(project_id)
        if name == SETUP_LOG:
            return {"run_id": 0 if st.setup_log else None, "lines": st.setup_log.tail() if st.setup_log else []}
        run = st.run
        if not run or name not in run.services:
            return {"run_id": None, "lines": []}
        return {"run_id": run.id, "lines": run.services[name].log.tail()}

    def clear_logs(self, project_id: str) -> None:
        self.registry.get(project_id)
        st = self.state(project_id)
        self.writer.clear(self.logs_root / project_id)
        if st.setup_log:
            st.setup_log.clear()
        if st.run:
            for svc in st.run.services.values():
                svc.log.clear()
                if not st.run.ended_at:
                    svc.log.mark()
        self.hub.publish("logs_cleared", {"project_id": project_id}, watch=project_id)

    def _log_loop(self) -> None:
        for st in list(self._projects.values()):
            run = st.run
            outputs = [(run.id, name, svc.log) for name, svc in list(run.services.items())] if run else []
            if st.setup_log:
                outputs.append((0, SETUP_LOG, st.setup_log))
            for run_id, name, output in outputs:
                output.flush_partial(older_than=1.0)
                lines, dropped = output.take_pending()
                for start in range(0, len(lines), 500):
                    self.hub.publish("logs", {
                        "project_id": st.id, "run_id": run_id, "service": name,
                        "lines": lines[start:start + 500], "dropped": dropped if start == 0 else 0,
                    }, watch=st.id)
        self._closing.wait(0.12)

    # -- monitoring ----------------------------------------------------------

    def _monitor_loop(self) -> None:
        if time.monotonic() - self._beat > 30:
            self._beat = time.monotonic()
            self.db.still_open()
        for project in self.db.projects():
            st = self.state(project["id"])
            if st.state in ("running", "degraded", "starting"):
                self._measure(st)
            elif st.state in ("stopped", "failed") and not st.stuck:
                # Files are compared often and cheaply; ports and programs less so.
                stale = st.survey is None or time.monotonic() - st.surveyed_at > 300 or st.survey.changed()
                changed = self._survey(st) if stale else False
                if self._look(st) or changed:
                    self.publish(st.id)
        self._closing.wait(2)

    def _measure(self, st: ProjectState) -> None:
        run, sample = st.run, {}
        if not run:
            return
        changed = False
        for name, svc in run.services.items():
            process = svc.process
            if not process or not svc.alive:
                continue
            now, used, memory = time.monotonic(), process.cpu_seconds(), 0
            pids = process.pids()
            for pid in pids:
                try:
                    memory += psutil.Process(pid).memory_info().rss
                except psutil.Error:
                    pass
            cpu = 0.0
            if svc.cpu_mark:
                then, before = svc.cpu_mark
                cpu = max(0.0, (used - before) / max(now - then, 0.001) / (os.cpu_count() or 1) * 100)
            svc.cpu_mark = (now, used)
            svc.metrics = sample[name] = {"cpu": round(cpu, 1), "memory": memory, "processes": len(pids)}
            if svc.state == "running":
                mine = net.listening_in(pids)
                # Workers open short-lived ports; only redraw when the list really changes.
                addresses = self._addresses(mine)
                if addresses != svc.listening:
                    svc.listening, svc.ports, changed = addresses, sorted({i.port for i in mine}), True
        if sample:
            now = time.time()
            st.history.append({"t": now, "services": sample})
            self.hub.publish("metrics", {"project_id": st.id, "t": now, "services": sample})
        if changed:
            self.publish(st.id)

    def _look(self, st: ProjectState) -> bool:
        """Re-check a stopped project. True if anything the user sees changed."""
        project = self.db.project(st.id)
        if not project:
            return False
        definition, _, _ = self.registry.approved(project)
        review = self.registry.review(project)["needed"]
        attention = None
        with self._lock:
            mine = dict(self._reserved)
        for service in definition.services:
            if service.port and service.port not in mine and (owner := net.describe_owner(service.port, project["root"])):
                found = {**owner, "service": service.name}
                if attention is None or (found["likely"] and not attention["likely"]):
                    attention = found
        issues = st.issues
        if issues:
            issues = [i for i in launch.preflight(definition, project["root"], project["overrides"], self.omni_port, mine)
                      if i["level"] == "block"]
        with st.lock:
            if st.state in ACTIVE:
                return False
            before = (st.review_needed, st.attention, st.issues)
            st.review_needed, st.attention, st.issues = review, attention, issues
            return before != (review, attention, issues)

    # -- schedules and workspaces --------------------------------------------

    def run_target(self, target_type: str, target_id: str, action: str, trigger: str) -> list[dict]:
        """Start or stop a project or every project in a workspace."""
        if target_type == "project":
            ids = [target_id]
        else:
            workspace = next((w for w in self.db.workspaces() if w["id"] == target_id), None)
            if not workspace:
                raise ApiError(404, "not_found", "That workspace no longer exists.")
            ids = workspace["project_ids"]
        results = []
        for project_id in ids:
            try:
                if action == "start" and self.state(project_id).state in ("starting", "running"):
                    results.append({"project_id": project_id, "operation_id": None, "error": None})
                    continue
                op = self.start(project_id, trigger) if action == "start" else self.stop(project_id)
                results.append({"project_id": project_id, "operation_id": op.id, "error": None})
            except ApiError as error:
                results.append({"project_id": project_id, "operation_id": None, "error": error.message})
        return results

    def _schedule_loop(self) -> None:
        now = datetime.now()
        stamp = now.strftime("%Y-%m-%d %H:%M")
        for item in self.db.schedules():
            if not item["enabled"] or item["last_fired"] == stamp:
                continue
            if item["time"] != now.strftime("%H:%M") or now.weekday() not in item["days"]:
                continue
            self.db.run("UPDATE schedules SET last_fired=? WHERE id=?", stamp, item["id"])
            try:
                results = self.run_target(item["target_type"], item["target_id"], item["action"], "schedule")
                errors = [r["error"] for r in results if r["error"]]
                outcome = errors[0] if errors else ("Started" if item["action"] == "start" else "Stopped")
            except ApiError as error:
                outcome = error.message
            self.db.run("UPDATE schedules SET last_result=? WHERE id=?", outcome, item["id"])
            self.hub.publish("schedules", {})
        self._closing.wait(10)

    # -- closing -------------------------------------------------------------

    def close(self) -> None:
        """Stop every managed service, projects in parallel."""
        self._closing.set()
        self.pictures.close()
        waiting = []
        for item in self.active_projects():
            try:
                waiting.append(self.stop(item["id"]))
            except ApiError:
                pass
        for op in waiting:
            op.done.wait(330)
        self.writer.flush()
