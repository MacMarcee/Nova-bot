"""Phone access: serves Nova's own UI over HTTP on the Tailscale address only.

The page is ui.html with a small shim that maps window.pywebview.api.X(...) to POST /rpc/X and
window.onNova events to a server-sent-events stream, so the phone gets the exact same app.
Safety: bound to the Tailscale IP (never LAN/internet), a secret token cookie is required, and
a few methods that only make sense at the PC (mic, file dialogs, restart) are refused.
"""
import hmac
import http.server
import json
import logging
import os
import queue
import secrets
import socket
import subprocess
import threading
import time
from urllib.parse import parse_qs, urlparse

log = logging.getLogger("nova")
PORT = 8765
BLOCKED = {"restart", "run_file", "show_file", "open_url", "start_recording", "stop_recording",
           "saved_reels_pick", "ig_connect", "kreta_browser_start", "test_voice", "set_voice",
           "set_speed", "remote_link", "remote_reset",
           # settings that lower safety or spend money can only be changed at the PC
           "rule_review_set", "learn_auto_set", "set_control_mode", "claude_set", "claude_forget_key",
           "claude_test", "mail_login", "mail_logout", "dchat_connect", "dchat_disconnect"}
SHIM = """<script>(()=>{
const call=n=>(...a)=>fetch('/rpc/'+n,{method:'POST',headers:{'Content-Type':'application/json'},
 body:JSON.stringify(a)}).then(async r=>{if(!r.ok)throw new Error(await r.text());return r.json()});
window.pywebview={api:new Proxy({},{get:(_,n)=>n==='then'?undefined:call(n)})};
addEventListener('DOMContentLoaded',()=>{
 const es=new EventSource('/events');
 es.onmessage=e=>{try{window.onNova&&window.onNova(JSON.parse(e.data))}catch(x){}};
 setTimeout(()=>dispatchEvent(new Event('pywebviewready')),0);
});})();</script>"""


def tailscale_ip():
    for exe in ("tailscale", r"C:\Program Files\Tailscale\tailscale.exe"):
        try:
            out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=8,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.split()
            if out:
                return out[0]
        except Exception:  # noqa: BLE001
            continue
    return None


def get_token(path):
    try:
        with open(path, encoding="utf-8") as f:
            tok = f.read().strip()
        if tok:
            return tok
    except OSError:
        pass
    tok = secrets.token_urlsafe(24)
    with open(path, "w", encoding="utf-8") as f:
        f.write(tok)
    return tok


STATE = {}


def link():
    """{'link', 'qr'} for the settings page (qr is inline SVG)."""
    path = os.path.join(STATE["here"], "data", "phone_link.txt")
    try:
        with open(path, encoding="utf-8") as f:
            url = f.read().strip()
    except OSError:
        return {"link": "", "qr": ""}
    import io
    import segno
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="svg", scale=4, border=0, xmldecl=False,
                                    svgns=True, nl=False)
    return {"link": url, "qr": buf.getvalue().decode("utf-8")}


def reset():
    """New token: the old link and cookies stop working at once."""
    tok = secrets.token_urlsafe(24)
    with open(os.path.join(STATE["here"], "data", "remote_token.txt"), "w", encoding="utf-8") as f:
        f.write(tok)
    STATE["token"] = tok
    ip = STATE.get("ip")
    if ip:
        with open(os.path.join(STATE["here"], "data", "phone_link.txt"), "w", encoding="utf-8") as f:
            f.write(f"http://{ip}:{PORT}/?k={tok}\n")


def start(api, here):
    """Starts the phone server in a background thread (retries until Tailscale is up)."""
    STATE["here"] = here
    STATE["token"] = get_token(os.path.join(here, "data", "remote_token.txt"))
    listeners = api._emit.listeners

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):  # keep nova.log clean
            pass

        def _authed(self):
            for part in self.headers.get("Cookie", "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "nk" and hmac.compare_digest(v, STATE["token"]):
                    return True
            return False

        def _send(self, code, body=b"", ctype="text/plain; charset=utf-8", extra=()):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            k = parse_qs(u.query).get("k", [""])[0]
            if k and hmac.compare_digest(k, STATE["token"]):  # first visit from the link: set cookie, go to /
                return self._send(302, extra=[("Location", "/"), (
                    "Set-Cookie", f"nk={STATE['token']}; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000")])
            if not self._authed():
                return self._send(401, "Open the private link from your PC (data/phone_link.txt).")
            if u.path == "/events":
                return self._events()
            if u.path in ("/", "/index.html"):
                with open(os.path.join(here, "ui.html"), encoding="utf-8") as f:
                    html = f.read().replace("<head>", "<head>" + SHIM, 1)
                return self._send(200, html, "text/html; charset=utf-8")
            icon = {"/nova.png": "image/png", "/nova.ico": "image/x-icon"}.get(u.path)
            if icon:
                with open(os.path.join(here, u.path[1:]), "rb") as f:
                    return self._send(200, f.read(), icon)
            self._send(404, "not found")

        def _events(self):
            q = queue.Queue()
            listeners.add(q)
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                api._emit({"type": "status", "text": "Ready" if api._ready else "Loading…",
                           "ready": api._ready})
                while True:
                    try:
                        ev = q.get(timeout=15)
                        self.wfile.write(b"data: " + json.dumps(ev, ensure_ascii=False).encode("utf-8") + b"\n\n")
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
            except (OSError, ValueError):
                pass
            finally:
                listeners.discard(q)

        def do_POST(self):
            if not self._authed():
                return self._send(401, "no")
            name = self.path.removeprefix("/rpc/")
            fn = getattr(api, name, None)
            if (not self.path.startswith("/rpc/") or name.startswith("_") or name in BLOCKED
                    or not callable(fn)):
                return self._send(403, "not available from the phone")
            try:
                args = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"[]")
                if name == "send":  # whatever the page claims, requests from here are marked as coming from the phone
                    res = api.send(*args[:2], origin="phone")
                else:
                    res = fn(*args)
                if name == "info" and isinstance(res, dict):
                    res["voice"] = False  # the mic is the PC's, not the phone's
                self._send(200, json.dumps(res, ensure_ascii=False, default=str), "application/json")
            except Exception as e:  # noqa: BLE001
                log.exception("rpc %s", name)
                self._send(500, str(e))

    class Server(http.server.ThreadingHTTPServer):
        daemon_threads = True

    def run():
        while True:
            ip = tailscale_ip()
            if not ip:
                time.sleep(30)
                continue
            try:
                srv = Server((ip, PORT), H)
            except OSError as e:
                log.warning("phone server can't bind %s:%s: %s", ip, PORT, e)
                time.sleep(30)
                continue
            STATE["ip"] = ip
            with open(os.path.join(here, "data", "phone_link.txt"), "w", encoding="utf-8") as f:
                f.write(f"http://{ip}:{PORT}/?k={STATE['token']}\n")
            log.info("phone access on %s:%s", ip, PORT)
            srv.serve_forever()

    threading.Thread(target=run, daemon=True, name="remote").start()
