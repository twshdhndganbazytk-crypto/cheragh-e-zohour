import hashlib, json, os, re, sys, time, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
CFG=json.loads((ROOT/"config/sources.json").read_text(encoding="utf-8"))
STATE=ROOT/"state/published.json"
TOKEN=os.getenv("EITAAYAR_TOKEN","").strip()
CHAT=os.getenv("EITAAYAR_CHANNEL_ID","11352872").strip()
DRY=os.getenv("DRY_RUN","true").lower() in ("1","true","yes")
LIMIT=int(os.getenv("MAX_POSTS_PER_RUN","2"))

def clean(s):
    return re.sub(r"\s+"," ",unescape(re.sub(r"<[^>]+>"," ",s or ""))).strip()

def get(item, tag):
    return item.findtext(tag) or item.findtext("{http://www.w3.org/2005/Atom}"+tag) or ""

def main():
    state=json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"published":[]}
    known=set(state.get("published",[])); candidates=[]; now=datetime.now(timezone.utc)
    for src in CFG["sources"]:
        if not src.get("enabled"): continue
        req=urllib.request.Request(src["url"],headers={"User-Agent":"Cheragh-e-Zohour/1.0"})
        with urllib.request.urlopen(req,timeout=25) as response: root=ET.fromstring(response.read())
        channel=root.find("channel")
        items=channel.findall("item") if channel is not None else root.findall("{http://www.w3.org/2005/Atom}entry")
        for item in items:
            title=clean(get(item,"title")); summary=clean(get(item,"description") or get(item,"summary") or get(item,"content"))
            link=get(item,"link").strip()
            if not link:
                atom=item.find("{http://www.w3.org/2005/Atom}link")
                link=atom.attrib.get("href","") if atom is not None else ""
            parsed=urllib.parse.urlparse(link)
            if not title or len(title)<CFG["min_title_chars"] or parsed.scheme!="https" or parsed.hostname not in src["allowed_hosts"]: continue
            raw=get(item,"pubDate") or get(item,"published") or get(item,"updated")
            try:
                try: dt=parsedate_to_datetime(raw)
                except Exception: dt=datetime.fromisoformat(raw.replace("Z","+00:00"))
                if dt.tzinfo is None: dt=dt.replace(tzinfo=timezone.utc)
            except Exception: continue
            if (now-dt.astimezone(timezone.utc)).total_seconds()>CFG["max_age_hours"]*3600: continue
            key=hashlib.sha256((src["name"]+"|"+link).encode()).hexdigest()
            if key in known: continue
            matches=[k for k in CFG["importance_keywords"] if k in title+" "+summary]
            if not matches: continue
            candidates.append((dt,len(matches),src,title,summary,link,key))
    candidates.sort(key=lambda x:(x[1],x[0]),reverse=True)
    if not candidates:
        print("No new high-importance items; nothing published."); return
    for dt,score,src,title,summary,link,key in candidates[:LIMIT]:
        text="🔔 "+title+("\n\n"+summary[:650] if summary else "")+"\n\nمنبع: "+src["name"]+"\n"+link
        print("Candidate:",title,"importance:",score)
        if DRY:
            print("DRY RUN: not sent."); continue
        if not TOKEN: raise RuntimeError("Missing EITAAYAR_TOKEN secret")
        url="https://eitaayar.ir/api/"+urllib.parse.quote(TOKEN,safe="")+"/sendMessage"
        body=urllib.parse.urlencode({"chat_id":CHAT,"text":text}).encode()
        req=urllib.request.Request(url,data=body,headers={"Content-Type":"application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req,timeout=30) as response: result=json.loads(response.read().decode("utf-8"))
        if not result.get("ok"): raise RuntimeError("Eitaayar rejected request; check token and channel permissions")
        state["published"].append(key); state["published"]=state["published"][-5000:]
        STATE.parent.mkdir(parents=True,exist_ok=True)
        STATE.write_text(json.dumps(state,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print("Published. message_id:",result.get("result",{}).get("message_id"))
        time.sleep(2)

if __name__=="__main__":
    try: main()
    except Exception as exc:
        print("ERROR:",type(exc).__name__,str(exc),file=sys.stderr); sys.exit(1)
