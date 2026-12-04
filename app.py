import http.client
import ipaddress
import json
import os
import struct
import time
import uuid
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs, urlencode
from urllib.request import urlopen, Request

HOSTS = {"file.mediayou.net", "data2.mediayou.net", "data2.27401008.net",
         "b1.mediayou.net", "www.27401008.net"}
SKIP = {"connection", "transfer-encoding", "content-length", "keep-alive",
        "proxy-connection", "upgrade", "trailer", "te", "proxy-authorization",
        "proxy-authenticate"}
LIMIT = 16 * 1024 * 1024
RADIO_IP = str(ipaddress.IPv4Address(os.environ["RADIO_IP"]))
WEATHER = os.getenv("WEATHER_ENABLED", "true").lower() == "true"
RECORD = os.getenv("RECORD_ENABLED", "false").lower() == "true"
DATA = Path("/data/recordings")
CACHE = {}
CONFIG = Path("/config/weather.json")

def locations():
    try:
        return json.loads(CONFIG.read_text())
    except FileNotFoundError:
        return []

os.umask(0o077)

def resolve(host):
    url = "https://cloudflare-dns.com/dns-query?" + urlencode({"name": host, "type": "A"})
    with urlopen(Request(url, headers={"Accept": "application/dns-json"}), timeout=8) as r:
        data = json.load(r)
    for entry in data.get("Answer", []):
        if entry.get("type") == 1:
            ip = ipaddress.ip_address(entry["data"])
            if ip.is_global:
                return str(ip)
    raise ValueError("No public upstream IPv4")

def live(city):
    now = time.monotonic()
    key = (city["latitude"], city["longitude"], city["timezone"])
    cached = CACHE.get(key, {})
    if cached.get("until", 0) > now:
        return cached["data"]
    q = {"latitude": city["latitude"], "longitude": city["longitude"],
         "current": "temperature_2m,apparent_temperature,relative_humidity_2m",
         "daily": "temperature_2m_max,temperature_2m_min",
         "timezone": city["timezone"], "forecast_days": 5}
    with urlopen("https://api.open-meteo.com/v1/forecast?" + urlencode(q), timeout=8) as r:
        data = json.load(r)
    CACHE[key] = dict(data=data, until=now+600)
    return data

def temp(x):
    return struct.pack("b", max(-128, min(127, round(float(x)))))[0]

def encode(body, data, city):
    if len(body) != 353 or int.from_bytes(body[:2], "little") != city["template_id"]:
        raise ValueError("Unexpected template")
    b = bytearray(body)
    struct.pack_into("<H", b, 0, city["id"])
    name = city["name"].encode("utf-16-le")
    b[2] = len(name)
    b[3:67] = name.ljust(64, b"\0")
    c, d = data["current"], data["daily"]
    b[68] = temp(c["temperature_2m"])
    b[69] = temp(c["apparent_temperature"])
    b[70] = max(0, min(100, round(c["relative_humidity_2m"])))
    for i in range(5):
        o = 76 + i * 49
        b[o+4] = temp(d["temperature_2m_max"][i])
        b[o+5] = temp(d["temperature_2m_min"][i])
    return bytes(b)

def citylist(body):
    try:
        lines = body.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        return body
    if not {"2866,Lucerne", "2851,Zurich", "2869,Bern"}.issubset(lines):
        return body
    for city in locations():
        if not any(x.startswith(str(city["id"])+",") for x in lines):
            lines.append(f'{city["id"]},{city["name"]}')
    lines.sort(key=lambda x: x.split(",", 1)[-1].casefold())
    return ("\n".join(lines) + "\n").encode()

class Proxy(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        host = self.headers.get("Host", "").lower().split(":")[0]
        if self.client_address[0] != RADIO_IP or host not in HOSTS:
            self.send_error(403)
            return
        if not self.path.startswith("/") or self.path.startswith("//"):
            self.send_error(400)
            return
        u = urlsplit(self.path)
        q = parse_qs(u.query)
        eb = WEATHER and host == "file.mediayou.net" and u.path == "/cgi-bin/GetWorldWeather" 
        city = next((c for c in locations() if q.get("widx_m") == [str(c["id"])]), None) if eb else None
        eb = city is not None
        path = self.path
        if eb:
            q["widx_m"] = [str(city["template_id"])]
            path = u.path + "?" + urlencode(q, doseq=True)
        conn = None
        started = False
        try:
            conn = http.client.HTTPConnection(resolve(host), 80, timeout=20)
            headers = {k: v for k, v in self.headers.items()
                       if k.lower() not in SKIP | {"host", "accept-encoding"}}
            headers["Host"] = host
            headers["Accept-Encoding"] = "identity"
            conn.request("GET", path, headers=headers)
            r = conn.getresponse()
            body = r.read(LIMIT + 1)
            if len(body) > LIMIT:
                raise ValueError("Response too large")
            original = body
            if RECORD:
                DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
                name = str(uuid.uuid4())
                (DATA / (name + ".body")).write_bytes(body)
                (DATA / (name + ".json")).write_text(json.dumps(
                    {"host": host, "path": u.path, "status": r.status, "time": time.time()}))
            identity = r.getheader("Content-Encoding", "identity").lower() == "identity"
            if eb and (r.status != 200 or not identity):
                raise ValueError("Weather upstream unavailable")
            if WEATHER and host == "file.mediayou.net" and r.status == 200 and identity:
                body = encode(body, live(city), city) if eb else citylist(body)
            started = True
            self.send_response_only(r.status, r.reason)
            for k, v in r.getheaders():
                if k.lower() not in SKIP and not (body != original and k.lower() in
                    {"etag", "last-modified", "content-md5", "digest"}):
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            print(f"{host} {u.path} {r.status} {len(body)} B", flush=True)
        except Exception as exc:
            print(f"{host} {u.path} ERROR {type(exc).__name__}", flush=True)
            if not started:
                self.send_error(502, "Upstream error")
        finally:
            if conn:
                conn.close()

if __name__ == "__main__":
    print("RadioRescue Docker – experimental weather engine", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8080), Proxy).serve_forever()
