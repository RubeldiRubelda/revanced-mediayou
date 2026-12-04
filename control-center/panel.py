import os
import hmac
import base64
import html
import json
import secrets
import time
import socket
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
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

def cast(action, args=None, service="AVTransport", timeout=20, physical=False):
    soap="http://schemas.xmlsoap.org/soap/envelope/"
    urn=f"urn:schemas-upnp-org:service:{service}:1"
    fields="".join(f"<{k}>{escape(str(v))}</{k}>" for k,v in dict(InstanceID=0, **(args or {})).items())
    body=f'<s:Envelope xmlns:s="{soap}"><s:Body><u:{action} xmlns:u="{urn}">{fields}</u:{action}></s:Body></s:Envelope>'
    host=os.environ["RADIO_IP"]+":52525" if physical else os.environ["BRIDGE_IP"]+":"+os.environ.get("CAST_PORT","8093")
    url=f"http://{host}/{service}/Control"
    req=urllib.request.Request(url,data=body.encode(),headers={"Content-Type":"text/xml","SOAPACTION":f'"{urn}#{action}"'})
    with urllib.request.urlopen(req,timeout=timeout) as response:
        root=ET.fromstring(response.read())
    return {n.tag.split("}")[-1]:n.text or "" for n in list(root.find(f"{{{soap}}}Body"))[0]}

def playback(physical=False):
    result={"state":"Unavailable","title":"","artist":"","album":"","position":"00:00:00","duration":"00:00:00","volume":None,"input_format":"","source":"","has_uri":False,"cover":""}
    def query(action,args=None,service="AVTransport"):
        try: return cast(action,args,service,timeout=2,physical=physical)
        except (OSError,ValueError,ET.ParseError,KeyError,IndexError,TypeError,AttributeError): return {}
    result["state"]=query("GetTransportInfo").get("CurrentTransportState","Unavailable")
    info=query("GetPositionInfo")
    media=query("GetMediaInfo") if physical else {}
    result.update(position=info.get("RelTime") or "00:00:00",duration=info.get("TrackDuration") or media.get("MediaDuration") or "00:00:00")
    uri=info.get("TrackURI") or media.get("CurrentURI") or ""
    try:
        parsed=urlsplit(uri)
        if parsed.hostname:
            result["source"]=parsed.hostname+(":"+str(parsed.port) if parsed.port else "")
            result["has_uri"]=True
    except ValueError: pass
    for meta in (info.get("TrackMetaData"),media.get("CurrentURIMetaData")):
        if not meta: continue
        try:
            for n in ET.fromstring(meta).iter():
                tag=n.tag.split("}")[-1]
                if tag in ("title","artist","album") and n.text and not result[tag]: result[tag]=n.text
                if tag=="albumArtURI" and n.text:
                    base=f'http://{os.environ["BRIDGE_IP"]}:{os.environ.get("CAST_PORT","8093")}/cover/'
                    if n.text.startswith(base): result["cover"]=n.text[len(base):]
                if tag=="res":
                    fields=n.get("protocolInfo","").split(":")
                    if len(fields)>=3 and not result["input_format"]: result["input_format"]=fields[2]
        except ET.ParseError: pass
    if physical:
        try: result["volume"]=int(query("GetVolume",{"Channel":"Master"},"RenderingControl")["CurrentVolume"])
        except (ValueError,KeyError,TypeError): pass
    return result

def radio_reachable():
    try:
        with socket.create_connection((os.environ["RADIO_IP"],52525),timeout=2): return "UPnP port reachable"
    except OSError: return "UPnP port unreachable"

def dashboard():
    with ThreadPoolExecutor(max_workers=5) as pool:
        p=pool.submit(playback,True)
        virtual=pool.submit(playback,False)
        r=pool.submit(radio_reachable)
        proxy=pool.submit(check,TARGETS["MediaYou proxy"])
        bridge=pool.submit(check,TARGETS["Cast bridge"])
        return {"playback":p.result(),"virtual":virtual.result(),"radio":r.result(),"proxy":proxy.result(),"bridge":bridge.result(),"updated":time.strftime("%H:%M:%S")}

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
        if self.path.startswith("/cover/"):
            import re
            if not re.fullmatch(r"/cover/[0-9a-f-]{36}\.jpg",self.path): return self.send_error(404)
            url=f'http://{os.environ["BRIDGE_IP"]}:{os.environ.get("CAST_PORT","8093")}'+self.path
            try:
                with urllib.request.urlopen(url,timeout=5) as response: data=response.read(1000001)
                if len(data)>1000000 or not data.startswith(bytes.fromhex("ffd8ff")): return self.send_error(404)
                self.send_response(200); self.send_header("Content-Type","image/jpeg"); self.send_header("Content-Length",str(len(data))); self.send_header("Cache-Control","private, max-age=300"); self.end_headers(); self.wfile.write(data); return
            except OSError: return self.send_error(404)
        if self.path == "/api/status":
            body=json.dumps(dashboard()).encode()
            self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Cache-Control","no-store"); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body); return
        if self.path != "/":
            self.send_error(404)
            return
        cards = '<article><h2>MediaYou proxy</h2><p id="proxy">Loading…</p><small>403 is expected for non-radio clients.</small></article><article><h2>Cast bridge</h2><p id="bridge">Loading…</p><small>HTTP health endpoint</small></article>'
        devices = '<article class="wide"><h2>Devices &amp; network</h2><dl>'+''.join(f'<dt>{html.escape(k)}</dt><dd>{html.escape(v)}</dd>' for k,v in [("Server",os.environ["BRIDGE_IP"]),("Soundmaster",os.environ["RADIO_IP"]+":52525"),("Metrolist controller (configured)",os.environ["PHONE_IP"]+":57643"),("Proxy port",os.environ.get("HTTP_PORT","8088")),("Cast port",os.environ.get("CAST_PORT","8093")),("Panel port",os.environ.get("PANEL_PORT","8092"))])+'</dl><p id="radio">Checking radio…</p></article>'
        rows = "".join("<p>"+html.escape(str(c["id"])+" · "+c["name"]+" · "+str(c["latitude"])+", "+str(c["longitude"])+" · template "+str(c["template_id"]))+f'<form method="post" action="/weather/delete"><input type="hidden" name="csrf" value="{CSRF}"><input type="hidden" name="id" value="{c["id"]}"><button>Delete</button></form></p>' for c in locations())
        weather = f'<article><h2>Weather locations</h2>{rows}<form method="post" action="/weather/save"><input type="hidden" name="csrf" value="{CSRF}"><label>Custom ID <input name="id" type="number" min="30000" max="65535" value="30000" required></label><label>Name <input name="name" required></label><label>Latitude <input name="latitude" type="number" step="any" required></label><label>Longitude <input name="longitude" type="number" step="any" required></label><label>Swiss template ID <input name="template_id" type="number" value="2866" required></label><label>Timezone <input name="timezone" value="Europe/Zurich" required></label><button>Save / replace ID</button></form></article>'
        controls=f'<article class="wide"><h2>Now playing · physical radio</h2><p id="state">Loading…</p><img id="cover" data-bridge="{html.escape(os.environ['BRIDGE_IP']+':'+os.environ.get('CAST_PORT','8093'),quote=True)}" alt="Album cover" hidden style="width:140px;border-radius:12px"><h3 id="title">—</h3><p id="artist"></p><progress id="progress" value="0" max="1"></progress><p id="position">—</p><p id="formats"></p><p id="source"></p><p id="virtual"></p><small>Playback controls below target the integrated cast bridge, not other players.</small><p id="current-volume"></p><form method="post" action="/cast"><input type="hidden" name="csrf" value="{CSRF}"><button name="action" value="Play">Play</button> <button name="action" value="Pause">Pause</button> <button name="action" value="Stop">Stop</button><label>Volume <input name="volume" type="number" min="0" max="100" value="20"></label><button name="action" value="Volume">Set volume</button><label>Seek to seconds <input name="seconds" type="number" min="0" value="0"></label><button name="action" value="Seek">Seek</button></form></article>'
        body = ("""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ReVanced Control Center</title><style>body{background:#10151e;color:#eef2f7;font:16px system-ui;margin:40px auto;padding:0 20px;max-width:900px}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:16px;align-items:start}article{background:#1b2533;padding:22px;border-radius:12px} .wide{grid-column:1/-1}dl{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}dd{margin:0;overflow-wrap:anywhere}dt{color:#aab6c7}progress{width:100%;accent-color:#93c5fd}h3{font-size:25px;margin:12px 0}h2{font-size:18px;color:#93c5fd}small{color:#aab6c7}label{display:block;margin:10px 0}input{display:block;width:90%;padding:7px;background:#10151e;color:white;border:1px solid #536078}button{padding:8px;background:#93c5fd;border:0;border-radius:5px}a{color:#93c5fd}</style><h1>ReVanced MediaYou</h1><p>Control Center · Integrated development preview</p><main>""" + cards + controls + devices + weather + """</main><p><a href="/">Refresh status</a></p><small>Last update: <span id="updated">—</span>. Weather changes apply to the integrated proxy.</small><script>
const put=(id,value)=>document.getElementById(id).textContent=value;
const sec=t=>String(t||"0").split(":").reduce((a,b)=>a*60+(Number(b)||0),0);
async function refresh(){
try{
const res=await fetch("/api/status",{cache:"no-store"});
if(!res.ok)throw Error("HTTP "+res.status);
const d=await res.json(),p=d.playback;
put("proxy",d.proxy);put("bridge",d.bridge);put("radio",d.radio);put("state",p.state);
put("title",p.title||"No track metadata");const same=p.title&&p.title===d.virtual.title&&p.source===document.getElementById("cover").dataset.bridge;put("artist",[p.artist||(same?d.virtual.artist:""),p.album||(same?d.virtual.album:"")].filter(Boolean).join(" · "));const art=document.getElementById("cover"),id=p.cover||(same?d.virtual.cover:"");if(id){const src="/cover/"+id;if(art.getAttribute("src")!==src)art.src=src;art.hidden=false;}else{art.hidden=true;art.removeAttribute("src");}
const bar=document.getElementById("progress");bar.max=Math.max(1,sec(p.duration));bar.value=Math.min(bar.max,sec(p.position));
put("position",p.position+" / "+p.duration);put("formats","Radio format: "+(p.input_format||"Not reported"));put("source","Stream host: "+(p.source||"Not reported"));put("virtual","Integrated bridge: "+d.virtual.state+" · "+(d.virtual.title||"No track metadata")+(d.virtual.input_format?" · "+d.virtual.input_format:""));
put("current-volume","Radio volume: "+(p.volume===null?"Unavailable":p.volume+"%"));put("updated",d.updated);
}catch(e){put("updated","Refresh failed");}finally{setTimeout(refresh,5000);}
}
refresh();
</script></html>""").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

if __name__ == "__main__":
    ThreadingHTTPServer((os.getenv("PANEL_BIND", "127.0.0.1"), int(os.getenv("PANEL_PORT", "8092"))), Panel).serve_forever()
