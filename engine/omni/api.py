"""HTTP and WebSocket interface, plus the built dashboard, from one origin."""

from __future__ import annotations

import asyncio
import json
import os
import platform
import shutil
import sys
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, ValidationError

from . import __version__, discover, launch, needs, net, paths
from .auth import Sessions
from .coordinator import Coordinator
from .db import Database
from .events import Hub
from .logs import MAX_LINES, read_run, service_folder
from .models import ScheduleIn, SettingsIn, WorkspaceIn
from .registry import ApiError, friendly_errors

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self' data:; connect-src 'self' ws://127.0.0.1:{port} ws://localhost:{port}; object-src 'none'; "
       "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")


class TokenIn(BaseModel):
    token: str


class PathIn(BaseModel):
    path: str


class ProjectIn(BaseModel):
    path: str
    definition: dict
    mode: str = "local"


class SaveIn(BaseModel):
    definition: dict
    mode: str = "local"
    file_token: str | None = None


class NeedIn(BaseModel):
    need: str


class ApproveIn(BaseModel):
    token: str


class QuitIn(BaseModel):
    confirm: bool = False


class SetupIn(BaseModel):
    then_start: bool = False


class ImportIn(BaseModel):
    paths: list[str]
    setup: bool = True


def _mode(value: str) -> str:
    if value not in ("local", "portable"):
        raise ApiError(422, "bad_mode", "Choose where to keep the project's settings.")
    return value


def _error(status: int, code: str, message: str, **extra) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, **extra}}, status_code=status)


def create_app(db: Database, hub: Hub, coordinator: Coordinator, sessions: Sessions, port: int,
               quit_engine, notice: str | None = None) -> FastAPI:
    started = time.time()
    needs.SHARED = bool(db.setting("share_packages", True))
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {f"http://{h}" for h in hosts}

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        hub.loop = asyncio.get_running_loop()
        yield
        await asyncio.to_thread(coordinator.close)

    app = FastAPI(title="Omni", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host") not in hosts:
            return _error(421, "bad_host", "Open Omni from its own address.")
        origin = request.headers.get("origin")
        site = request.headers.get("sec-fetch-site")
        if origin is not None and origin not in origins:
            return _error(403, "bad_origin", "Requests from other sites aren't allowed.")
        if request.method not in ("GET", "HEAD") and origin is None:
            return _error(403, "bad_origin", "This request didn't come from the dashboard.")
        if site in ("cross-site", "same-site") and request.url.path.startswith("/api/"):
            return _error(403, "bad_origin", "Requests from other sites aren't allowed.")
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP.format(port=port)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ApiError)
    async def api_error(_request, error: ApiError):
        return _error(error.status, error.code, error.message, **error.extra)

    @app.exception_handler(RequestValidationError)
    async def request_error(_request, error: RequestValidationError):
        fields = [{"path": ".".join(map(str, e["loc"][1:])), "message": e["msg"].removeprefix("Value error, ")}
                  for e in error.errors()]
        return _error(422, "invalid_request", fields[0]["message"] if fields else "That request isn't valid.", fields=fields)

    @app.exception_handler(ValidationError)
    async def model_error(_request, error: ValidationError):
        fields = friendly_errors(error)
        return _error(422, "invalid_request", fields[0]["message"], fields=fields)

    def signed_in(request: Request) -> None:
        scheme, _, value = (request.headers.get("authorization") or "").partition(" ")
        if scheme.lower() != "bearer" or not sessions.check(value):
            raise ApiError(401, "signed_out", "Open Omni from its shortcut to sign in.")

    # -- session -------------------------------------------------------------

    @app.post("/api/v1/session")
    def open_session(body: TokenIn):
        session = sessions.exchange(body.token)
        if not session:
            raise ApiError(401, "bad_token", "This sign-in link was already used or has expired. Open Omni from its shortcut.")
        return {"session": session}

    api = APIRouter(prefix="/api/v1", dependencies=[Depends(signed_in)])

    # -- projects ------------------------------------------------------------

    @api.get("/snapshot")
    def snapshot():
        seq = hub.seq  # taken first: anything newer arrives as an event
        return {
            "epoch": hub.epoch, "seq": seq, "version": __version__, "notice": notice, "home": str(paths.HOME),
            "projects": [coordinator.view(p["id"]) for p in db.projects()],
            "workspaces": db.workspaces(), "schedules": db.schedules(),
        }

    @api.get("/projects")
    def projects():
        return [coordinator.view(p["id"]) for p in db.projects()]

    @api.get("/activity")
    def activity(days: int = 7):
        since = time.time() - min(max(days, 1), 60) * 86400
        return {"since": since, "now": time.time(), "runs": db.activity(since)}

    @api.get("/load")
    def load():
        """Recent processor and memory use of what's running, so a chart opens with something in it."""
        return {p["id"]: list(st.history) for p in db.projects() if (st := coordinator.state(p["id"])).run and st.history}

    @api.get("/projects/{project_id}/picture")
    def picture(project_id: str):
        path = coordinator.pictures.file(project_id)
        if not path:
            raise ApiError(404, "no_picture", "There's no picture of this project yet.")
        return FileResponse(path, media_type="image/png")

    @api.post("/projects/{project_id}/picture", status_code=202)
    def take_picture(project_id: str):
        view = coordinator.view(project_id)
        if not db.setting("pictures", True):
            raise ApiError(409, "pictures_off", "Website pictures are turned off in Settings.")
        if view["state"] not in ("running", "degraded"):
            raise ApiError(409, "not_running", "Start the project first.")
        if not coordinator.pictures.ask(project_id, view["definition"]["url"]):
            raise ApiError(409, "no_website", "This project has no website address.")
        return {"ok": True}

    @api.post("/projects", status_code=201)
    def add_project(body: ProjectIn):
        project_id = coordinator.registry.add(body.path, body.definition, _mode(body.mode))
        coordinator.refresh(project_id)
        return coordinator.view(project_id)

    @api.get("/projects/{project_id}")
    def project(project_id: str):
        return coordinator.view(project_id)

    @api.put("/projects/{project_id}")
    def save_project(project_id: str, body: SaveIn):
        current = coordinator.registry.get(project_id)
        coordinator.require_settled(project_id)
        if coordinator.registry.review(current)["needed"] and body.file_token is None:
            raise ApiError(409, "review_first", "The project changed outside Omni. Review that before editing.")
        coordinator.registry.save(current, body.definition, _mode(body.mode), "Edited", body.file_token)
        coordinator.refresh(project_id)
        return coordinator.view(project_id)

    @api.delete("/projects/{project_id}")
    def remove_project(project_id: str):
        coordinator.registry.get(project_id)
        coordinator.require_idle(project_id, "remove it")
        db.run("DELETE FROM projects WHERE id=?", project_id)
        db.run("DELETE FROM schedules WHERE target_type='project' AND target_id=?", project_id)
        for w in db.workspaces():
            if project_id in w["project_ids"]:
                ids = [p for p in w["project_ids"] if p != project_id]
                db.run("UPDATE workspaces SET project_ids=? WHERE id=?", json.dumps(ids), w["id"])
        coordinator.writer.clear(coordinator.logs_root / project_id)
        coordinator.forget(project_id)
        hub.publish("project_removed", {"id": project_id})
        return {"ok": True}

    @api.post("/projects/{project_id}/preview")
    def preview(project_id: str, body: SaveIn):
        return coordinator.registry.preview(coordinator.registry.get(project_id), body.definition, _mode(body.mode))

    @api.get("/projects/{project_id}/review")
    def review(project_id: str):
        return coordinator.registry.review(coordinator.registry.get(project_id))

    @api.post("/projects/{project_id}/approve")
    def approve(project_id: str, body: ApproveIn):
        current = coordinator.registry.get(project_id)
        coordinator.require_settled(project_id)
        coordinator.registry.approve(current, body.token)
        coordinator.refresh(project_id)
        return coordinator.view(project_id)

    @api.post("/projects/{project_id}/services/{name}/move-port")
    def move_service_port(project_id: str, name: str):
        """Give one service a port nothing else uses, the way its framework expects. Saved as a new version."""
        current = coordinator.registry.get(project_id)
        coordinator.require_settled(project_id)
        definition, _, _ = coordinator.registry.approved(current)
        service = next((s for s in definition.services if s.name == name), None)
        if not service or not service.port:
            raise ApiError(404, "no_service", f"There's no service called {name} with a port.")
        avoid = {*ports_in_use(project_id), *(s.port for s in definition.services if s.port)}
        new = launch.free_port(service.port, avoid)
        moved = launch.move_port(definition, current["root"], name, new)
        if moved is None:
            raise ApiError(409, "not_movable", f"Omni can't tell how {name} is given its port. Change it in Edit.")
        coordinator.registry.save(current, moved, current["mode"], f"Moved {name} to port {new}", None)
        coordinator.refresh(project_id)
        return {"port": new, "project": coordinator.view(project_id)}

    @api.get("/projects/{project_id}/check")
    def check(project_id: str):
        current = coordinator.registry.get(project_id)
        definition, _, _ = coordinator.registry.approved(current)
        return {"issues": launch.preflight(definition, current["root"], current["overrides"], port,
                                           dict(coordinator._reserved))}

    @api.get("/projects/{project_id}/revisions")
    def revisions(project_id: str):
        coordinator.registry.get(project_id)
        return db.revisions(project_id)

    @api.get("/projects/{project_id}/revisions/{revision_id}")
    def revision(project_id: str, revision_id: int):
        row = db.revision(revision_id)
        if not row or row["project_id"] != project_id:
            raise ApiError(404, "not_found", "That version no longer exists.")
        # The stored definition only; restoring goes through the normal save.
        return {"id": row["id"], "definition": row["definition"], "note": row["note"], "created_at": row["created_at"]}

    # -- actions -------------------------------------------------------------

    @api.post("/projects/{project_id}/start", status_code=202)
    def start(project_id: str):
        return coordinator.start(project_id).view()

    @api.post("/projects/{project_id}/stop", status_code=202)
    def stop(project_id: str):
        return coordinator.stop(project_id).view()

    @api.post("/projects/{project_id}/restart", status_code=202)
    def restart(project_id: str):
        return coordinator.restart(project_id).view()

    @api.post("/projects/{project_id}/services/{name}/restart", status_code=202)
    def restart_service(project_id: str, name: str):
        return coordinator.restart_service(project_id, name).view()

    @api.post("/projects/{project_id}/setup", status_code=202)
    def setup(project_id: str, body: SetupIn | None = None):
        return coordinator.setup(project_id, bool(body and body.then_start)).view()

    @api.get("/projects/{project_id}/needs")
    def project_needs(project_id: str):
        return coordinator.needs(project_id)

    @api.post("/projects/{project_id}/open-env")
    def open_env(project_id: str, body: NeedIn):
        item = next((i for i in coordinator.needs(project_id) if i["id"] == body.need and i["kind"] == "env"), None)
        if not item:
            raise ApiError(404, "not_found", "That settings file isn't needed any more.")
        root = coordinator.registry.get(project_id)["root"]
        try:
            if not launch.find_editor(db.setting("editor_path")):
                raise launch.LaunchError("VS Code wasn't found.", "Install it, or set its path in Settings.")
            file = needs.prepare_env_file(root, item)
            launch.open_editor(db.setting("editor_path"), root, str(file))
        except launch.LaunchError as error:
            raise ApiError(409, "no_editor", f"{error} {error.fix}") from None
        except OSError as error:
            raise ApiError(409, "write_failed", f"{item['file']} couldn't be written: {error.strerror}.") from None
        return {"ok": True}

    @api.get("/operations/{operation_id}")
    def operation(operation_id: str):
        return coordinator.operation(operation_id)

    @api.post("/projects/{project_id}/open-editor")
    def open_editor(project_id: str):
        try:
            launch.open_editor(db.setting("editor_path"), coordinator.registry.get(project_id)["root"])
        except launch.LaunchError as error:
            raise ApiError(409, "no_editor", f"{error} {error.fix}") from None
        return {"ok": True}

    @api.post("/projects/{project_id}/open-folder")
    def open_folder(project_id: str):
        root = coordinator.registry.get(project_id)["root"]
        if not os.path.isdir(root):
            raise ApiError(409, "bad_folder", "The project folder doesn't exist.")
        os.startfile(root)
        return {"ok": True}

    # -- runs and logs -------------------------------------------------------

    @api.get("/projects/{project_id}/runs")
    def runs(project_id: str):
        coordinator.registry.get(project_id)
        return db.runs(project_id)

    @api.get("/runs/{run_id}")
    def one_run(run_id: int):
        row = db.one("SELECT * FROM runs WHERE id=?", run_id)
        if not row:
            raise ApiError(404, "not_found", "That run is no longer in the history.")
        row["services"] = db.all("SELECT * FROM run_services WHERE run_id=? ORDER BY started_at", run_id)
        return row

    @api.get("/projects/{project_id}/logs/{name}")
    def logs(project_id: str, name: str, run: int | None = None):
        coordinator.registry.get(project_id)
        live = coordinator.service_tail(project_id, name)
        if run is None or run == live["run_id"]:
            return {**live, "live": True}
        coordinator.writer.flush()
        folder = service_folder(coordinator.logs_root, project_id, name)
        return {"run_id": run, "live": False, "lines": read_run(folder, run, MAX_LINES)}

    @api.get("/projects/{project_id}/logs/{name}/download")
    def download(project_id: str, name: str):
        coordinator.registry.get(project_id)
        coordinator.writer.flush()
        folder = service_folder(coordinator.logs_root, project_id, name)
        parts = [folder / f for f in ("3.log", "2.log", "1.log", "current.log")]
        text = "".join(p.read_text("utf-8", errors="replace") for p in parts if p.is_file())
        return PlainTextResponse(text)

    @api.delete("/projects/{project_id}/logs")
    def clear_logs(project_id: str):
        coordinator.clear_logs(project_id)
        return {"ok": True}

    # -- discovery -----------------------------------------------------------

    def ports_in_use(skip: str | None = None) -> dict[int, str]:
        """Ports other projects in Omni use, so a new project gets ports of its own."""
        out: dict[int, str] = {}
        for p in db.projects():
            if p["id"] == skip:
                continue
            try:
                definition, _, _ = coordinator.registry.approved(p)
            except (ApiError, ValueError):
                continue
            for service in definition.services:
                if service.port:
                    out.setdefault(service.port, f"{p['name']} ({service.name})")
        out.setdefault(port, "Omni itself")
        return out

    @api.get("/folders")
    def folders(path: str | None = None):
        return discover.browse(path)

    @api.post("/inspect")
    def inspect(body: PathIn):
        root = coordinator.registry.normalize_root(body.path)
        taken = db.one("SELECT id, name FROM projects WHERE root_key=?", root.lower())
        return {**discover.inspect(root, ports_in_use(), live=True), "registered": taken}

    @api.get("/projects/{project_id}/inspect")
    def inspect_project(project_id: str):
        root = coordinator.registry.get(project_id)["root"]
        if not os.path.isdir(root):
            raise ApiError(409, "bad_folder", "The project folder doesn't exist.")
        return discover.inspect(root, ports_in_use(project_id))

    @api.post("/import")
    def import_projects(body: ImportIn):
        """Add several folders as Omni works them out, and set each one up. One failure doesn't stop the rest."""
        results = []
        for path in body.paths[:50]:
            entry = {"path": path, "id": None, "name": os.path.basename(path.rstrip("\\/")), "error": None,
                     "services": 0, "installing": False}
            try:
                root = coordinator.registry.normalize_root(path)
                found = discover.inspect(root, ports_in_use(), live=True)
                definition = found["existing"] or found["suggestion"]
                if not definition["services"]:
                    raise ApiError(422, "nothing_found", "Omni didn't recognise anything to run. Add it on its own and fill in what to run.")
                mode = "portable" if found["existing"] else "local"
                project_id = coordinator.registry.add(root, definition, mode)
                coordinator.refresh(project_id)
                entry.update(id=project_id, name=definition["name"], services=len(definition["services"]))
                if body.setup and any(n["status"] == "install" for n in coordinator.needs(project_id)):
                    coordinator.setup(project_id)
                    entry["installing"] = True
            except ApiError as error:
                entry["error"] = error.message
            except ValueError as error:
                entry["error"] = str(error)
            results.append(entry)
        return {"results": results}

    @api.get("/ports")
    def ports():
        """Every port Omni's projects use, who is on it now, and the clashes between them."""
        rows: dict[int, dict] = {}
        for p in db.projects():
            try:
                definition, _, _ = coordinator.registry.approved(p)
            except (ApiError, ValueError):
                continue
            live = coordinator.view(p["id"])["services"]
            for service in definition.services:
                if service.port:
                    row = rows.setdefault(service.port, {"port": service.port, "users": [], "owner": None})
                    row["users"].append({"project_id": p["id"], "project": p["name"], "service": service.name,
                                         "state": (live.get(service.name) or {}).get("state", "stopped")})
        for row in rows.values():
            owner = net.describe_owner(row["port"])
            if owner:
                row["owner"] = owner
        others = []
        seen = set(rows) | {port}
        for listener in net.listeners():
            if listener.port in seen or not 1024 <= listener.port < 49152:
                continue
            seen.add(listener.port)
            if owner := net.describe_owner(listener.port):
                others.append(owner)
        return {"omni": port, "projects": sorted(rows.values(), key=lambda r: r["port"]),
                "others": sorted(others, key=lambda o: o["port"])}

    @api.post("/scan")
    def scan(body: PathIn):
        path = body.path.strip().strip('"')
        if not os.path.isabs(path) or not os.path.isdir(path):
            raise ApiError(422, "bad_folder", f"There's no folder at {path or 'that path'}.")
        root = Path(path).resolve()
        if root.parent == root:
            raise ApiError(422, "bad_folder", "Choose a folder, not a whole drive.")
        return discover.scan(str(root), {p["root"].lower() for p in db.projects()})

    # -- workspaces ----------------------------------------------------------

    def check_members(ids: list[str]) -> None:
        known = {p["id"] for p in db.projects()}
        if not set(ids) <= known:
            raise ApiError(422, "unknown_project", "One of those projects isn't registered any more.")

    @api.post("/workspaces", status_code=201)
    def add_workspace(body: WorkspaceIn):
        check_members(body.project_ids)
        workspace_id = uuid.uuid4().hex[:12]
        db.run("INSERT INTO workspaces VALUES (?,?,?,?)", workspace_id, body.name, json.dumps(body.project_ids), time.time())
        hub.publish("workspaces", {})
        return {"id": workspace_id}

    @api.put("/workspaces/{workspace_id}")
    def save_workspace(workspace_id: str, body: WorkspaceIn):
        check_members(body.project_ids)
        db.run("UPDATE workspaces SET name=?, project_ids=? WHERE id=?", body.name, json.dumps(body.project_ids), workspace_id)
        hub.publish("workspaces", {})
        return {"ok": True}

    @api.delete("/workspaces/{workspace_id}")
    def remove_workspace(workspace_id: str):
        db.run("DELETE FROM workspaces WHERE id=?", workspace_id)
        db.run("DELETE FROM schedules WHERE target_type='workspace' AND target_id=?", workspace_id)
        hub.publish("workspaces", {})
        return {"ok": True}

    @api.post("/workspaces/{workspace_id}/{action}", status_code=202)
    def act_on_workspace(workspace_id: str, action: str):
        if action not in ("start", "stop"):
            raise ApiError(404, "not_found", "Omni can start or stop a workspace.")
        return {"results": coordinator.run_target("workspace", workspace_id, action, "workspace")}

    # -- schedules -----------------------------------------------------------

    def check_target(body: ScheduleIn) -> None:
        table = "projects" if body.target_type == "project" else "workspaces"
        if not db.one(f"SELECT id FROM {table} WHERE id=?", body.target_id):
            raise ApiError(422, "unknown_target", "Choose a project or workspace to schedule.")

    @api.post("/schedules", status_code=201)
    def add_schedule(body: ScheduleIn):
        check_target(body)
        schedule_id = uuid.uuid4().hex[:12]
        db.run("INSERT INTO schedules VALUES (?,?,?,?,?,?,?,NULL,NULL)", schedule_id, body.target_type, body.target_id,
               body.action, body.time, json.dumps(body.days), int(body.enabled))
        hub.publish("schedules", {})
        return {"id": schedule_id}

    @api.put("/schedules/{schedule_id}")
    def save_schedule(schedule_id: str, body: ScheduleIn):
        check_target(body)
        db.run("UPDATE schedules SET target_type=?, target_id=?, action=?, time=?, days=?, enabled=?, last_fired=NULL "
               "WHERE id=?", body.target_type, body.target_id, body.action, body.time, json.dumps(body.days),
               int(body.enabled), schedule_id)
        hub.publish("schedules", {})
        return {"ok": True}

    @api.delete("/schedules/{schedule_id}")
    def remove_schedule(schedule_id: str):
        db.run("DELETE FROM schedules WHERE id=?", schedule_id)
        hub.publish("schedules", {})
        return {"ok": True}

    # -- settings and engine -------------------------------------------------

    def current_settings() -> dict:
        return {"port": db.setting("port", paths.DEFAULT_PORT), "editor_path": db.setting("editor_path"),
                "disk_logs": db.setting("disk_logs", True), "active_port": port,
                "share_packages": db.setting("share_packages", True), "packages_dir": str(paths.PACKAGES),
                "pictures": db.setting("pictures", True),
                "uv": bool(needs._uv())}

    @api.get("/settings")
    def settings():
        return current_settings()

    @api.put("/settings")
    def save_settings(body: SettingsIn):
        for key in body.model_fields_set:
            value = getattr(body, key)
            if key == "editor_path":
                value = (value or "").strip().strip('"') or None
                if value and not os.path.isfile(value):
                    raise ApiError(422, "bad_editor", f"There's no file at {value}.",
                                   fields=[{"path": "editor_path", "message": f"There's no file at {value}."}])
            elif value is None:
                continue
            db.set_setting(key, value)
            if key == "share_packages":
                needs.SHARED = bool(value)
            if key == "pictures" and not value:
                coordinator.pictures.clear()
                for p in db.projects():
                    coordinator.publish(p["id"])
        return current_settings()

    @api.get("/diagnostics")
    def diagnostics():
        log_bytes = sum(p.stat().st_size for p in coordinator.logs_root.rglob("*.log"))
        node = shutil.which("node.exe", path=launch.get_var(launch.system_environment(), "PATH"))
        return {"rows": [
            ["Omni", __version__],
            ["Address", f"http://127.0.0.1:{port}"],
            ["Running since", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started))],
            ["Windows", platform.version()],
            ["Engine Python", f"{platform.python_version()} at {sys.executable}"],
            ["Event loop", type(hub.loop).__name__],
            ["Node.js", node or "Not found"],
            ["VS Code", launch.find_editor(db.setting("editor_path")) or "Not found"],
            ["Database", f"{db.path} (schema {db.version}, {db.path.stat().st_size // 1024} KB)"],
            ["Saved logs", f"{coordinator.logs_root} ({log_bytes / 1048576:.1f} MB)"],
            ["Engine log", str(paths.ENGINE_LOG)],
            ["Open dashboards", str(hub.count)],
        ]}

    @api.post("/backup")
    def backup():
        return {"path": str(db.backup("manual"))}

    @api.get("/engine/active")
    def active():
        return {"projects": coordinator.active_projects()}

    @api.post("/engine/quit", status_code=202)
    def quit_omni(body: QuitIn):
        running = coordinator.active_projects()
        if running and not body.confirm:
            raise ApiError(409, "confirm", "Some projects are still running.", projects=running)
        hub.publish("closing", {})
        quit_engine()
        return {"ok": True}

    @api.api_route("/{rest:path}", methods=["GET", "POST", "PUT", "DELETE"])
    def unknown(rest: str):
        raise ApiError(404, "not_found", "Omni doesn't have that address.")

    app.include_router(api)

    # -- events --------------------------------------------------------------

    @app.websocket("/api/v1/events")
    async def events(socket: WebSocket):
        if socket.headers.get("host") not in hosts or socket.headers.get("origin") not in origins:
            await socket.close(4403)
            return
        await socket.accept()
        try:
            first = json.loads(await asyncio.wait_for(socket.receive_text(), 5))
            session = first.get("session") if isinstance(first, dict) else None
            if not isinstance(session, str) or not sessions.check(session):
                await socket.close(4401)
                return
        except (asyncio.TimeoutError, ValueError, WebSocketDisconnect, RuntimeError, KeyError):
            try:
                await socket.close(4401)
            except RuntimeError:
                pass
            return

        client = hub.join()
        await socket.send_json({"seq": hub.seq, "epoch": hub.epoch, "type": "hello", "data": {}})

        async def send():
            while True:
                try:
                    event = await asyncio.wait_for(client.queue.get(), 20)
                except asyncio.TimeoutError:
                    if not sessions.check(session):
                        await socket.close(4401)
                        return
                    event = {"seq": hub.seq, "epoch": hub.epoch, "type": "ping", "data": {}}
                await socket.send_json(event)

        async def receive():
            # The only thing a dashboard may say is which project's logs it shows.
            while True:
                message = json.loads(await socket.receive_text())
                if isinstance(message, dict) and "watch" in message:
                    watch = message["watch"]
                    client.watching = watch if isinstance(watch, str) else None

        tasks = [asyncio.create_task(send()), asyncio.create_task(receive())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            hub.leave(client)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    # -- dashboard files -----------------------------------------------------

    @app.get("/{path:path}")
    def dashboard(path: str) -> Response:
        base = paths.UI_DIST.resolve()
        index = base / "index.html"
        if not index.is_file():
            return PlainTextResponse("The dashboard hasn't been built yet. Run setup.cmd in the Omni folder.", 503)
        wanted = (base / path).resolve()
        if path and base in wanted.parents and wanted.is_file():
            cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
            return FileResponse(wanted, headers={"Cache-Control": cache})
        if path.startswith("assets/"):
            return PlainTextResponse("Not found", 404)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app
