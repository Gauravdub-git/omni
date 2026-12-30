# Omni

Start, watch and stop local projects from one page. Built for one person on one Windows PC.

## Open it

Double-click **Omni** in this folder. The first start takes about three seconds. After that, the same shortcut just opens the page again.

Closing the browser tab leaves your projects running. To close Omni itself, press **Quit Omni** at the bottom of the sidebar. It stops everything Omni started, and nothing else.

You can copy the shortcut to the desktop or pin it to the taskbar.

## Add a project

1. Press **Add project** in the sidebar and paste the folder's path, or press **Browse**. Omni reads the files and shows its plan: which services it will run, on which ports and why, and what they need (Python or Node.js, packages, settings in `.env`, databases on this PC). It doesn't run or change anything yet.
2. Press **Add, install and start**. Omni adds the project, installs what's missing, then starts it and opens the website. **Add only** stops after adding, and **Change details** is there if a guess is wrong.

Got a folder full of projects? Choose **A folder of projects**, tick the ones you want and press **Add**. Each one is worked out and set up the same way.

How Omni picks what to run:

- **One service per program.** A backend reachable from two folders is listed once.
- **Left out, with the reason shown:** tests and samples, a second copy of the project (such as `shop-github` inside `shop`, or a separate git repository inside this one), phone apps, a root script that only starts a workspace member, and a dev server for a website that a backend already serves built. Press **Include it** to run one anyway.
- **Every service gets its own port,** inside the project and apart from your other projects and from what's running now. Omni moves a port only when nothing points at it, and only in a way the framework honours (`--port --strictPort` for Vite, `-p` for Next.js, `PORT` for Create React App and for apps that read it, and the port argument for uvicorn, Flask, Streamlit and Django). A port named in another service's files, such as a proxy target, an API address in `.env` or a CORS list, stays where it is, and the plan says so.
- **A website waits for the backends it talks to,** and Omni opens it once everything is up. An API with no page of its own opens on `/docs`.

For a project added before this, open its **Edit** tab and press **Detect again**, then save.

Omni only installs when you press the button. Python packages go into a `.venv` inside the project, never into the Python shared by the whole PC. Omni can't install a missing Python version, database or program, or fill in a key for you, so it tells you what's missing. It installs a package only if the project lists it or the import is one Omni knows. Anything else it just points out.

There is a small example in `examples\demo-shop` that needs nothing installed beyond Node.js and Python.

Settings can be kept in two places:

- **In Omni** (the usual choice): the project folder isn't touched.
- **In `omni.yaml`** inside the project, so the settings travel with the code. Omni shows the exact change before writing the file. If the file, or an npm script Omni runs, is edited somewhere else, Omni asks you to approve the change before the next start.

Every saved version is kept, and any of them can be restored from the project's **Versions** tab.

## Getting around

The sidebar lists every page and every project. A running project has a green light and its port beside its name. The ring in Omni's logo has a piece for each project, and lights up the ones that are running. **Setup**, **Check** or **Failed** means it needs you. Press **Ctrl+K** to jump to a project or page, or to start or stop a project by typing part of its name.

**Ports** shows each port your projects use, what's on it right now, ports two projects share, and other programs listening on this PC.

## The dashboard

The top of the page shows what's running: live processor use over the last three minutes, memory split by project, and a timeline of when each project ran in the last seven days.

Below it, each project is a card. The front of the card is a picture of its website, taken after a start, or artwork in the project's own colour until there is one. It's dimmed while the project is off. The card names what the project is built with, lists its services and their ports, and shows its load while it runs. Every card opens the project in VS Code, and in the browser once it's running. Click a card for its details in the sidebar: output, what it needs, past runs, versions and settings. The button at the top of the sidebar makes it fill the window.

Omni takes the pictures itself, by opening the website unseen in the Edge or Chrome on this PC with an empty profile. They stay in `data\pictures`. **New picture** in a project's details takes a fresh one, and a switch in Settings turns pictures off and deletes them.

## Things worth knowing

- **Ready means ready.** A service with a port counts as started only once it answers. It can listen on `127.0.0.1` or `::1`.
- **A failed start cleans up after itself.** If one service fails, the ones already started are stopped again.
- **Stopping is polite first.** Omni sends Ctrl+C, then Ctrl+Break, and ends the processes only if they haven't closed in time. The wait is set per service.
- **If Omni crashes, its projects close too.** Windows does this, so nothing is left running unseen.
- **Programs started elsewhere are left alone.** If something already uses a port, Omni says what it is. It never closes it.
- **Schedules run only while Omni is open.** A missed time isn't made up later.
- **Passwords and keys** belong in an env file that the service points to. Omni reads that file at start and doesn't store its values. In the output, it hides the values of anything named like a secret, such as `API_KEY`.
- **Port 5050** is Omni's own. If it's taken, Omni uses the next free one and tells you. It can be changed in Settings.

## Where things are

| What | Where |
| --- | --- |
| Settings, history, versions | `data\omni.db` (SQLite) |
| Saved output, about 20 MB at most per service | `data\logs` |
| Pictures of your websites | `data\pictures` |
| Database backups | `data\backups` |
| Omni's own log, if it won't start | `data\engine.log` |

Omni keeps everything inside this folder. To move or back up Omni, close it and copy the folder. After moving it, delete `.venv` and run `setup.cmd` again.

## Repair or update

Close Omni and run `setup.cmd`. It's safe to run again and doesn't touch `data`. It needs Python 3.11 or newer and Node.js.

## From a terminal

Run these in the `engine` folder:

```powershell
..\.venv\Scripts\python -m omni.launcher --status
..\.venv\Scripts\python -m omni.launcher --quit
```

## Changing the code

- `engine\omni` is the Python engine (FastAPI). `winproc.py` starts and ends Windows processes, `coordinator.py` decides what happens when, `discover.py` and `needs.py` read a folder to work out what it runs and needs, and `api.py` is what the page talks to.
- `ui\src` is the page (React, TypeScript, Tailwind). After a change, run `npm run build` in `ui` and refresh the browser.
- Tests start real processes and take about four minutes. They don't touch your data:

```powershell
.venv\Scripts\python -m pip install -r requirements-dev.txt
```

```powershell
cd engine; ..\.venv\Scripts\python -m pytest tests
```

## Choices that differ from the Revision 3 design

- **SQLite instead of SQL Server.** Omni has one user and a few thousand small rows. With SQL Server, Omni couldn't open until a separate database service was running, and it would gain nothing in return.
- **Data is kept in this folder** instead of `%LOCALAPPDATA%\Omni`, so Omni never writes elsewhere on the PC.
- **Each service has its own hidden console** instead of sharing one, so a Ctrl+C meant for one service can't reach another.
