import http.client
import os, socket, threading, time, subprocess, urllib.request, uuid, re, xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from xml.sax.saxutils import escape
from metadata import lookup, cover, original_cover, valid_art
original_art={}
UPNP='urn:schemas-upnp-org:metadata-1-0/upnp/'
DC='http://purl.org/dc/elements/1.1/'
ET.register_namespace('upnp',UPNP)
ET.register_namespace('dc',DC)
ET.register_namespace('', 'urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/')

def enriched(meta,duration):
    try:
        root=ET.fromstring(meta)
        item=next(n for n in root.iter() if local(n.tag)=='item')
        fields={local(n.tag):n.text or '' for n in item}
        art=fields.get('albumArtURI','')
        if valid_art(art):
            import hashlib
            ident=str(uuid.uuid5(uuid.NAMESPACE_URL,art))
            data=original_cover(art)
            for n in item:
                if local(n.tag)=='albumArtURI':
                    if data:
                        with lock:
                            original_art.clear(); original_art[ident]=data
                        n.text=BASE+'/cover/'+ident+'.jpg'
                    else: item.remove(n)
                    break
            return ET.tostring(root,encoding='unicode')
        if fields.get('artist'): return meta
        result=lookup(fields.get('title',''),duration,fields.get('artist') or fields.get('creator',''))
        for key in ('artist','album'):
            if result.get(key) and not fields.get(key): ET.SubElement(item,'{'+UPNP+'}'+key).text=result[key]
        release=result.get('release')
        if release and not fields.get('albumArtURI') and cover(release): ET.SubElement(item,'{'+UPNP+'}albumArtURI').text=BASE+'/cover/'+release+'.jpg'
        return ET.tostring(root,encoding='unicode') if result else meta
    except (ET.ParseError,StopIteration,ValueError): return meta
IP=os.environ["BRIDGE_IP"]; RADIO=os.environ["RADIO_IP"]; PHONE=os.environ["PHONE_IP"]; PORT=int(os.getenv("CAST_PORT","8091"))
BASE=f"http://{IP}:{PORT}"; UDN="uuid:"+str(uuid.uuid5(uuid.NAMESPACE_DNS,"revanced-cast-"+IP+":"+str(PORT))); DEVICE="urn:schemas-upnp-org:device:MediaRenderer:1"; SOAP="http://schemas.xmlsoap.org/soap/envelope/"
SERVICES=["AVTransport","RenderingControl","ConnectionManager"]; urn=lambda s:f"urn:schemas-upnp-org:service:{s}:1"
A={"AVTransport":{"SetAVTransportURI":("InstanceID CurrentURI CurrentURIMetaData",""),"Seek":("InstanceID Unit Target",""),"Play":("InstanceID Speed",""),"Stop":("InstanceID",""),"Pause":("InstanceID",""),"GetTransportInfo":("InstanceID","CurrentTransportState CurrentTransportStatus CurrentSpeed"),"GetPositionInfo":("InstanceID","Track TrackDuration TrackMetaData TrackURI RelTime AbsTime RelCount AbsCount"),"GetMediaInfo":("InstanceID","NrTracks MediaDuration CurrentURI CurrentURIMetaData NextURI NextURIMetaData PlayMedium RecordMedium WriteStatus"),"GetCurrentTransportActions":("InstanceID","Actions"),"GetTransportSettings":("InstanceID","PlayMode RecQualityMode")},"RenderingControl":{"GetVolume":("InstanceID Channel","CurrentVolume"),"SetVolume":("InstanceID Channel DesiredVolume",""),"GetMute":("InstanceID Channel","CurrentMute"),"SetMute":("InstanceID Channel DesiredMute","")},"ConnectionManager":{"GetProtocolInfo":("","Source Sink"),"GetCurrentConnectionIDs":("","ConnectionIDs"),"GetCurrentConnectionInfo":("ConnectionID","RcsID AVTransportID ProtocolInfo PeerConnectionManager PeerConnectionID Direction Status")}}
TYPES={"InstanceID":"ui4","Track":"ui4","NrTracks":"ui4","CurrentVolume":"ui2","DesiredVolume":"ui2","CurrentMute":"boolean","DesiredMute":"boolean","RelCount":"i4","AbsCount":"i4","ConnectionID":"i4","RcsID":"i4","AVTransportID":"i4","PeerConnectionID":"i4"}
state=dict(uri="",meta="",duration="00:00:00",status="STOPPED",start=0,generation=0,offset=0); lock=threading.RLock(); processes=set()
local=lambda tag:tag.split("}")[-1]
def envelope(s,a,values):
    fields="".join(f"<{k}>{escape(str(v))}</{k}>" for k,v in values.items())
    return f'<?xml version="1.0"?><s:Envelope xmlns:s="{SOAP}"><s:Body><u:{a} xmlns:u="{urn(s)}">{fields}</u:{a}></s:Body></s:Envelope>'.encode()
def radio(s,a,v):
    req=urllib.request.Request(f"http://{RADIO}:52525/{s}/Control",data=envelope(s,a,v),headers={"Content-Type":"text/xml; charset=utf-8","SOAPACTION":f'"{urn(s)}#{a}"'})
    with urllib.request.urlopen(req,timeout=8) as r: root=ET.fromstring(r.read())
    return {local(n.tag):n.text or "" for n in list(root.find(f"{{{SOAP}}}Body"))[0]}
def desc():
    services="".join(f"<service><serviceType>{urn(s)}</serviceType><serviceId>urn:upnp-org:serviceId:{s}</serviceId><SCPDURL>/{s}.xml</SCPDURL><controlURL>/{s}/Control</controlURL><eventSubURL>/{s}/Event</eventSubURL></service>" for s in SERVICES)
    return f'<root xmlns="urn:schemas-upnp-org:device-1-0"><specVersion><major>1</major><minor>0</minor></specVersion><device><deviceType>{DEVICE}</deviceType><friendlyName>ReVanced Control Center</friendlyName><manufacturer>ReVanced</manufacturer><modelName>MP3 Bridge</modelName><UDN>{UDN}</UDN><serviceList>{services}</serviceList></device></root>'.encode()
def scpd(s):
    actions=[]; names=set()
    for a,(ins,outs) in A[s].items():
        args=[]
        for direction,fields in [("in",ins),("out",outs)]:
            for n in fields.split():
                names.add(n); args.append(f"<argument><name>{n}</name><direction>{direction}</direction><relatedStateVariable>{n}</relatedStateVariable></argument>")
        actions.append(f'<action><name>{a}</name><argumentList>{"".join(args)}</argumentList></action>')
    variables="".join(f'<stateVariable sendEvents="no"><name>{n}</name><dataType>{TYPES.get(n,"string")}</dataType></stateVariable>' for n in sorted(names))
    return f'<scpd xmlns="urn:schemas-upnp-org:service-1-0"><specVersion><major>1</major><minor>0</minor></specVersion><actionList>{"".join(actions)}</actionList><serviceStateTable>{variables}</serviceStateTable></scpd>'.encode()
def fmt(seconds):
    seconds=max(0,int(seconds)); return f"{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}"
def pos():
    return state["offset"]+(time.monotonic()-state["start"] if state["status"]=="PLAYING" and state["start"] else 0)
def cancel():
    state["generation"]+=1
    for p in list(processes):
        if p.poll() is None: p.kill()
def allowed(uri):
    p=urlsplit(uri); return p.scheme=="http" and p.hostname==PHONE and p.port==57643 and not p.username and p.path.startswith("/media/")
def output_meta(meta,url):
    try:
        root=ET.fromstring(meta)
        for n in root.iter():
            if local(n.tag)=="res": n.text=url; n.set("protocolInfo","http-get:*:audio/mpeg:*"); n.attrib.pop("size",None)
        return ET.tostring(root,encoding="unicode")
    except ET.ParseError: return ""
def dispatch(s,a,v):
    if s=="ConnectionManager":
        return {"GetProtocolInfo":{"Source":"","Sink":"http-get:*:audio/webm:*,http-get:*:audio/mpeg:*,http-get:*:audio/mp4:*,http-get:*:audio/aac:*"},"GetCurrentConnectionIDs":{"ConnectionIDs":"0"},"GetCurrentConnectionInfo":{"RcsID":0,"AVTransportID":0,"ProtocolInfo":"http-get:*:audio/webm:*","PeerConnectionManager":"","PeerConnectionID":-1,"Direction":"Input","Status":"OK"}}[a]
    if s=="RenderingControl": return radio(s,a,v)
    with lock:
        if a=="SetAVTransportURI":
            uri=v.get("CurrentURI",""); meta=v.get("CurrentURIMetaData","")
            if uri and not allowed(uri): raise ValueError("URI not allowed")
            duration="00:00:00"
            try: duration=next((n.get("duration",duration) for n in ET.fromstring(meta).iter() if local(n.tag)=="res"),duration)
            except ET.ParseError: pass
            cancel(); state.update(uri=uri,meta=meta,duration=duration,status="STOPPED",start=0,offset=0); return {}
        if a=="Seek":
            if v.get("Unit") not in ("REL_TIME","ABS_TIME"): raise ValueError("Unsupported unit")
            h,m,sec=map(float,v["Target"].split(":")); active=state["status"]=="PLAYING"
            cancel(); state.update(offset=max(0,h*3600+m*60+sec),start=0,status="STOPPED" if active else state["status"])
            if not active: return {}
            a="Play"
        if a=="Play":
            if not state["uri"]: raise ValueError("No URI")
            cancel(); gen=state["generation"]; url=f"{BASE}/stream/{gen}.mp3"; rawmeta=state["meta"]; duration=state["duration"]; state.update(status="TRANSITIONING",start=0)
        elif a in ("Stop","Pause"):
            offset=pos() if a=="Pause" else 0; cancel(); gen=state["generation"]; state.update(status="PAUSED_PLAYBACK" if a=="Pause" else "STOPPED",offset=offset,start=0)
        elif a=="GetTransportInfo": return dict(CurrentTransportState=state["status"],CurrentTransportStatus="OK",CurrentSpeed="1")
        elif a=="GetPositionInfo": return dict(Track=int(bool(state["uri"])),TrackDuration=state["duration"],TrackMetaData=state["meta"],TrackURI=state["uri"],RelTime=fmt(pos()),AbsTime=fmt(pos()),RelCount=2147483647,AbsCount=2147483647)
        elif a=="GetMediaInfo": return dict(NrTracks=int(bool(state["uri"])),MediaDuration=state["duration"],CurrentURI=state["uri"],CurrentURIMetaData=state["meta"],NextURI="",NextURIMetaData="",PlayMedium="NETWORK",RecordMedium="NOT_IMPLEMENTED",WriteStatus="NOT_IMPLEMENTED")
        elif a=="GetCurrentTransportActions": return {"Actions":"Play,Stop,Pause,Seek"}
        elif a=="GetTransportSettings": return dict(PlayMode="NORMAL",RecQualityMode="NOT_IMPLEMENTED")
        else: raise ValueError("Unsupported action")
    try:
        if a=="Play":
            augmented=enriched(rawmeta,duration)
            with lock:
                if state["generation"]!=gen: return {}
                state["meta"]=augmented
            meta=output_meta(augmented,url)
            radio(s,"SetAVTransportURI",dict(InstanceID=0,CurrentURI=url,CurrentURIMetaData=meta)); radio(s,"Play",dict(InstanceID=0,Speed=1))
            with lock:
                if state["generation"]==gen: state.update(status="PLAYING",start=time.monotonic())
        else: radio(s,"Stop",dict(InstanceID=0))
    except Exception:
        with lock:
            if state["generation"]==gen: cancel(); state.update(status="STOPPED",start=0)
        raise
    return {}
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Media redirect rejected")

def media_request(uri, method="GET", headers=None):
    if not allowed(uri): raise ValueError("Media URL rejected")
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect()).open(
        urllib.request.Request(uri, method=method, headers=headers or {}), timeout=8)

class Handler(BaseHTTPRequestHandler):
    def input_range(self, head=False):
        if self.client_address[0] not in (IP,"127.0.0.1"): return self.send(403)
        with lock:
            gen=state["generation"]; uri=state["uri"]
            if self.path!=f"/input/{gen}" or not uri: return self.send(404)
        started=False
        try:
            with media_request(uri,"HEAD") as upstream:
                total=int(upstream.headers["Content-Length"])
                mime=upstream.headers.get("Content-Type","application/octet-stream")
            if not 0<total<=512*1024*1024: raise ValueError("Invalid media length")
            first,last=0,total-1
            requested=self.headers.get("Range")
            if requested:
                match=re.fullmatch(r"bytes=(\d+)-(\d*)",requested)
                suffix=re.fullmatch(r"bytes=-(\d+)",requested)
                if match:
                    first=int(match[1]); last=min(total-1,int(match[2])) if match[2] else total-1
                elif suffix:
                    first=max(0,total-int(suffix[1]))
                else:
                    first=total
                if first>=total or last<first:
                    self.send_response(416); self.send_header("Content-Range",f"bytes */{total}"); self.send_header("Content-Length","0"); self.end_headers(); return
            def block(offset):
                # Bound each request and avoid crossing binary MiB boundaries.
                count=min(last-offset+1,65536,1048576-offset%1048576)
                for attempt in range(6):
                    with lock:
                        if state["generation"]!=gen: raise ValueError("Superseded media")
                    end=offset+count-1
                    try:
                        with media_request(uri,headers={"Range":f"bytes={offset}-{end}","Accept-Encoding":"identity"}) as upstream:
                            if upstream.status!=206 or upstream.headers.get("Content-Range")!=f"bytes {offset}-{end}/{total}":
                                raise ValueError("Unexpected upstream range")
                            data=upstream.read(count+1)
                            if len(data)!=count: raise ValueError("Incomplete block")
                            if attempt: print(f"Range recovered {offset}-{end}",flush=True)
                            return data
                    except (OSError,ValueError,http.client.HTTPException) as exc:
                        print(f"Range {offset}-{end}/{total} attempt {attempt+1}: {type(exc).__name__} {getattr(exc,'code','')}",flush=True)
                        if attempt==5: raise
                        if count>4096: count=max(4096,count//2)
                        time.sleep(min(.25*(attempt+1),1))
            # Verify the first block before returning success to FFmpeg.
            data=b"" if head else block(first)
            self.send_response(206 if requested else 200)
            self.send_header("Content-Type",mime)
            self.send_header("Content-Length",str(last-first+1))
            self.send_header("Accept-Ranges","bytes")
            if requested: self.send_header("Content-Range",f"bytes {first}-{last}/{total}")
            self.end_headers(); started=True
            if head:return
            offset=first
            while True:
                self.wfile.write(data); offset+=len(data)
                if offset>last:break
                data=block(offset)
        except (OSError,ValueError,KeyError,TypeError,http.client.HTTPException) as e:
            print("Range adapter:",type(e).__name__,getattr(e,"code",""),flush=True)
            if not started:self.send(502)
    def do_HEAD(self):
        if self.path.startswith("/input/"): return self.input_range(True)
        self.send_response(404); self.end_headers()

    def log_message(self,*args): pass
    def send(self,code,data=b"",kind="text/xml"):
        self.send_response(code); self.send_header("Content-Type",kind); self.send_header("Content-Length",str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        if self.path.startswith("/input/"): return self.input_range()
        if self.client_address[0] not in (RADIO,PHONE,IP,"127.0.0.1"): return self.send(403)
        if self.path.startswith("/cover/"):
            with lock:
                target=BASE+self.path
                if target not in state["meta"]: return self.send(404)
            if not self.path.endswith(".jpg"): return self.send(404)
            with lock: data=original_art.get(self.path[7:-4])
            if not data: data=cover(self.path[7:-4])
            return self.send(200,data,"image/jpeg") if data else self.send(404)
        if self.path=="/root.xml": return self.send(200,desc())
        if self.path=="/health": return self.send(200,b"OK","text/plain")
        for s in SERVICES:
            if self.path==f"/{s}.xml": return self.send(200,scpd(s))
        if self.path.startswith("/stream/") and self.client_address[0]==RADIO:
            with lock:
                gen=state["generation"]; uri=state["uri"]; offset=state["offset"]
                if self.path!=f"/stream/{gen}.mp3" or not uri: return self.send(404)
                source=f"{BASE}/input/{gen}" if os.getenv("RANGE_ADAPTER","false").lower()=="true" else uri
                p=subprocess.Popen(["ffmpeg","-nostdin","-hide_banner","-loglevel","error","-rw_timeout","10000000","-ss",str(offset),"-i",source,"-vn","-c:a","libmp3lame","-b:a","128k","-ar","44100","-ac","2","-f","mp3","pipe:1"],stdout=subprocess.PIPE); processes.add(p)
            try:
                first=p.stdout.read(4096)
                if not first: return self.send(502)
                self.send_response(200); self.send_header("Content-Type","audio/mpeg"); self.send_header("Connection","close"); self.end_headers(); self.wfile.write(first)
                while True:
                    with lock:
                        if state["generation"]!=gen: break
                    chunk=p.stdout.read(4096)
                    if not chunk: break
                    self.wfile.write(chunk)
            except OSError: pass
            finally:
                if p.poll() is None: p.kill()
                p.wait(); p.stdout.close()
                with lock:
                    processes.discard(p)
                    if state["generation"]==gen: state.update(status="STOPPED",start=0)
            return
        self.send(404)
    def do_POST(self):
        if self.client_address[0] not in (PHONE,IP,"127.0.0.1"): return self.send(403)
        try:
            s=self.path.split("/")[1]; length=int(self.headers.get("Content-Length","0"))
            if not 0<length<=131072: raise ValueError("Bad size")
            node=list(ET.fromstring(self.rfile.read(length)).find(f"{{{SOAP}}}Body"))[0]; a=local(node.tag)
            if a not in A[s]: raise ValueError("Unsupported action")
            self.send(200,envelope(s,a+"Response",dispatch(s,a,{local(n.tag):n.text or "" for n in node})))
        except Exception as e:
            print("SOAP error",type(e).__name__,flush=True); self.send(500,f'<s:Envelope xmlns:s="{SOAP}"><s:Body><s:Fault><faultcode>s:Client</faultcode><faultstring>UPnPError</faultstring><detail><UPnPError xmlns="urn:schemas-upnp-org:control-1-0"><errorCode>501</errorCode><errorDescription>Action Failed</errorDescription></UPnPError></detail></s:Fault></s:Body></s:Envelope>'.encode())
    def do_SUBSCRIBE(self): self.send(412)
    def do_UNSUBSCRIBE(self): self.send(412)
def ssdp():
    group="239.255.255.250"; sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM,socket.IPPROTO_UDP); sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1); sock.bind(("",1900)); sock.setsockopt(socket.IPPROTO_IP,socket.IP_ADD_MEMBERSHIP,socket.inet_aton(group)+socket.inet_aton(IP)); sock.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_IF,socket.inet_aton(IP)); sock.settimeout(1)
    targets=["upnp:rootdevice",UDN,DEVICE]+[urn(s) for s in SERVICES]
    def usn(t): return UDN if t==UDN else UDN+"::"+t
    last=0
    while True:
        if time.monotonic()-last>60:
            last=time.monotonic()
            for t in targets:
                msg=f"NOTIFY * HTTP/1.1\r\nHOST: {group}:1900\r\nCACHE-CONTROL: max-age=180\r\nLOCATION: {BASE}/root.xml\r\nNT: {t}\r\nNTS: ssdp:alive\r\nSERVER: Linux UPnP/1.0 ReVanced/0.2\r\nUSN: {usn(t)}\r\n\r\n"; sock.sendto(msg.encode(),(group,1900))
        try: data,addr=sock.recvfrom(65535)
        except socket.timeout: continue
        if addr[0]!=PHONE or not data.upper().startswith(b"M-SEARCH"): continue
        headers=dict((k.strip().lower(),v.strip()) for k,v in (line.split(":",1) for line in data.decode(errors="replace").splitlines()[1:] if ":" in line)); st=headers.get("st","")
        for t in targets if st=="ssdp:all" else [x for x in targets if x==st]:
            msg=f"HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=180\r\nEXT:\r\nLOCATION: {BASE}/root.xml\r\nSERVER: Linux UPnP/1.0 ReVanced/0.2\r\nST: {t}\r\nUSN: {usn(t)}\r\n\r\n"; sock.sendto(msg.encode(),addr)
if __name__=="__main__":
    server=ThreadingHTTPServer((IP,PORT),Handler); threading.Thread(target=ssdp,daemon=True).start(); print("Cast Bridge",BASE,flush=True); server.serve_forever()
