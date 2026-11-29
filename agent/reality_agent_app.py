#!/usr/bin/env python3
"""
Business Reality Engine agent - the one-file version for ordinary users.

Double-click it. A page opens in the browser, the owner pastes the code from the app, and it says whether the system was
found and synced. It then keeps running quietly in the background, starts with the computer, and picks up a second or
third system added later without being restarted. There is nothing to install and nothing to type.

The page is served only to this computer (127.0.0.1), needs a key that lives in the owner's own folder, and refuses
requests from other websites, so a web page cannot use it to connect the agent to someone else's account.

    RealityAgent.exe                open the page (and start if it is not running)
    RealityAgent.exe --background   start quietly (what runs at start-up)
    RealityAgent.exe --remove-startup
"""
import http.client
import http.server
import json
import os
import re
import secrets
import socketserver
import sys
import threading
import time
import webbrowser
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reality_agent as R  # noqa: E402
import systems as S  # noqa: E402
import dbconn  # noqa: E402

PORT = 47821
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "RealityAgent"
MAX_LOG_BYTES = 2 * 1024 * 1024


def home_dir() -> Path:
    return Path(os.environ.get("REALITY_AGENT_HOME") or (Path.home() / ".reality-agent"))


def config_path(home: Path) -> Path:
    return home / "config.json"


def read_config(home: Path) -> dict:
    try:
        cfg = json.loads(config_path(home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    cfg.setdefault("state_file", str(home / "state.db"))
    return cfg


def make_logger(home: Path):
    home.mkdir(parents=True, exist_ok=True)
    path = home / "agent.log"
    lock = threading.Lock()

    def log(*parts):
        line = f"{datetime.now().isoformat(timespec='seconds')} {' '.join(str(p) for p in parts)}\n"
        with lock:
            try:
                if path.exists() and path.stat().st_size > MAX_LOG_BYTES:
                    path.replace(home / "agent.log.old")
                with open(path, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError:
                pass
    return log


def profiles_for(home: Path) -> dict:
    return S.load_profiles(home / "profiles.d")


# ---- start with the computer ------------------------------------------------------------------------------------------

def startup_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --background'
    return f'"{sys.executable}" "{os.path.abspath(__file__)}" --background'


def set_startup(enable: bool) -> bool:
    """Registers (or removes) the start-with-Windows entry for this user. No administrator rights are needed. False elsewhere."""
    if not sys.platform.startswith("win"):
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if enable:
                winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, startup_command())
            else:
                try:
                    winreg.DeleteValue(k, RUN_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


# ---- the page --------------------------------------------------------------------------------------------------------

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Business Reality Engine agent</title>
<style>
body{font:16px/1.5 system-ui,Segoe UI,sans-serif;margin:0;background:#f5f6f4;color:#1c2321}
main{max-width:640px;margin:0 auto;padding:28px 20px}
h1{font-size:22px;margin:0 0 4px} p.sub{margin:0 0 22px;color:#566}
.card{background:#fff;border:1px solid #d9ddd9;border-radius:12px;padding:16px 18px;margin-bottom:14px}
.row{display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap}
.dot{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:8px;background:#8a8f98}
.ok{background:#1b8a5a}.wait{background:#d4a017}.bad{background:#c0392b}
small{color:#566} input[type=text],input[type=password]{width:100%;box-sizing:border-box;padding:11px;border:1px solid #b9c0bb;border-radius:8px;font-size:15px}
button{font-size:15px;padding:10px 18px;border-radius:8px;border:1px solid #b9c0bb;background:#fff;cursor:pointer}
button.main{background:#1b5a54;color:#fff;border-color:#1b5a54}
#msg{margin:10px 0;min-height:1.4em}.err{color:#c0392b}.good{color:#1b8a5a}
</style></head><body><main>
<h1>Business Reality Engine</h1>
<p class="sub">This small program lets the app see your business systems on this computer. You can close this page: it keeps working in the background and starts with the computer.</p>
<div id="systems"></div>
<div class="card"><b>Connect a system</b>
<p><small>In the app, open <b>Data &rarr; Your systems</b>, tick the systems on this computer, copy the code, and paste it here. One code connects them all.</small></p>
<form id="f"><input type="text" id="code" placeholder="Paste the code here" autocomplete="off" spellcheck="false">
<p><button class="main" id="go">Connect</button></p></form><div id="msg" role="status"></div></div>
<div class="card"><b>Connect a database</b>
<p><small>For a database that runs as a server: on this computer, on your network, or hosted. Its password stays on this computer and is never sent to the app. Please use a login that can only read.</small></p>
<p><button id="d_find">Find database servers on this computer</button> <label><small><input type="checkbox" id="d_lan"> also look on my office network</small></label></p><div id="d_found"></div>
<form id="d"><p><select id="d_kind"><option value="postgres">PostgreSQL</option><option value="mysql">MySQL / MariaDB</option><option value="mssql">SQL Server</option><option value="odbc">Access or other ODBC</option></select></p>
<p><label for="d_name"><small>Name for this connection</small></label><br><input type="text" id="d_name"></p>
<div id="d_server"><p><label for="d_host"><small>Server address</small></label><br><input type="text" id="d_host"></p><p><label for="d_port"><small>Port (empty for the usual one)</small></label><br><input type="text" id="d_port"></p>
<p><label for="d_database"><small>Database (empty to choose from a list)</small></label><br><input type="text" id="d_database"></p><p><label for="d_user"><small>User name</small></label><br><input type="text" id="d_user"></p><p><label for="d_password"><small>Password</small></label><br><input type="password" id="d_password" autocomplete="off"></p></div>
<div id="d_odbc" style="display:none"><p><label for="d_cs"><small>Connection string</small></label><br><input type="text" id="d_cs"></p></div>
<p><button type="button" id="d_dbs">Show the databases on this server</button> <button class="main" id="d_go">Test and save</button></p></form><div id="d_dblist"></div><div id="d_msg" role="status"></div><div id="d_list"></div></div>
<script>
const $=s=>document.querySelector(s);
const esc=t=>String(t??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
async function api(p,b){const r=await fetch(p,{method:b?"POST":"GET",headers:{"Content-Type":"application/json"},body:b?JSON.stringify(b):undefined,credentials:"same-origin"});const j=await r.json().catch(()=>({}));if(!r.ok)throw new Error(j.error||"Something went wrong");return j}
function tone(s){return s==="connected"?"ok":["needs_choice","needs_confirmation","locked","starting","engine_unreachable"].includes(s)?"wait":"bad"}
async function draw(){try{const j=await api("/api/status");
$("#d_list").innerHTML=Object.entries(j.connections||{}).map(([n,c])=>`<p><small>${esc(n)}: ${esc(c.kind)} ${esc(c.host||"")} ${esc(c.database||"")}</small> <button onclick="rmDb(${esc(JSON.stringify(n)).replace(/&quot;/g,"&#34;")})"><small>Remove</small></button></p>`).join("");
$("#systems").innerHTML=j.systems.map(s=>`<div class="card"><div class="row"><div><b>${esc(s.label)}</b><br><small>${esc(s.detail||"")}</small>${s.path?`<br><small>${esc(s.path)}</small>`:""}</div>
<div><span class="dot ${tone(s.state)}"></span>${esc(s.headline)}</div></div>
${s.state==="not_found"||s.state==="not_this_system"?`<p><small>Not in the usual place? Paste the full path of its database file:</small><br><input type="text" id="p_${esc(s.connector_id)}" placeholder="C:\\\\...\\\\database file"> <button onclick="setPath('${esc(s.connector_id)}')">Use this file</button></p>`:""}
<p><button onclick="rm('${esc(s.connector_id)}')"><small>Remove from this computer</small></button></p></div>`).join("")}catch(e){}}
async function setPath(id){try{await api("/api/path",{connector_id:id,path:$("#p_"+id).value.trim()});$("#msg").className="good";$("#msg").textContent="Saved. Checking it now."}catch(e){$("#msg").className="err";$("#msg").textContent=e.message}}
async function rm(id){if(!confirm("Stop reading this system on this computer? Its data already in the app stays until you disconnect it there."))return;try{await api("/api/remove",{connector_id:id});draw()}catch(e){$("#msg").className="err";$("#msg").textContent=e.message}}
$("#f").onsubmit=async e=>{e.preventDefault();$("#go").disabled=true;$("#msg").className="";$("#msg").textContent="Connecting…";
try{const j=await api("/api/add",{code:$("#code").value.trim()});$("#code").value="";$("#msg").className="good";$("#msg").textContent=j.message;draw()}catch(e){$("#msg").className="err";$("#msg").textContent=e.message}$("#go").disabled=false};
$("#d").onsubmit=async e=>{e.preventDefault();const odbc=$("#d_kind").value==="odbc";$("#d_go").disabled=true;$("#d_msg").className="";$("#d_msg").textContent="Testing the connection…";
try{const j=await api("/api/db/save",{kind:$("#d_kind").value,name:$("#d_name").value,host:$("#d_host").value,port:$("#d_port").value,database:$("#d_database").value,user:$("#d_user").value,password:$("#d_password").value,connection_string:odbc?$("#d_cs").value:""});
$("#d_password").value="";$("#d_msg").className="good";$("#d_msg").textContent="Connected. It has "+j.tables+" tables."+(j.writable?" This login is allowed to change data. The agent only reads, but a read-only login is safer.":"")+" Open the app to review what was found.";draw()}catch(e){$("#d_msg").className="err";$("#d_msg").textContent=e.message}$("#d_go").disabled=false};
const NAMES={postgres:"PostgreSQL",mysql:"MySQL / MariaDB",mssql:"SQL Server",odbc:"ODBC"};
$("#d_find").onclick=async()=>{$("#d_found").textContent="Looking…";try{const j=await api("/api/db/servers",{lan:$("#d_lan").checked});
$("#d_found").innerHTML=j.servers.length?j.servers.map((s,i)=>`<p><button type="button" data-i="${i}">${esc(NAMES[s.kind])} ${s.host?"at "+esc(s.host)+":"+s.port:esc(s.name)}</button></p>`).join("")+"<p><small>Choose one, then enter the user name and password you use for it.</small></p>":"<p><small>None found. If it is hosted elsewhere, fill in its address below.</small></p>";
$("#d_found").querySelectorAll("button").forEach(b=>b.onclick=()=>{const s=j.servers[b.dataset.i];$("#d_kind").value=s.kind;$("#d_kind").onchange();if(s.host)$("#d_host").value=s.host;if(s.port)$("#d_port").value=s.port;if(s.connection_string)$("#d_cs").value=s.connection_string;$("#d_user").focus()})}catch(e){$("#d_found").textContent=e.message}};
$("#d_dbs").onclick=async()=>{$("#d_dblist").textContent="Asking the server…";try{const j=await api("/api/db/databases",{kind:$("#d_kind").value,host:$("#d_host").value,port:$("#d_port").value,user:$("#d_user").value,password:$("#d_password").value});
$("#d_dblist").innerHTML=j.databases.length?"<p><small>Click the one that holds your business:</small></p>"+j.databases.map((d,i)=>`<p><button type="button" data-i="${i}">${esc(d.name)}</button>${d.tables!=null?` <small>${d.tables} tables</small>`:""}</p>`).join(""):"<p><small>This login can see no databases. Ask whoever runs the server to give it access to yours.</small></p>";
$("#d_dblist").querySelectorAll("button").forEach(b=>b.onclick=()=>{const n=j.databases[b.dataset.i].name;$("#d_database").value=n;if(!$("#d_name").value)$("#d_name").value=n;$("#d").requestSubmit()})}catch(e){$("#d_dblist").textContent=e.message}};
$("#d_kind").onchange=()=>{const o=$("#d_kind").value==="odbc";$("#d_server").style.display=o?"none":"";$("#d_odbc").style.display=o?"":"none"};
async function rmDb(n){if(!confirm("Remove this database connection from this computer?"))return;try{await api("/api/db/remove",{name:n});draw()}catch(e){}}
draw();setInterval(draw,3000);
</script></main></body></html>"""


def build_server(home: Path, runners: list, port: int = PORT, log=print, key: str | None = None):
    """The local page and its small API. `runners` is the live list from run_loop."""
    home.mkdir(parents=True, exist_ok=True)
    key_file = home / "ui.key"
    key = key or secrets.token_urlsafe(24)
    write_lock = threading.Lock()

    def current_key() -> str:
        """The key file is the one source of truth, so a page opened with whatever the file holds is always accepted."""
        try:
            return key_file.read_text(encoding="utf-8").strip() or key
        except OSError:
            try:                                  # the file was removed (a clean-up, an antivirus): put it back so the next click finds this copy
                key_file.write_text(key, encoding="utf-8")
                os.chmod(key_file, 0o600)
            except OSError:
                pass
            return key

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "RealityAgent"

        def log_message(self, *a):
            pass

        def _port(self):
            return self.server.server_address[1]

        def _send(self, code, body, ctype="application/json", extra=None):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj))

        def _host_ok(self):
            return (self.headers.get("Host") or "") in (f"127.0.0.1:{self._port()}", f"localhost:{self._port()}")

        def _cookie_ok(self):
            key = current_key()
            for part in (self.headers.get("Cookie") or "").split(";"):
                name, _, val = part.strip().partition("=")
                if name == "bre_k" and secrets.compare_digest(val, key):
                    return True
            return False

        def do_GET(self):
            if not self._host_ok():
                return self._json(403, {"error": "Not allowed"})
            url = urlparse(self.path)
            given = (parse_qs(url.query).get("k") or [""])[0]
            key = current_key()
            if given and secrets.compare_digest(given, key):          # opened from the agent itself: remember the key, then drop it from the address
                return self._send(302, b"", "text/plain", extra={"Location": "/", "Set-Cookie": f"bre_k={key}; HttpOnly; SameSite=Strict; Path=/"})
            if not self._cookie_ok():
                return self._send(403, "Open this page by double-clicking RealityAgent.exe.", "text/plain")
            if url.path == "/api/status":
                return self._json(200, {"systems": status_list(home, runners), "connections": {k: dbconn.public(v) for k, v in dbconn.load_connections(home).items()}})
            if url.path == "/":
                return self._send(200, PAGE, "text/html")
            self._json(404, {"error": "Not found"})

        def _database(self, path, body):
            """A database server's login is kept in this computer's connections file only. It is tested here and never sent to the app."""
            if path == "/api/db/servers":                                # ports only: no login is tried on anything found
                hosts = ["127.0.0.1"] + (dbconn.own_network_hosts() if body.get("lan") else [])
                return self._json(200, {"servers": dbconn.find_servers(hosts)})
            conns = dbconn.load_connections(home)
            name = re.sub(r"[^A-Za-z0-9 ._-]", "", str(body.get("name", ""))).strip()[:40]
            if path == "/api/db/remove":
                conns.pop(name, None)
                dbconn.save_connections(home, conns)
                return self._json(200, {"ok": True})
            kind = str(body.get("kind", ""))
            if kind not in dbconn.KINDS or (path == "/api/db/save" and not name):
                return self._json(400, {"error": "Choose the kind of database and give the connection a name."})
            spec = {"kind": kind, "name": name}
            for k in ("host", "database", "user", "password", "connection_string"):
                if str(body.get(k, "")).strip():
                    spec[k] = str(body[k]).strip()
            if str(body.get("port", "")).strip().isdigit():
                spec["port"] = int(body["port"])
            if body.get("ssl") in (True, False):
                spec["ssl"] = body["ssl"]
            if path == "/api/db/databases":
                try:
                    return self._json(200, {"databases": dbconn.list_databases(spec)})
                except dbconn.DbProblem as e:
                    return self._json(400, {"error": e.message})
            if kind == "odbc" and "connection_string" not in spec or kind != "odbc" and "database" not in spec:
                return self._json(400, {"error": "Fill in the database name (or the connection string for an ODBC database)."})
            try:
                con = dbconn.connect(spec)
            except dbconn.DbProblem as e:
                return self._json(400, {"error": e.message})
            try:
                described = con.describe()
                writable = con.writable()
            finally:
                con.close()
            if path == "/api/db/save":
                conns[name] = spec
                dbconn.save_connections(home, conns)
                log("database connection saved", name, kind)
            return self._json(200, {"ok": True, "tables": len(described["tables"]), "writable": writable, "error": described["error"]})

        def do_POST(self):
            origin = self.headers.get("Origin")
            if not self._host_ok() or not self._cookie_ok() or (origin and origin not in (f"http://127.0.0.1:{self._port()}", f"http://localhost:{self._port()}")):
                return self._json(403, {"error": "Not allowed"})
            try:
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(min(size, 65536)) or b"{}")
                assert isinstance(body, dict)
            except (ValueError, AssertionError):
                return self._json(400, {"error": "That request was not understood."})
            path = urlparse(self.path).path
            with write_lock:
                cfg = read_config(home)
                profiles = profiles_for(home)
                if path == "/api/add":
                    try:
                        cfg = S.add_system(cfg, str(body.get("code", "")), profiles)
                    except ValueError as e:
                        return self._json(400, {"error": str(e)})
                    R._save_config(str(config_path(home)), cfg)
                    set_startup(True)
                    labels = [d.get("name") or profiles[d["system"]]["label"] for d in S.decode_codes(str(body["code"]))]
                    label = " and ".join([", ".join(labels[:-1]), labels[-1]] if len(labels) > 1 else labels)
                    log("connected", label)
                    return self._json(200, {"message": f"{label} connected. Looking for {'their' if len(labels) > 1 else 'its'} data…"})
                if path in ("/api/db/servers", "/api/db/databases", "/api/db/save", "/api/db/remove"):
                    return self._database(path, body)
                system, cid = str(body.get("system", "")), str(body.get("connector_id") or "")
                mine = (lambda x: x["connector_id"] == cid) if cid else (lambda x: x["system"] == system)     # one of several systems of the owner's own is named by its connection
                if not any(mine(x) for x in cfg.get("systems", [])):
                    return self._json(404, {"error": "That system is not connected here."})
                if path == "/api/path":
                    p = str(body.get("path", "")).strip().strip('"')
                    for x in cfg["systems"]:
                        if mine(x):
                            x.pop("path", None) if not p else x.update(path=p)
                elif path == "/api/remove":
                    cfg["systems"] = [x for x in cfg["systems"] if not mine(x)]
                else:
                    return self._json(404, {"error": "Not found"})
                R._save_config(str(config_path(home)), cfg)
                return self._json(200, {"ok": True})

    class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        allow_reuse_address = False          # a second copy must fail to start: that is how it knows one is already running

    srv = Server(("127.0.0.1", port), Handler)      # binds first: a second copy fails here and must not touch the key file
    key_file.write_text(key, encoding="utf-8")
    try:
        os.chmod(key_file, 0o600)
    except OSError:
        pass
    srv.key = key
    return srv


def status_list(home: Path, runners: list) -> list[dict]:
    profiles = profiles_for(home)
    live = {r.entry["connector_id"]: r for r in list(runners)}
    out = []
    for e in read_config(home).get("systems", []):
        p = profiles.get(e["system"])
        if p is None:
            continue
        r = live.get(e["connector_id"])
        st = (r.status if r else {}) or {}
        state = st.get("state") if r and (r.last_heartbeat or st.get("state") == "engine_unreachable") else "starting"
        out.append({"system": e["system"], "connector_id": e["connector_id"], "label": e.get("name") or p["label"], "state": state,
                    "headline": "Connected and synced" if state == S.CONNECTED else ("Starting…" if state == "starting" else S.STATE_WORDS.get(state, state).capitalize()),
                    "detail": st.get("detail") if state != "starting" else "Looking for its data…", "path": st.get("path") if state == S.CONNECTED else None})
    return out


def run_agent(home: Path, stop: threading.Event, log, runners: list) -> None:
    mtime = {"v": None}

    def reload():
        try:
            m = config_path(home).stat().st_mtime_ns
        except OSError:
            m = None
        if m == mtime["v"]:
            return None
        mtime["v"] = m
        return read_config(home)

    cfg = read_config(home)
    mtime["v"] = config_path(home).stat().st_mtime_ns if config_path(home).exists() else None
    S.run_loop(cfg, profiles_for(home), stop, log, reload=reload, runners=runners)


def tell_user(message: str) -> None:
    """The exe has no console, so a failure that only reaches the log looks like a click that does nothing."""
    try:
        if sys.platform.startswith("win"):
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, "Reality Agent", 0x40)
        elif sys.stderr:
            print(message, file=sys.stderr)
    except Exception:
        pass


def show_running(home: Path, port: int, log) -> bool:
    """A copy is already running (usually started with the computer): open its page with the key it accepts.
    False, with a line in the log, if whatever holds the port is not this agent."""
    ours = False
    for _ in range(2):                                           # a running copy restores a missing key file when asked, so the second try reads it
        try:
            key = (home / "ui.key").read_text(encoding="utf-8").strip()
        except OSError:
            key = ""
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            c.request("GET", f"/?k={key}", headers={"Host": f"127.0.0.1:{port}"})
            ours = c.getresponse().status == 302
            c.close()
        except (OSError, http.client.HTTPException):
            break
        if ours:
            break
    if not ours:
        message = f"Reality Agent could not open its page: port {port} is used by another program or by an older agent. Close RealityAgent.exe in Task Manager, then open it again."
        log(message)
        tell_user(message)
        return False
    webbrowser.open(f"http://127.0.0.1:{port}/?k={key}")
    return True


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    home = home_dir()
    if "--remove-startup" in argv:
        print("Removed from start-up." if set_startup(False) else "Nothing to remove.")
        return 0
    log = make_logger(home)
    background = "--background" in argv
    runners: list = []
    try:
        srv = build_server(home, runners, PORT, log)
    except OSError:                                              # the port is taken: normally our own copy, already running
        return 0 if show_running(home, PORT, log) else 1
    stop = threading.Event()
    threading.Thread(target=srv.serve_forever, daemon=True, name="page").start()
    threading.Thread(target=run_agent, args=(home, stop, log, runners), daemon=True, name="agent").start()
    log("agent", S.AGENT_VERSION, "started")
    if set_startup(True) is False and sys.platform.startswith("win"):
        log("could not register to start with the computer")
    if not background or not read_config(home).get("systems"):
        webbrowser.open(f"http://127.0.0.1:{PORT}/?k={srv.key}")
    try:
        while not stop.is_set():
            time.sleep(1)
    except KeyboardInterrupt:
        stop.set()
    return 0


if __name__ == "__main__":
    sys.exit(main())
