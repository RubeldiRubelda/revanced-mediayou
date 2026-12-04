import os
import hmac
import base64
import html
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PASSWORD = os.environ["PANEL_PASSWORD"]
if len(PASSWORD) < 16:
    raise SystemExit("Set PANEL_PASSWORD to at least 16 characters")
EXPECTED = "Basic " + base64.b64encode(("admin:" + PASSWORD).encode()).decode()
TARGETS = {
    "MediaYou proxy": os.environ["PROXY_URL"],
    "Cast bridge": os.environ["CAST_URL"],
}

def check(url):
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            return f"HTTP {response.status}"
    except urllib.error.HTTPError as exc:
        return f"HTTP {exc.code} (responding)"
    except (OSError, ValueError):
        return "Unreachable"

class Panel(BaseHTTPRequestHandler):
    def do_GET(self):
        if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), EXPECTED.encode()):
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="ReVanced"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path != "/":
            self.send_error(404)
            return
        cards = "".join(f"<article><h2>{html.escape(name)}</h2><p>{html.escape(check(url))}</p></article>" for name, url in TARGETS.items())
        body = ("""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ReVanced Control Center</title><style>body{background:#10151e;color:#eef2f7;font:16px system-ui;margin:40px auto;padding:0 20px;max-width:900px}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:16px}article{background:#1b2533;padding:22px;border-radius:12px}h2{font-size:18px;color:#93c5fd}small{color:#aab6c7}a{color:#93c5fd}</style><h1>ReVanced MediaYou</h1><p>Control Center · Development preview</p><main>""" + cards + """<article><h2>Weather</h2><p>Location management planned</p></article><article><h2>UPnP</h2><p>Playback controls planned</p></article></main><p><a href="/">Refresh status</a></p><small>HTTP reachability only. No configuration changes are made.</small></html>""").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

if __name__ == "__main__":
    ThreadingHTTPServer((os.getenv("PANEL_BIND", "127.0.0.1"), int(os.getenv("PANEL_PORT", "8092"))), Panel).serve_forever()
