import json
import os
import time
import threading
import urllib.request
import urllib.parse
import uuid
import re
from functools import lru_cache

lock = threading.Lock()
last = 0
UA = "ReVancedMediaYou/0.2 (https://github.com/RubeldiRubelda/revanced-mediayou)"

@lru_cache(maxsize=128)
def lookup(title, duration, artist=""):
    global last
    if os.getenv("METADATA_LOOKUP","false").lower() != "true" or not title or not duration:
        return {}
    try:
        h,m,s=map(float,duration.split(":"))
        ms=int((h*3600+m*60+s)*1000)
        if ms<=0: return {}
        clean=lambda x: re.sub(r'[^\w\s]', ' ',x).strip()[:200]
        q='recording:"'+clean(title)+'"'
        if artist: q+=' AND artist:"'+clean(artist)+'"'
        url="https://musicbrainz.org/ws/2/recording?"+urllib.parse.urlencode({"query":q,"fmt":"json","limit":25})
        with lock:
            time.sleep(max(0,1.1-(time.monotonic()-last)))
            try:
                with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":UA}),timeout=3) as response:
                    data=json.loads(response.read(1000000))
            finally: last=time.monotonic()
        matches=[]
        for rec in data.get("recordings",[]):
            if rec.get("title","").casefold()!=title.casefold() or abs(rec.get("length",0)-ms)>2500: continue
            name="".join(x.get("name","")+x.get("joinphrase","") for x in rec.get("artist-credit",[]))
            if not name or (artist and artist.casefold()!=name.casefold()): continue
            matches.append((name,rec))
        if not matches or len({x[0].casefold() for x in matches})!=1: return {}
        name,rec=min(matches,key=lambda x:abs(x[1]["length"]-ms))
        releases=rec.get("releases",[])
        result={"artist":name}
        if releases:
            rel=next((x for x in releases if x.get("status")=="Official"),releases[0])
            result.update(album=rel.get("title",""),release=str(uuid.UUID(rel["id"])))
        return result
    except (OSError,ValueError,KeyError,TypeError): return {}

@lru_cache(maxsize=32)
def cover(release):
    try:
        release=str(uuid.UUID(release))
        req=urllib.request.Request("https://coverartarchive.org/release/"+release+"/front-250",headers={"User-Agent":UA})
        with urllib.request.urlopen(req,timeout=4) as r:
            data=r.read(1000001)
        if len(data)<=1000000 and data.startswith(b"\xff\xd8\xff"): return data
    except (OSError,ValueError): pass
    return b""
