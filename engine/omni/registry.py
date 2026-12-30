"""Registered projects: definitions, omni.yaml, revisions and change review."""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import uuid
from pathlib import Path

import yaml
from pydantic import ValidationError

from .db import Database
from .launch import LaunchError, inside, tracked_scripts
from .models import Definition

YAML_NAME = "omni.yaml"


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra):
        super().__init__(message)
        self.status, self.code, self.message, self.extra = status, code, message, extra


def friendly_errors(error: ValidationError) -> list[dict]:
    """Pydantic errors as {path, message}, readable without knowing pydantic."""
    out = []
    for item in error.errors():
        message = item["msg"]
        for prefix in ("Value error, ", "Assertion failed, "):
            message = message.removeprefix(prefix)
        if item["type"] == "missing":
            message = "This is required."
        elif item["type"] == "extra_forbidden":
            message = "Omni doesn't know this field."
        elif item["type"] in ("too_short", "string_too_short"):
            message = "This can't be empty."
        out.append({"path": ".".join(str(p) for p in item["loc"]), "message": message})
    return out


def parse_definition(data) -> Definition:
    try:
        return Definition.model_validate(data)
    except ValidationError as error:
        fields = friendly_errors(error)
        where = f"{fields[0]['path']}: " if fields[0]["path"] else ""
        raise ApiError(422, "invalid_definition", where + fields[0]["message"], fields=fields) from None


def check_paths(definition: Definition, root: str) -> None:
    """Reject paths that leave the project folder. Runtimes may be elsewhere."""
    for index, service in enumerate(definition.services):
        checks = [("cwd", service.cwd), ("env_file", service.env_file)]
        if service.runner == "node" or (service.runner == "python" and not service.module):
            checks.append(("target", os.path.join(service.cwd, service.target)))
        for name, value in checks:
            if value:
                try:
                    inside(root, value)
                except LaunchError as error:
                    raise ApiError(422, "invalid_definition", f"{service.name}: {error}",
                                   fields=[{"path": f"services.{index}.{name}", "message": str(error)}]) from None


def to_yaml(definition: Definition | dict) -> str:
    if isinstance(definition, dict):
        definition = Definition.model_validate(definition)
    data = definition.model_dump(exclude_defaults=True)
    data = {"schema_version": definition.schema_version, **data}
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)


def read_yaml(root: str) -> Definition:
    path = Path(root) / YAML_NAME
    try:
        if path.stat().st_size > 256 * 1024:
            raise ApiError(422, "bad_yaml", "omni.yaml is too large to be a project definition.")
        data = yaml.safe_load(path.read_text("utf-8-sig"))
    except FileNotFoundError:
        raise ApiError(422, "missing_yaml", "omni.yaml is missing from the project folder.") from None
    except (OSError, UnicodeDecodeError):
        raise ApiError(422, "bad_yaml", "omni.yaml can't be read.") from None
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        where = f" near line {mark.line + 1}" if mark else ""
        raise ApiError(422, "bad_yaml", f"omni.yaml isn't valid YAML{where}.") from None
    if not isinstance(data, dict):
        raise ApiError(422, "bad_yaml", "omni.yaml doesn't contain a project definition.")
    definition = parse_definition(data)
    check_paths(definition, root)
    return definition


def write_yaml(root: str, text: str) -> None:
    path = Path(root) / YAML_NAME
    temp = path.with_name(f".{YAML_NAME}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        temp.write_text(text, "utf-8", newline="\n")
        os.replace(temp, path)
    except OSError as error:
        temp.unlink(missing_ok=True)
        raise ApiError(409, "write_failed", f"omni.yaml couldn't be written: {error.strerror}.") from None


def diff(before: str, after: str) -> list[dict]:
    """Line diff as {op: ' ' | '-' | '+', text}."""
    out = []
    for line in difflib.ndiff(before.splitlines(), after.splitlines()):
        if line[0] in " -+":
            out.append({"op": line[0], "text": line[2:]})
    return out


def digest(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


def split_machine_paths(definition: Definition, root: str, overrides: dict) -> tuple[Definition, dict]:
    """Keep absolute runtime paths out of a shareable omni.yaml.

    They move to a per-machine override; the file gets a portable hint.
    """
    copy, result = definition.model_copy(deep=True), {}
    base = Path(root).resolve()
    for service in copy.services:
        if not service.runtime:
            continue
        path = Path(service.runtime)
        if not path.is_absolute():
            if service.name in overrides and service.runtime == "local":
                result[service.name] = overrides[service.name]
            continue
        if base in path.resolve().parents:
            service.runtime = path.resolve().relative_to(base).as_posix()
        else:
            result[service.name] = {"runtime": service.runtime}
            service.runtime = "local"
    return copy, result


class Registry:
    def __init__(self, db: Database):
        self.db = db

    # -- reading -------------------------------------------------------------

    def get(self, project_id: str) -> dict:
        project = self.db.project(project_id)
        if not project:
            raise ApiError(404, "not_found", "That project isn't registered any more.")
        return project

    def approved(self, project: dict) -> tuple[Definition, dict, dict]:
        """(definition, tracked scripts, revision row) last approved by the user."""
        revision = self.db.revision(project["revision_id"])
        return Definition.model_validate(revision["definition"]), revision["tracked"], revision

    # -- writing -------------------------------------------------------------

    @staticmethod
    def normalize_root(path: str) -> str:
        path = path.strip().strip('"')
        if not path or not os.path.isabs(path):
            raise ApiError(422, "bad_folder", "Enter the full path of a folder, such as E:\\Projects\\shop.")
        if not os.path.isdir(path):
            raise ApiError(422, "bad_folder", f"There's no folder at {path}.")
        root = str(Path(path).resolve())
        if Path(root).parent == Path(root):
            raise ApiError(422, "bad_folder", "Choose a project folder, not a whole drive.")
        return root

    def add(self, path: str, data: dict, mode: str) -> str:
        root = self.normalize_root(path)
        taken = self.db.one("SELECT name FROM projects WHERE root_key=?", root.lower())
        if taken:
            raise ApiError(409, "already_registered", f"This folder is already registered as {taken['name']}.")
        definition, overrides = self._prepare(root, data, mode, {})
        if mode == "portable":
            write_yaml(root, to_yaml(definition))
        project_id = uuid.uuid4().hex[:12]
        self.db.add_project(project_id, root, mode, definition.model_dump(),
                            tracked_scripts(definition, root), overrides, "Registered")
        return project_id

    @staticmethod
    def _prepare(root: str, data: dict, mode: str, overrides: dict) -> tuple[Definition, dict]:
        definition = parse_definition(data)
        check_paths(definition, root)
        if mode == "portable":
            return split_machine_paths(definition, root, overrides)
        for service in definition.services:
            if service.runtime == "local" and service.name in overrides:
                service.runtime = overrides[service.name]["runtime"]
        return definition, {}

    def preview(self, project: dict, data: dict, mode: str) -> dict:
        """What saving would change, including the file in portable mode."""
        root = project["root"]
        definition, _ = self._prepare(root, data, mode, project["overrides"])
        current, _, _ = self.approved(project)
        result = {"changes": diff(to_yaml(current), to_yaml(definition)), "file": None}
        if mode == "portable":
            path = Path(root) / YAML_NAME
            try:
                on_disk = path.read_text("utf-8-sig")
            except (OSError, UnicodeDecodeError):
                on_disk = ""
            result["file"] = {"path": str(path), "exists": path.exists(), "token": digest(on_disk),
                              "diff": diff(on_disk, to_yaml(definition))}
        return result

    def save(self, project: dict, data: dict, mode: str, note: str, file_token: str | None) -> int:
        root = project["root"]
        definition, overrides = self._prepare(root, data, mode, project["overrides"])
        if mode == "portable":
            path = Path(root) / YAML_NAME
            on_disk = path.read_text("utf-8-sig", errors="replace") if path.exists() else ""
            text = to_yaml(definition)
            if on_disk != text:
                if file_token != digest(on_disk):
                    raise ApiError(409, "file_review", "Review the changes to omni.yaml before saving.")
                write_yaml(root, text)
        return self.db.save_revision(project["id"], definition.model_dump(),
                                     tracked_scripts(definition, root), note, mode, overrides)

    # -- change review -------------------------------------------------------

    def review(self, project: dict) -> dict:
        """Compare what was approved with what would run now."""
        root = project["root"]
        approved, tracked, _ = self.approved(project)
        result = {"needed": False, "error": None, "token": None, "changes": []}
        current = approved
        if project["mode"] == "portable":
            try:
                current = read_yaml(root)
            except ApiError as error:
                return {**result, "needed": True, "error": error.message}
            if current != approved:
                result["changes"].append({"title": YAML_NAME, "diff": diff(to_yaml(approved), to_yaml(current))})
        now = tracked_scripts(current, root)
        for name in sorted(set(tracked) | set(now)):
            # Scripts of services that are new or gone are covered by the file diff.
            if tracked.get(name) != now.get(name) and (current == approved or (name in tracked and name in now)):
                result["changes"].append({
                    "title": f"package.json script: {name}",
                    "diff": diff(tracked.get(name, ""), now.get(name, "")),
                })
        result["needed"] = bool(result["changes"])
        result["token"] = digest(current.model_dump(), now)
        return result

    def approve(self, project: dict, token: str) -> int:
        review = self.review(project)
        if review["error"]:
            raise ApiError(409, "bad_yaml", review["error"])
        if review["token"] != token:
            raise ApiError(409, "changed_again", "The project changed again. Review the latest version.")
        approved, _, _ = self.approved(project)
        current = read_yaml(project["root"]) if project["mode"] == "portable" else approved
        return self.db.save_revision(project["id"], current.model_dump(), tracked_scripts(current, project["root"]),
                                     "Approved outside changes", project["mode"], project["overrides"])
