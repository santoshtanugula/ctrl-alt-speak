"""Practice apps as web apps in a real Edge window: a mail client, a spreadsheet, an invoice,
notes. Same made-up data and the same state file as the Tk practice apps (demodesk.py), so
every check stays exact; they only look and feel like real 2026 products.

    python -m freefall demoapp --kind mail --data in.json --state out.json   (FREEFALL_WEB_APPS=1)

Each app runs its own loopback server and its own Edge with a throwaway profile in a temp
folder (no account, no history, no extensions), so nothing of the person's browser shows and
the window closes with the app. Edge maps the app's address (mail.localhost) to that server.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).parent
STATIC = HERE / "static"
FONTS = HERE.parent / "assets" / "fonts"
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".ttf": "font/ttf", ".svg": "image/svg+xml", ".json": "application/json"}
HOSTS = {"mail": "mail.localhost", "sheet": "sheets.localhost", "invoice": "billing.localhost",
         "notes": "notes.localhost", "calendar": "calendar.localhost"}
BROWSERS = {"edge": [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                     r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"],
            "chrome": [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                       r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"]}
# What the viewer sees: plain app names in one made-up studio's workspace. The page title is the
# tab's title; the browser adds its own name to make the window title the guard checks.
NAMES = {"mail": "Mail", "sheet": "Sheets", "invoice": "Billing", "notes": "Notes", "calendar": "Calendar"}
STUDIO = "Tinbird Studio"
PORT = 80          # the browser shows "mail.localhost", no port; any *.localhost is this PC, always
HELLO = b"freefall-desk"


SUFFIX = {"chrome": " - Google Chrome", "edge": " - Profile 1 - Microsoft\u200b Edge"}


def page_title(kind: str) -> str:
    """The tab's title: the app's plain name and the studio's short name."""
    return f"{NAMES[kind]} · {STUDIO.split()[0]}"


def window_title(kind: str) -> str:
    """The browser window's exact title (the guard and the recorder match it exactly)."""
    return page_title(kind) + SUFFIX[browser()[0]]


def has(kind: str) -> bool:
    return (STATIC / f"{kind}.html").exists()


def window_place(inside: tuple) -> tuple[int, int, int, int]:
    """A practice-app place (width, height of the inside, left, top, in design pixels) as a browser
    window of the same outer size as the Tk window (its title bar is about 31): the browser's own
    bar takes its room from the page, so layouts made for the Tk apps still fit the stage."""
    w, h, x, y = (int(v) for v in inside)
    return w, h + 31, x, y


def browser() -> tuple[str, str]:
    """(name, path) of the browser the practice apps open in: FREEFALL_WEB_BROWSER, else Chrome, else Edge."""
    want = os.environ.get("FREEFALL_WEB_BROWSER", "")
    for name in ([want] if want in BROWSERS else []) + ["chrome", "edge"]:
        for path in BROWSERS[name]:
            if os.path.exists(path):
                return name, path
    return "edge", "msedge.exe"


class Desk:
    """The apps open now, by address (host name): their page, made-up data and state file. One
    process holds port 80 for every practice app open at the time; the others register with it."""

    def __init__(self):
        self.apps: dict[str, dict] = {}
        self.lock = threading.Lock()

    def add(self, host: str, kind: str, data: dict, title: str, state: str):
        with self.lock:
            self.apps[host] = {"kind": kind, "data": data, "title": title, "state": state}

    def drop(self, host: str):
        with self.lock:
            self.apps.pop(host, None)

    def get(self, host: str) -> dict | None:
        with self.lock:
            return self.apps.get(host)


# ---------------------------------------------------------------- who may talk to the server
# Every page in the person's own browser also connects from 127.0.0.1, so "local" proves nothing:
# registering needs a token only our processes can read, a page may only report its own state, and
# state is only ever written inside the practice folders.
TOKEN_HEADER = "X-Desk-Token"


def token_file(port: int) -> Path:
    return Path.home() / ".freefall" / f"webdesk-{port}.token"


def _read_token(port: int) -> str:
    try:
        return token_file(port).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def state_roots() -> list[Path]:
    import tempfile

    return [(Path.home() / ".freefall").resolve(), Path(tempfile.gettempdir()).resolve()]


def state_allowed(path: str | Path) -> bool:
    """A practice app's state file: a .json inside ~/.freefall or the temp folder, nowhere else."""
    try:
        p = Path(path).resolve()
    except (OSError, ValueError):
        return False
    return p.suffix == ".json" and any(root in p.parents for root in state_roots())


class _Exclusive(ThreadingHTTPServer):
    """A server that owns its port: on Windows, address reuse lets a second process bind the same
    port without an error (the second practice app then served nothing); exclusive use refuses it."""
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        import socket

        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def server_close(self):
        super().server_close()
        try:
            if _read_token(self.server_address[1]) == getattr(self, "token", None):
                token_file(self.server_address[1]).unlink()
        except OSError:
            pass


def make_server(desk: Desk, port: int = PORT) -> ThreadingHTTPServer:
    import hmac
    import secrets

    from ..demodesk import sheet_value, write_state

    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):            # quiet
            pass

        def _send(self, body: bytes, ctype: str, code: int = 200):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _app(self):
            return desk.get((self.headers.get("Host") or "").split(":")[0].lower())

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/__desk":
                return self._send(HELLO, "text/plain")
            app = self._app()
            if path in ("/", "/index.html"):
                if not app:
                    return self._send(b"This practice app is closed.", "text/plain", 404)
                page = (STATIC / f"{app['kind']}.html").read_text(encoding="utf-8").replace("{{TITLE}}", app["title"]).replace(
                    "{{NAME}}", NAMES.get(app["kind"], app["title"])).replace("{{STUDIO}}", STUDIO)
                return self._send(page.encode("utf-8"), TYPES[".html"])
            if path == "/data.json":
                return self._send(json.dumps(app["data"] if app else {}, ensure_ascii=False).encode("utf-8"), TYPES[".json"])
            name = path.lstrip("/")
            base = FONTS if name.startswith("fonts/") else STATIC
            file = (base / (name[6:] if name.startswith("fonts/") else name)).resolve()
            if base.resolve() in file.parents and file.is_file():
                return self._send(file.read_bytes(), TYPES.get(file.suffix, "application/octet-stream"))
            self._send(b"not found", "text/plain", 404)

        def _refuse(self, code: int = 403):
            return self._send(b"{}", TYPES[".json"], code)

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(min(n, 4_000_000))      # read it first: refusing unread breaks the connection
            # Only JSON: another site's page can send text/plain without asking first, but JSON
            # makes the browser ask (a preflight), and this server never says yes to one.
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
                return self._refuse(415)
            try:
                body = json.loads(raw.decode("utf-8") or "{}")
            except ValueError:
                return self._refuse(400)
            if not isinstance(body, dict):
                return self._refuse(400)
            if self.path in ("/__register", "/__unregister"):
                given = self.headers.get(TOKEN_HEADER) or ""
                if self.client_address[0] != "127.0.0.1" or not hmac.compare_digest(given, token):
                    return self._refuse()
                if self.path == "/__unregister":
                    desk.drop(str(body.get("host", "")))
                else:
                    try:
                        host, state = str(body["host"]).lower(), str(body["state"])
                        if not host.endswith(".localhost") or not state_allowed(state):
                            return self._refuse()
                        desk.add(host, body["kind"], body["data"], body["title"], state)
                    except (KeyError, TypeError):
                        return self._refuse(400)
            elif self.path == "/state":
                app = self._app()
                site = (self.headers.get("Host") or "").lower()          # name, and port if not 80
                where = (self.headers.get("Origin") or self.headers.get("Referer") or "").lower()
                if where and not (where == f"http://{site}" or where.startswith(f"http://{site}/")):
                    return self._refuse()             # a page may only report its own app's state
                if app and state_allowed(app["state"]):
                    if app["kind"] == "sheet" and isinstance(body.get("formulas"), list):
                        # what each cell shows, worked out exactly as the Tk sheet does
                        f = [[str(v) for v in row] for row in body["formulas"]]
                        body["cells"] = [[sheet_value(v, f) for v in row] for row in f]
                    write_state(Path(app["state"]), {"kind": app["kind"], **body})
            self._send(b"{}", TYPES[".json"])

    server = _Exclusive(("127.0.0.1", port), Handler)
    server.token = token
    # only our own processes read this file: it is in the person's own profile folder
    path = token_file(server.server_address[1])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token, encoding="utf-8")
    return server


def _post(port: int, path: str, payload: dict) -> bool:
    import urllib.request

    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json", TOKEN_HEADER: _read_token(port)})
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status == 200
    except OSError:
        return False


def _is_desk(port: int) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/__desk", timeout=2) as r:
            return r.read() == HELLO
    except OSError:
        return False


def open_desk(host: str, kind: str, data: dict, title: str, state: Path):
    """Serve this app: hold port 80 if it is free, else join the practice apps already holding it.
    Returns (server or None, port, address). If port 80 is someone else's, a port of our own."""
    entry = {"host": host, "kind": kind, "data": data, "title": title, "state": str(state)}
    for _ in range(3):
        try:
            desk = Desk()
            desk.add(host, kind, data, title, str(state))
            server = make_server(desk, PORT)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            return server, PORT, f"http://{host}/"
        except OSError:
            if _is_desk(PORT) and _post(PORT, "/__register", entry):
                return None, PORT, f"http://{host}/"
            time.sleep(0.3)
    desk = Desk()
    desk.add("localhost", kind, data, title, str(state))
    server = make_server(desk, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1], f"http://localhost:{server.server_address[1]}/"


def browser_command(url: str, profile: Path, place: tuple[int, int, int, int], app: bool = False) -> list[str]:
    w, h, x, y = place
    name, path = browser()
    quiet = ["--no-first-run", "--no-default-browser-check", "--disable-sync", "--disable-extensions",
             "--disable-component-update", "--disable-background-networking", "--hide-crash-restore-bubble",
             "--no-pings", "--disable-session-crashed-bubble", "--password-store=basic",
             # The page's controls in UI Automation from the first look: without it Chrome and Edge
             # build that tree only after a first query, and numbered controls saw just the browser's
             # own buttons for about a second (measured on Windows 11).
             "--force-renderer-accessibility"]
    if name == "edge":
        quiet.append("--disable-features=msEdgeSidebarV2,msHubApps,msUndersideButton,EdgeCollections,"
                     "msEdgeShopping,Translate,msImplicitSignin,msEdgeWelcomePage")
    else:
        quiet.append("--disable-features=Translate,OptimizationHints,MediaRouter,GlobalMediaControls")
    return [path, f"--user-data-dir={profile}", *quiet, f"--window-position={x},{y}", f"--window-size={w},{h}",
            *([f"--app={url}"] if app else ["--new-window", url])]


def run(kind: str, data: dict, state_path: Path, title: str, place: tuple[int, int, int, int],
        seconds: float = 180.0, focus: bool = False) -> int:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    _own_job()
    host = HOSTS.get(kind, f"{kind}.localhost")
    server, port, url = open_desk(host, kind, data, title, state_path)
    profile = Path(tempfile.mkdtemp(prefix="freefall-edge-"))
    subprocess.Popen(browser_command(url, profile, place, app=os.environ.get("FREEFALL_WEB_APP_MODE") == "1"))
    try:
        # The Edge started here hands over to a browser process of its own and exits, so the app
        # lives until its time is up (or it is ended), and the window's close ends nothing.
        server = _keep_served(server, port, host, kind, data, title, state_path, seconds)
    finally:
        _stop(profile)
        if server is None:
            _post(port, "/__unregister", {"host": host})
        else:
            # Apps that joined this one keep their pages: hand them a moment to finish, then close.
            server.shutdown()
            server.server_close()
        for _ in range(20):
            shutil.rmtree(profile, ignore_errors=True)
            if not profile.exists():
                break
            time.sleep(0.25)
    return 0


def _keep_served(server, port: int, host: str, kind: str, data: dict, title: str, state: Path, seconds: float):
    """Live for `seconds`, and keep this app's address answering: an app that joined another one's
    server takes port 80 over when that one ends (the apps of a scene can outlive the one that held
    it, and the next scene's first app can join a server that is just closing), and re-joins one
    that has lost its entry. Returns the server this app ends up holding, if any."""
    end = time.time() + seconds
    entry = {"host": host, "kind": kind, "data": data, "title": title, "state": str(state)}
    while time.time() < end:
        time.sleep(min(0.5, max(0.0, end - time.time())))
        if server is not None or port != PORT:
            continue
        if _is_desk(PORT):
            _post(PORT, "/__register", entry)          # cheap, and repairs a lost entry
            continue
        try:
            desk = Desk()
            desk.add(host, kind, data, title, str(state))
            server = make_server(desk, PORT)
            threading.Thread(target=server.serve_forever, daemon=True).start()
        except OSError:
            pass                                        # another app took it first; join it next time
    return server


def _stop(profile: Path) -> None:
    """End this app's Edge: every Edge process started with its own throwaway profile, and no other."""
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' or Name='chrome.exe'\" | Where-Object { $_.CommandLine -like '*"
          + str(profile).replace("'", "''") + "*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force "
          "-ErrorAction SilentlyContinue }")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, timeout=30)


def _own_job() -> None:
    """Put this process in a job that ends everything in it when the process ends, however it ends:
    the Edge it starts (and the processes that Edge starts) belong to the job too, so a practice app
    that is stopped from outside leaves no browser behind."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32 = ctypes.windll.kernel32
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return
    info = EXTENDED()
    info.BasicLimitInformation.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info))
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    if k32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(k32.GetCurrentProcess())):
        globals()["_JOB"] = job                               # kept open for this process's life
