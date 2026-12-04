import os
import hmac
import base64
import html
import json
import secrets
from pathlib import Path
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo
from threading import RLock
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape
CONFIG = Path('/config/weather.json')
LOCK = RLock()
CSRF = secrets.token_urlsafe(32)

def locations():
    try: return json.loads(CONFIG.read_text())
    except FileNotFoundError: return []

def save(cities):
    tmp = CONFIG.with_suffix('.tmp')
    tmp.write_text(json.dumps(cities, ensure_ascii=False, indent=2))
    tmp.replace(CONFIG)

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

def cast(action, args=None, service="AVTransport"):
    soap="http://schemas.xmlsoap.org/soap/envelope/"
    urn=f"urn:schemas-upnp-org:service:{service}:1"
    fields="".join(f"<{k}>{escape(str(v))}</{k}>" for k,v in dict(InstanceID=0, **(args or {})).items())
    body=f'<s:Envelope xmlns:s="{soap}"><s:Body><u:{action} xmlns:u="{urn}">{fields}</u:{action}></s:Body></s:Envelope>'
    url=f'http://{os.environ["BRIDGE_IP"]}:{os.environ.get("CAST_PORT","8093")}/{service}/Control'
    req=urllib.request.Request(url,data=body.encode(),headers={"Content-Type":"text/xml","SOAPACTION":f'"{urn}#{action}"'})
    with urllib.request.urlopen(req,timeout=20) as response:
        root=ET.fromstring(response.read())
    return {n.tag.split("}")[-1]:n.text or "" for n in list(root.find(f"{{{soap}}}Body"))[0]}

class Panel(BaseHTTPRequestHandler):
    def authorized(self):
        return hmac.compare_digest(self.headers.get("Authorization", "").encode(), EXPECTED.encode())
    def do_POST(self):
        if not self.authorized():
            self.send_error(401); return
        try:
            length=int(self.headers.get("Content-Length","0"))
            if not 0<length<8192: raise ValueError()
            f={k:v[0] for k,v in parse_qs(self.rfile.read(length).decode()).items()}
            if not hmac.compare_digest(f.get("csrf",""), CSRF): self.send_error(403); return
            if self.path=="/cast":
                a=f["action"]
                if a in ("Play","Pause","Stop"): cast(a,{"Speed":1} if a=="Play" else {})
                elif a=="Volume":
                    volume=int(f["volume"])
                    if not 0<=volume<=100: raise ValueError()
                    cast("SetVolume",{"Channel":"Master","DesiredVolume":volume},"RenderingControl")
                elif a=="Seek":
                    seconds=int(f["seconds"])
                    if not 0<=seconds<=86400: raise ValueError()
                    cast("Seek",{"Unit":"REL_TIME","Target":f"{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}"})
                else: raise ValueError()
                self.send_response(303); self.send_header("Location","/"); self.send_header("Content-Length","0"); self.end_headers(); return
            ident=int(f["id"])
            if not 30000<=ident<=65535: raise ValueError()
            with LOCK:
                cities=[c for c in locations() if c["id"]!=ident]
                if self.path=="/weather/save":
                    name=f["name"].strip()
                    lat=float(f["latitude"]); lon=float(f["longitude"]); template=int(f["template_id"]); tz=f["timezone"]
                    if not name or len(name.encode("utf-16-le"))>64 or any(x in name for x in ",\r\n") or not -90<=lat<=90 or not -180<=lon<=180 or not 1<=template<30000: raise ValueError()
                    ZoneInfo(tz)
                    cities.append(dict(id=ident,name=name,latitude=lat,longitude=lon,template_id=template,timezone=tz))
                elif self.path!="/weather/delete": self.send_error(404); return
                save(cities)
            self.send_response(303); self.send_header("Location","/"); self.send_header("Content-Length","0"); self.end_headers()
        except (ValueError, KeyError, OSError): self.send_error(400,"Invalid configuration or config directory not writable")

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
        rows = "".join("<p>"+html.escape(str(c["id"])+" · "+c["name"]+" · "+str(c["latitude"])+", "+str(c["longitude"])+" · template "+str(c["template_id"]))+f'<form method="post" action="/weather/delete"><input type="hidden" name="csrf" value="{CSRF}"><input type="hidden" name="id" value="{c["id"]}"><button>Delete</button></form></p>' for c in locations())
        weather = f'<article><h2>Weather locations</h2>{rows}<form method="post" action="/weather/save"><input type="hidden" name="csrf" value="{CSRF}"><label>Custom ID <input name="id" type="number" min="30000" max="65535" value="30000" required></label><label>Name <input name="name" required></label><label>Latitude <input name="latitude" type="number" step="any" required></label><label>Longitude <input name="longitude" type="number" step="any" required></label><label>Swiss template ID <input name="template_id" type="number" value="2866" required></label><label>Timezone <input name="timezone" value="Europe/Zurich" required></label><button>Save / replace ID</button></form></article>'
        try:
            status=cast("GetTransportInfo").get("CurrentTransportState","Unknown")
            info=cast("GetPositionInfo")
            title=""
            if info.get("TrackMetaData"):
                title=next((n.text or "" for n in ET.fromstring(info["TrackMetaData"]).iter() if n.tag.split("}")[-1]=="title"),"")
            status=html.escape(status+" · "+title+" · "+info.get("RelTime",""))
        except (OSError,ValueError,ET.ParseError,KeyError): status="Unavailable"
        controls=f'<article><h2>UPnP playback</h2><p>{status}</p><form method="post" action="/cast"><input type="hidden" name="csrf" value="{CSRF}"><button name="action" value="Play">Play</button> <button name="action" value="Pause">Pause</button> <button name="action" value="Stop">Stop</button><label>Volume <input name="volume" type="number" min="0" max="100" value="20"></label><button name="action" value="Volume">Set volume</button><label>Seek to seconds <input name="seconds" type="number" min="0" value="0"></label><button name="action" value="Seek">Seek</button></form></article>'
        body = ("""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ReVanced Control Center</title><style>body{background:#10151e;color:#eef2f7;font:16px system-ui;margin:40px auto;padding:0 20px;max-width:900px}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:16px}article{background:#1b2533;padding:22px;border-radius:12px}h2{font-size:18px;color:#93c5fd}small{color:#aab6c7}label{display:block;margin:10px 0}input{display:block;width:90%;padding:7px;background:#10151e;color:white;border:1px solid #536078}button{padding:8px;background:#93c5fd;border:0;border-radius:5px}a{color:#93c5fd}</style><h1>ReVanced MediaYou</h1><p>Control Center · Integrated development preview</p><main>""" + cards + weather + """""" + controls + """</main><p><a href="/">Refresh status</a></p><small>HTTP reachability only. Weather changes apply to the integrated proxy.</small></html>""").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

if __name__ == "__main__":
    ThreadingHTTPServer((os.getenv("PANEL_BIND", "127.0.0.1"), int(os.getenv("PANEL_PORT", "8092"))), Panel).serve_forever()
