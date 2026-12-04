"""Experimental LAN Cast receiver for Metrolist, forwarding to the existing renderer."""
import os, ssl, socket, socketserver, struct, json, time, uuid, math, threading
import urllib.request
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit
from zeroconf import Zeroconf, ServiceInfo, IPVersion

IP=os.environ["BRIDGE_IP"]
PHONE=os.environ["PHONE_IP"]
PORT=int(os.getenv("GOOGLE_CAST_PORT","8009"))
BASE=f"http://{IP}:{os.getenv('CAST_PORT','8093')}"
PREFIX="urn:x-cast:com.google.cast."
RECEIVER=PREFIX+"receiver"; MEDIA=PREFIX+"media"; HEART=PREFIX+"tp.heartbeat"; CONNECTION=PREFIX+"tp.connection"
APP="CC1AD845"; TRANSPORT="revanced-media"; SESSION=str(uuid.uuid4())
SOAP="http://schemas.xmlsoap.org/soap/envelope/"
LIMIT=512*1024
lock=threading.Lock()

def varint(n):
    out=bytearray()
    while n>127:
        out.append((n&127)|128); n>>=7
    out.append(n); return bytes(out)

def readvar(data,i):
    n=0
    for shift in range(0,64,7):
        if i>=len(data): raise ValueError("truncated varint")
        c=data[i]; i+=1; n|=(c&127)<<shift
        if c<128:return n,i
    raise ValueError("bad varint")

def encode(src,dst,ns,payload):
    def field(n,v):
        v=v.encode();return varint(n*8+2)+varint(len(v))+v
    return b"\x08\x00"+field(2,src)+field(3,dst)+field(4,ns)+b"\x28\x00"+field(6,json.dumps(payload,ensure_ascii=False))

def decode(data):
    i=0; fields={}
    while i<len(data):
        tag,i=readvar(data,i)
        if tag&7==0: _,i=readvar(data,i)
        elif tag&7==2:
            size,i=readvar(data,i)
            if size>len(data)-i:raise ValueError("bad field")
            fields[tag>>3]=data[i:i+size];i+=size
        else:raise ValueError("bad wire type")
    return fields[2].decode(),fields[3].decode(),fields[4].decode(),json.loads(fields[6])

def readexact(s,n):
    out=bytearray()
    while len(out)<n:
        chunk=s.recv(n-len(out))
        if not chunk:raise EOFError()
        out.extend(chunk)
    return bytes(out)

def soap(action, args=None, service="AVTransport"):
    urn="urn:schemas-upnp-org:service:"+service+":1"
    root=ET.Element("{"+SOAP+"}Envelope"); body=ET.SubElement(root,"{"+SOAP+"}Body"); node=ET.SubElement(body,"{"+urn+"}"+action)
    for k,v in dict(InstanceID=0,**(args or {})).items():ET.SubElement(node,k).text=str(v)
    req=urllib.request.Request(BASE+"/"+service+"/Control",data=ET.tostring(root),headers={"Content-Type":"text/xml","SOAPACTION":'"'+urn+"#"+action+'"'})
    with urllib.request.urlopen(req,timeout=5) as res: result=ET.fromstring(res.read(262144))
    return {n.tag.split("}")[-1]:n.text or "" for n in list(result.find("{"+SOAP+"}Body"))[0]}

def seconds(t):
    try:
        h,m,s=map(float,t.split(":"));return max(0,h*3600+m*60+s)
    except (ValueError,AttributeError):return 0

def fmt(n):
    n=int(max(0,n));return f"{n//3600:02}:{n//60%60:02}:{n%60:02}"

def numeric(n,maxval=86400):
    n=float(n)
    if not math.isfinite(n) or not 0<=n<=maxval:raise ValueError("bad number")
    return n

def didl(media):
    uri=media["contentId"]; p=urlsplit(uri)
    if p.scheme!="http" or p.hostname!=PHONE or p.port!=57643 or p.username or not p.path.startswith("/media/"):raise ValueError("media URL rejected")
    mime=media.get("contentType","audio/webm")
    if mime not in ("audio/webm","audio/mpeg","audio/mp4","audio/aac"):raise ValueError("unsupported type")
    ns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/"; dc="http://purl.org/dc/elements/1.1/"; up="urn:schemas-upnp-org:metadata-1-0/upnp/"
    ET.register_namespace("",ns);ET.register_namespace("dc",dc);ET.register_namespace("upnp",up)
    root=ET.Element("{"+ns+"}DIDL-Lite"); item=ET.SubElement(root,"{"+ns+"}item",id="0",parentID="0",restricted="1")
    meta=media.get("metadata") or {}
    for key,tag in (("title","{"+dc+"}title"),("artist","{"+up+"}artist"),("albumName","{"+up+"}album")):
        if isinstance(meta.get(key),str):ET.SubElement(item,tag).text=meta[key][:1000]
    ET.SubElement(item,"{"+up+"}class").text="object.item.audioItem.musicTrack"
    images=meta.get("images") or []
    if images and isinstance(images[0],dict):
        art=images[0].get("url",""); u=urlsplit(art)
        if u.scheme=="https" and u.hostname in ("i.ytimg.com","lh3.googleusercontent.com","lh3.google.com") and not u.username and u.port in (None,443):
            ET.SubElement(item,"{"+up+"}albumArtURI").text=art
    ET.SubElement(item,"{"+ns+"}res",protocolInfo="http-get:*:"+mime+":*",duration=fmt(numeric(media.get("duration",0)))).text=uri
    return uri,ET.tostring(root,encoding="unicode")

class Session(socketserver.BaseRequestHandler):
    def handle(self):
        if not lock.acquire(False):return
        self.launched=False;self.media=None;self.media_id=0;self.volume=.2;self.muted=False;self.last_position=0;self.was_playing=False
        try:
            self.request.settimeout(45)
            while True:
                size=struct.unpack(">I",readexact(self.request,4))[0]
                if not 0<size<=LIMIT:raise ValueError("frame too big")
                src,dst,ns,p=decode(readexact(self.request,size))
                if not isinstance(p,dict):continue
                try:self.command(src,dst,ns,p)
                except (OSError,ValueError,KeyError,TypeError,ET.ParseError) as e:
                    print("Cast command failed:",p.get("type"),type(e).__name__,flush=True)
                    self.send(src,dst,ns,{"type":"LOAD_FAILED" if p.get("type")=="LOAD" else "INVALID_REQUEST","requestId":p.get("requestId",0)})
        except (OSError,EOFError,ValueError,KeyError,TypeError):pass
        finally:
            if self.media:
                try:soap("Stop")
                except Exception:pass
            lock.release()
    def send(self,dst,src,ns,p):
        data=encode(src,dst,ns,p);self.request.sendall(struct.pack(">I",len(data))+data)
    def receiver_status(self,rid):
        try:self.volume=int(soap("GetVolume",{"Channel":"Master"},"RenderingControl")["CurrentVolume"])/100
        except Exception:pass
        apps=[dict(appId=APP,displayName="ReVanced MediaYou",sessionId=SESSION,transportId=TRANSPORT,namespaces=[{"name":MEDIA}],statusText="Ready")] if self.launched else []
        return dict(type="RECEIVER_STATUS",requestId=rid,status=dict(applications=apps,volume=dict(level=self.volume,muted=self.muted)))
    def media_status(self,rid):
        if not self.media:return dict(type="MEDIA_STATUS",requestId=rid,status=[])
        state=soap("GetTransportInfo").get("CurrentTransportState","STOPPED")
        pos=seconds(soap("GetPositionInfo").get("RelTime","0:0:0"))
        duration=float(self.media.get("duration",0))
        player={"PLAYING":"PLAYING","TRANSITIONING":"BUFFERING","PAUSED_PLAYBACK":"PAUSED"}.get(state,"IDLE")
        item=dict(mediaSessionId=self.media_id,playerState=player,currentTime=min(pos,duration) if duration else pos,media=self.media,playbackRate=1,supportedMediaCommands=15,volume=dict(level=self.volume,muted=self.muted))
        if player=="IDLE":
            item["idleReason"]="FINISHED" if self.was_playing and duration and max(pos,self.last_position)>=duration-3 else "CANCELLED"
        if player=="PLAYING":self.was_playing=True
        self.last_position=pos
        return dict(type="MEDIA_STATUS",requestId=rid,status=[item])
    def command(self,src,dst,ns,p):
        typ=p.get("type");rid=p.get("requestId",0)
        if ns==HEART:
            if typ=="PING":self.send(src,dst,ns,{"type":"PONG"})
            return
        if ns==CONNECTION:
            if typ=="CLOSE":raise EOFError()
            return
        if ns==RECEIVER:
            if typ=="LAUNCH":
                if p.get("appId")!=APP:raise ValueError("unsupported app")
                self.launched=True
            elif typ=="SET_VOLUME":
                v=p["volume"]
                if "level" in v:
                    self.volume=numeric(v["level"],1);soap("SetVolume",{"Channel":"Master","DesiredVolume":round(self.volume*100)},"RenderingControl")
                if "muted" in v:
                    self.muted=bool(v["muted"]);soap("SetMute",{"Channel":"Master","DesiredMute":int(self.muted)},"RenderingControl")
            elif typ=="STOP":
                if self.media:soap("Stop")
                self.media=None;self.launched=False
            elif typ!="GET_STATUS":raise ValueError("unsupported command")
            self.send(src,"receiver-0",ns,self.receiver_status(rid));return
        if ns!=MEDIA or not self.launched:return
        if typ=="LOAD":
            media=p["media"];uri,meta=didl(media)
            soap("SetAVTransportURI",{"CurrentURI":uri,"CurrentURIMetaData":meta})
            soap("Seek",{"Unit":"REL_TIME","Target":fmt(numeric(p.get("currentTime",0)))})
            soap("Play",{"Speed":1}) if p.get("autoplay",True) else soap("Pause")
            self.media=media;self.media_id+=1;self.was_playing=False;self.last_position=0
            print("Cast LOAD accepted",flush=True)
        elif typ=="GET_STATUS":pass
        elif self.media and typ in ("PLAY","PAUSE","STOP"):
            soap(typ.title(),{"Speed":1} if typ=="PLAY" else {})
            if typ=="STOP":self.was_playing=False
        elif self.media and typ=="SEEK":
            soap("Seek",{"Unit":"REL_TIME","Target":fmt(numeric(p["currentTime"]))})
        else:raise ValueError("unsupported media command")
        self.send(src,TRANSPORT,ns,self.media_status(rid))

class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address=True
    daemon_threads=True
    def verify_request(self,request,addr):return addr[0]==PHONE
    def process_request_thread(self,request,addr):
        try:
            request.settimeout(8)
            with context.wrap_socket(request,server_side=True) as tls:super().process_request_thread(tls,addr)
        except OSError:request.close()

if __name__=="__main__":
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain("/tmp/cert.pem","/tmp/key.pem")
    ident=uuid.uuid5(uuid.NAMESPACE_DNS,"revanced-google-cast-"+IP).hex
    name="ReVanced MediaYou Cast"
    info=ServiceInfo("_googlecast._tcp.local.",name+"-"+ident+"._googlecast._tcp.local.",addresses=[socket.inet_aton(IP)],port=PORT,properties={"id":ident,"fn":name,"md":"ReVanced LAN receiver","ca":"4","st":"0","ve":"05","ic":"/setup/icon.png"},server="revanced-"+ident+".local.")
    with Server((IP,PORT),Session) as server:
        z=Zeroconf(interfaces=[IP],ip_version=IPVersion.V4Only)
        try:
            z.register_service(info);print("Experimental Cast receiver listening",PORT,flush=True);server.serve_forever()
        finally:z.unregister_service(info);z.close()
