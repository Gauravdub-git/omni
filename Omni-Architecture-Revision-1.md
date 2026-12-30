# Omni | Phase 1 architecture plan

**Status** — Design only. Implementation awaits approval.

**Goal** — Register a trusted local website or agent once. After that, click **Start** to run its services, optionally open its folder in VS Code, and open the site when ready. No terminal is needed for daily use.

**Boundary** — One Windows user, one PC, one local browser dashboard. No desktop shell, mobile access, LAN listener, cloud account, AI assistant, or general file launcher in the first release.

## 1. Daily workflow

1. Double-click **Omni**. A local launcher starts the engine if needed and opens the dashboard in the default browser. A second launch reuses the existing engine.
2. Choose **Add project**. Enter a project folder, review the working directories and launch commands, and set optional editor and browser preferences. Save without executing anything.
3. Click **Start**. The project card shows progress for each service. A failed step links directly to its logs.
4. Close the dashboard or VS Code whenever convenient. Reopen Omni to see the same running projects.
5. **Stop** ends the selected project's managed services. **Quit Omni** lists all affected projects and asks for confirmation before stopping them and exiting the engine.

### Market Labs walkthrough

This example illustrates two services. The real folder, commands, ports, and dependencies still need to be confirmed when Market Labs is registered.

| Component | What Omni starts | When it counts as ready |
| --- | --- | --- |
| API | The project's Python interpreter in its backend folder | Its configured local health check succeeds |
| Website | Its approved frontend development script in the frontend folder | Its local page responds on the expected port |
| VS Code | The project folder, if enabled | Independent of service status |

If the website depends on the API, Omni waits for the API before launching the website. When both are ready, Omni opens the saved local URL once. If VS Code is missing, the card shows a warning and the project continues. An agent without a website skips the browser step entirely.

## 2. Architecture

```text
  Windows shortcut ── starts or reuses ──┐
                                         ▼
  Browser dashboard  ◄── HTTP + WS ──  FastAPI on 127.0.0.1:5050
  React + TypeScript                   │
                                       ├── Project registry ── SQLite
                                       ├── Run coordinator
                                       │   ├── Windows process supervisor
                                       │   ├── Readiness checks
                                       │   └── Live status and log buffers
                                       └── Editor and browser launchers
                                           (outside service process groups)
```

**One local engine.** FastAPI serves the compiled dashboard, REST API and WebSocket stream from the same origin. Vite builds the UI during development. Everyday use requires no separate UI server. A per-user Windows mutex prevents duplicate engines. If another program owns port 5050, the launcher reports the conflict and offers a different port. It never sends session credentials to an unverified listener.

**One process owner.** Run Uvicorn with one worker and reload disabled during normal use. A single coordinator owns live handles, locks and event streams. Multiple workers would have separate memory and could disagree about what is running. [FastAPI deployment concepts](https://fastapi.tiangolo.com/deployment/concepts/)

**Independent editor.** Launch the selected folder using the [VS Code CLI](https://code.visualstudio.com/docs/configure/command-line). Omni runs commands itself and displays their output in the dashboard. Logs do not appear inside VS Code's integrated terminal. Closing or stopping a project leaves the editor and browser open.

### Technology choices

| Area | Choice | Responsibility |
| --- | --- | --- |
| Dashboard | React, TypeScript, Vite, Tailwind CSS, shadcn/ui | Dark, minimal project cards with clear status labels and expandable service details |
| Browser data | TanStack Query and native WebSocket | Fetch authoritative snapshots, apply events, refresh after reconnect |
| Local API | FastAPI, Pydantic, Uvicorn | Validate settings, authorize actions and serve the UI |
| Runtime | Python asyncio and a Windows adapter using pywin32 | Coordinate launches, capture output and manage process trees |
| Persistence | SQLite, SQLAlchemy, Alembic | Store settings, project definitions and run history with versioned migrations |
| Monitoring | psutil, added after dependable launch and stop | Sample system and project CPU and memory without blocking launches |

## 3. Execution rules

**Start**

1. Serialize actions per project. A repeated Start during startup or while running returns the current run. Reject conflicting edits while active. Stop can cancel a pending launch.
2. Validate directories, resolved executables, dependencies, URLs and port availability before launching anything. Reject dependency cycles. Reserve expected ports across concurrent Omni launches.
3. Freeze the approved configuration for this run. Optionally open VS Code once. Launch services in dependency order, starting independent branches concurrently.
4. Create each managed process suspended, assign it to its own Windows Job Object and then resume it. Abort safely if assignment fails. Drain stdout and stderr continuously, even when no browser is connected.
5. For sites and APIs, verify that the listener belongs to the managed process group and the configured HTTP or TCP check succeeds. For a worker without a probe, report **Running · health unverified** after a short survival check. A live process alone does not prove that a website is ready.
6. Open the approved loopback URL from the engine once per successful user-requested launch. Refreshing the dashboard never triggers a launch.

**Stop and restart**

Stop in reverse dependency order. Attempt graceful shutdown where the runner supports it, then terminate only the owned job after a configurable grace period. Restart waits for shutdown and repeats preflight checks. Never kill by executable name, saved PID or port number alone.

**Ownership on Windows.** Use one non-inheritable job handle per service with kill-on-close enabled. If Omni crashes, Windows ends the processes still in those jobs when the last handle closes. This favors predictable cleanup over keeping projects alive after an engine failure. Detached daemons, existing database servers and Docker-managed processes need separate adapters and are outside this guarantee. [Microsoft Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)

| Situation | Dashboard response |
| --- | --- |
| An external app already uses the port | Show **Blocked**, identify the port and leave that app untouched |
| A required service fails during startup | Show **Failed**, retain the error and roll back only services started by this attempt |
| A service exits after successful startup | Show **Degraded** if others remain, otherwise **Failed**. Keep surviving services visible and controllable |
| Browser disconnects | Show **Reconnecting** until a fresh snapshot arrives. Never infer that services stopped |
| Engine starts after an unexpected exit | Mark unfinished runs **Interrupted**, discard stale ownership data and check for conflicts on the next Start |

## 4. Configuration and interfaces

Store app data under the user's `%LOCALAPPDATA%\Omni` directory, outside managed repositories.

| Record | Key information |
| --- | --- |
| Project | ID, display name, canonical root, optional local URL, open-editor and open-browser preferences |
| Service | Project ID, name, working directory, runner, executable, argument list, environment references, readiness check, timeout |
| Dependency | Service and prerequisite service within the same project |
| Run and service run | IDs, configuration revision, timestamps, result, exit code and sanitized failure summary |

SQLite retains definitions and history. Live process handles, port reservations and current status belong to the engine. Keep a bounded in-memory log tail per service, initially 2,000 lines or 1 MiB, whichever comes first. Disk log retention is off by default. Read secrets from the project's existing environment at launch. Never copy secret values into run history.

| Interface | Purpose |
| --- | --- |
| `/api/v1/projects` and `/api/v1/projects/{id}` | List, register, inspect, update or remove a definition. Removal leaves project files intact |
| `POST /api/v1/projects/{id}/start`, `/stop`, `/restart` | Request an action by ID and return the associated operation ID |
| `GET /api/v1/runs/{id}` | Retrieve current service states, recent logs and failure details |
| `/api/v1/events` | Authenticated, read-only WebSocket for sequenced state changes and log lines |

The UI reads a snapshot on load and after any gap in event sequence. Slow clients may lose old log lines but must never block a running service. The engine remains the source of truth across tabs.

## 5. Local access and trust

- Bind only to IPv4 loopback. Use one canonical origin and validate Host and Origin for browser actions and WebSocket connections. No permissive CORS. [OWASP WebSocket guidance](https://cheatsheetseries.owasp.org/cheatsheets/WebSocket_Security_Cheat_Sheet.html)
- The launcher uses a short-lived, single-use token in the URL fragment. The UI clears it immediately, exchanges it for a tab-scoped session and authenticates REST requests and the first WebSocket message. No log streaming before authentication. Reopen via the shortcut if the session expires.
- Run with the signed-in user's normal permissions. Only register trusted projects. Project scripts can access anything that user can access. Process groups control lifetime and provide no security isolation.
- Start accepts a saved project ID. Review executable, arguments and working directory when saving or changing definitions. Use structured runner arguments and explicit handling for Windows command wrappers. No generic command endpoint or interactive shell in the first release.
- Restrict probes and browser targets to approved local HTTP(S) addresses, disable probe redirects, render output as text, and redact known secrets. Project discovery later reads only user-selected folders and requires review before saving commands.

## 6. Implementation gates for later approval

| Order | Deliverable | Evidence required before moving on |
| --- | --- | --- |
| 1 | Windows process supervisor | A test launcher with a child process starts and stops cleanly. A separate process survives. Paths with spaces and apostrophes work |
| 2 | One complete browser workflow | Register one real project, launch from a shortcut, start, inspect logs, refresh, stop and restart without a terminal |
| 3 | Multi-service reliability | Test dependency failure, timeout, duplicate clicks, simultaneous tabs, external port conflicts, interrupted startup and engine crash |
| 4 | Dashboard polish and access checks | Verify editor and browser preferences, reject unauthorized requests and confirm the dashboard is unreachable from another device |

**Later backlog** — Selected-folder discovery, monitoring, Development Mode workspaces, scheduling, recovery policies, native desktop packaging, mobile access and AI assistance. Each remains separate from the core launch workflow.

**Stopping point** — This document defines the design and future acceptance checks. No implementation or tests have been performed.
