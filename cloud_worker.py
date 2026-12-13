"""One GitHub-hosted pass for the two Telegram batches. All state is in GitHub."""
import base64
import collections
import datetime as dt
import hashlib
import json
import os
import re
from pathlib import Path
import time
import unicodedata
from urllib.parse import urlsplit

import requests
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

REPO = os.environ["GITHUB_REPOSITORY"]
API = f"https://api.github.com/repos/{REPO}"
BRANCH = "ad-ledger-20261212"
STATE = API + "/contents/ledger.bin"
MSK = dt.timezone(dt.timedelta(hours=3))
GAP = dt.timedelta(hours=2)
GH = requests.Session()
GH.headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
BOX = AESGCM(base64.b64decode(os.environ["BATCH_KEY"]))
def accounts():
    identities=json.loads(decrypt(Path("identities.bin").read_bytes()))
    tokens=re.split(r"[,\s]+",os.environ.get("GRAPH_TOKENS","")+" "+os.environ.get("IG_TOKENS",""))
    tokens=list(dict.fromkeys(p for t in tokens if t for p in ([t]+re.findall(r"EAA[A-Za-z0-9_-]+?(?=EAA|$)",t))))
    fingerprints={hashlib.sha256(t.encode()).hexdigest():t for t in tokens}
    result={}
    for user,item in identities.items():
        token=fingerprints.get(item["fingerprint"])
        if not token:
            for candidate in tokens:
                try:
                    obj=meta({"token":candidate},"GET",item["ig_id"],fields="username")
                    if obj.get("username","").lower()==user:
                        token=candidate;break
                except MetaError:
                    continue
        if token:result[user]={"ig_id":item["ig_id"],"username":user,"token":token}
    return result


def now():
    return dt.datetime.now(dt.timezone.utc)


def timestamp(value):
    return dt.datetime.fromisoformat(value)


def slot(row):
    return dt.datetime.fromisoformat(row["slot_msk"]).replace(tzinfo=MSK)


def decrypt(data):
    return BOX.decrypt(data[:12], data[12:], None)


def signature(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value or "").casefold() if c.isalnum())


class Ledger:
    def __init__(self):
        res = GH.get(STATE, params={"ref":BRANCH}, timeout=35)
        res.raise_for_status()
        doc = res.json()
        self.sha = doc["sha"]
        self.data = json.loads(decrypt(base64.b64decode(doc["content"])))

    def save(self):
        nonce = os.urandom(12)
        data = nonce + BOX.encrypt(nonce, json.dumps(self.data, ensure_ascii=False).encode(), None)
        res = GH.put(STATE, json={"branch":BRANCH,"sha":self.sha,"message":"Checkpoint advertising Reels",
                                 "content":base64.b64encode(data).decode()}, timeout=40)
        res.raise_for_status()
        self.sha = res.json()["content"]["sha"]


class MetaError(Exception):
    pass

class MetaRateLimit(MetaError):
    pass


def meta(account, method, path, **params):
    # Never place credentials in URLs or exceptions.
    res = requests.request(method,"https://graph.facebook.com/v21.0/"+path,
                           headers={"Authorization":"Bearer "+account["token"]},
                           **({"params":params} if method=="GET" else {"data":params}), timeout=45)
    doc = res.json()
    if not res.ok or "error" in doc:
        err=doc.get("error",{})
        error = MetaRateLimit if err.get("code") in {4,17,32,613,80001,80002,80004} or res.status_code==429 else MetaError
        raise error(f"Meta {res.status_code}/{err.get('code')}/{err.get('error_subcode')}")
    return doc


def carousel_schedule():
    res = requests.get("https://raw.githubusercontent.com/akm-agency/akm-ig-radar/main/pub/schedule.json",
                       params={"at":int(time.time())},timeout=30)
    res.raise_for_status()
    rows = res.json()
    if not isinstance(rows, list) or not rows:
        raise ValueError("Missing carousel schedule")
    return rows


def latest(a):
    return meta(a,"GET",a["ig_id"]+"/media",limit=60,
                fields="id,username,caption,permalink,timestamp,media_product_type")["data"]


def confirm(row, item):
    if (item.get("media_product_type") != "REELS" or item.get("username","").lower()!=row["account"]
            or not item.get("permalink") or not item.get("timestamp")):
        raise ValueError("Incomplete Instagram confirmation")
    row.update(status="published",media_id=item["id"],permalink=item["permalink"],published_at=item["timestamp"])
    row.pop("error",None)


def blocked(row,feed,fixed,live,all_rows):
    clock=now()
    for item in feed:
        if clock-timestamp(item["timestamp"]) < GAP:
            return True
    for other in all_rows:
        if other["account"]==row["account"] and other.get("published_at") and clock-timestamp(other["published_at"]) < GAP:
            return True
    for other in fixed+live:
        if other["account"]==row["account"] and other["status"] in ("hold","publishing","scheduled","approved"):
            if abs(clock-slot(other)) < GAP+dt.timedelta(minutes=3):
                return True
    return False


def asset(message, desc):
    root=Path("media")
    data=decrypt(b"".join((root/name).read_bytes() for name in desc["parts"]))
    if hashlib.sha256(data).hexdigest()!=desc["sha256"]:
        raise ValueError("Source verification failed for "+message)
    return data


def delivery_url(message, desc):
    # A draft release is restricted to repository writers. Meta receives only the expiring asset URL.
    release_id=480678377
    release_url=API+"/releases/"+str(release_id)
    info=GH.get(release_url,params={"t":time.time_ns()},timeout=30)
    info.raise_for_status()
    release=info.json()
    if release.get("draft") is not True or release.get("tag_name")!="ad-delivery-1212-2026":
        raise ValueError("Missing private delivery draft")
    name=desc["sha256"]+".mp4"
    entry=next((item for item in release["assets"] if item["name"]==name),None)
    if entry is None:
        upload=release["upload_url"].split("{")[0]
        if urlsplit(upload).hostname!="uploads.github.com":raise ValueError("Unexpected release upload host")
        response=GH.post(upload,params={"name":name},data=asset(message,desc),
                         headers={"Content-Type":"video/mp4"},allow_redirects=False,timeout=100)
        response.raise_for_status()
        entry=response.json()
    if entry.get("digest")!="sha256:"+desc["sha256"] or entry.get("state")!="uploaded":
        raise ValueError("Delivery asset checksum mismatch")
    response=GH.get(API+"/releases/assets/"+str(int(entry["id"])),headers={"Accept":"application/octet-stream"},
                    params={"t":time.time_ns()},allow_redirects=False,timeout=30)
    url=response.headers.get("Location","")
    if response.status_code!=302 or urlsplit(url).hostname!="release-assets.githubusercontent.com" or not urlsplit(url).query:
        raise ValueError("Missing signed delivery URL")
    return url


def process(ledger, row, live):
    a=ACCOUNTS[row["account"]]
    fields="id,username,timestamp,permalink,media_product_type"
    if row.get("media_id"):
        confirm(row,meta(a,"GET",row["media_id"],fields=fields))
        ledger.save()
        return
    feed=latest(a)
    cap=ledger.data["captions"][row["message"]]
    for item in feed:
        if cap and item.get("media_product_type")=="REELS" and signature(item.get("caption"))==signature(cap):
            confirm(row,item)
            ledger.save()
            return
    if slot(row)>now()+dt.timedelta(hours=8):
        return
    cid=row.get("container")
    if not cid:
        if ledger.data.get("ready_only"):
            row["status"]="awaiting_upload";ledger.save();return
        if row.get("intent"):
            raise MetaError("Ambiguous publication requires reconciliation")
        if not Path("media").is_dir():
            print("Waiting for asset import",row["key"],flush=True)
            return
        url=delivery_url(row["message"],ledger.data["assets"][row["message"]])
        params={"media_type":"REELS","video_url":url,"share_to_feed":"true"}
        if cap: params["caption"]=cap
        made=meta(a,"POST",a["ig_id"]+"/media",**params)
        cid=made["id"]
        row.update(container=cid,prepared_at=now().isoformat())
        row.pop("error",None)
        ledger.save()
    code=meta(a,"GET",cid,fields="status_code")["status_code"]
    if code=="PUBLISHED":
        if not cap and row.get("intent"):
            targets=[i for i in feed if i.get("media_product_type")=="REELS" and not i.get("caption")
                     and abs(timestamp(i["timestamp"])-timestamp(row["intent"]))<dt.timedelta(minutes=4)]
            if len(targets)==1:
                confirm(row,targets[0]);ledger.save();return
        raise MetaError("Published container awaiting feed reconciliation")
    if code in ("ERROR","EXPIRED"):
        row.pop("container",None)
        row.pop("intent",None)
        row.pop("error",None)
        if ledger.data.get("ready_only"):row.update(status="awaiting_upload",error=code)
        ledger.save();return
    if code!="FINISHED" or slot(row)>now(): return
    if blocked(row,feed if ledger.data.get("ready_only") else latest(a),ledger.data["fixed"],live,ledger.data["rows"]): return
    row["intent"]=now().isoformat()
    ledger.save()
    result=meta(a,"POST",a["ig_id"]+"/media_publish",creation_id=cid)
    row.update(media_id=result["id"],published_at=now().isoformat())
    ledger.save()
    confirm(row,meta(a,"GET",row["media_id"],fields=fields))
    ledger.save()
    print("Published",row["key"],flush=True)


def main():
    global ACCOUNTS
    ACCOUNTS=accounts()
    print("Hosted Meta accounts",len(ACCOUNTS),flush=True)
    if os.environ.get("MODE")=="check":
        print("Available accounts",",".join(sorted(ACCOUNTS)))
        if len(ACCOUNTS)!=16:raise SystemExit(1)
        return
    ledger=Ledger()
    rows=ledger.data["rows"]
    if len(rows)!=126 or len({r["key"] for r in rows})!=126: raise ValueError("Unexpected batch")
    missing={r["account"] for r in rows}-ACCOUNTS.keys()
    if missing: print("Unavailable accounts",",".join(sorted(missing)),flush=True)
    active=[r for r in rows if r["status"] not in ("published","awaiting_upload")]
    if not active:
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"],"a") as f:print("finished=true",file=f)
        res=GH.put(API+"/actions/workflows/advertising-reels-1212.yml/disable",timeout=35)
        res.raise_for_status();return
    live=carousel_schedule()
    selected={}
    for r in sorted(active,key=slot):
        if r["account"] in ACCOUNTS:selected.setdefault(r["account"],r)
    errors=[]
    for r in selected.values():
        if slot(r)>now()+(dt.timedelta() if ledger.data.get("ready_only") else dt.timedelta(hours=8)) or (r.get("retry_at") and timestamp(r["retry_at"])>now()):
            continue
        try: process(ledger,r,live)
        except MetaRateLimit as e:
            r.update(error=str(e),retry_at=(now()+dt.timedelta(minutes=25)).isoformat())
            ledger.save();print("Meta rate limit, retry scheduled",r["key"],flush=True)
        except (MetaError, requests.RequestException,ValueError) as e:
            msg=str(e) if isinstance(e,MetaError) else type(e).__name__
            errors.append((r["key"],msg));print("Deferred",r["key"],msg,flush=True)
            if r.get("error")!=msg:r["error"]=msg;ledger.save()
    print("Confirmed",sum(r["status"]=="published" for r in rows),"of",len(rows),flush=True)
    if errors or missing:raise SystemExit(1)


if __name__=="__main__":
    main()
