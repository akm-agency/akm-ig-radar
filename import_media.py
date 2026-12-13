import base64
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
import requests
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

api="https://api.github.com/repos/"+os.environ["GITHUB_REPOSITORY"]
auth={"Authorization":"Bearer "+os.environ["GITHUB_TOKEN"]}
box=AESGCM(base64.b64decode(os.environ["BATCH_KEY"]))
manifest=json.loads(os.environ["LINKS"])
assert len(manifest)==14
def post(path,body):
    r=requests.post(api+path,headers=auth,json=body,timeout=120)
    if not r.ok:raise RuntimeError("GitHub import "+str(r.status_code))
    return r.json()
def upload(item):
    mid,entry=item
    assert mid.isdigit()
    from urllib.parse import urlsplit
    u=urlsplit(entry["url"])
    assert u.scheme=="https" and u.hostname.endswith(".oaiusercontent.com")
    try:
        response=requests.get(entry["url"],timeout=90)
    except requests.RequestException:
        raise RuntimeError("Staging download failed") from None
    if not response.ok:raise RuntimeError("Staging HTTP "+str(response.status_code))
    data=response.content
    raw=box.decrypt(data[:12],data[12:],None)
    assert hashlib.sha256(raw).hexdigest()==entry["sha256"]
    sha=post("/git/blobs",{"encoding":"base64","content":base64.b64encode(data).decode()})["sha"]
    assert sha==hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()
    print("Verified",mid,flush=True)
    return {"path":mid+".enc","sha":sha,"type":"blob","mode":"100644"}
with ThreadPoolExecutor(3) as pool:entries=list(pool.map(upload,manifest.items()))
tree=post("/git/trees",{"tree":entries})["sha"]
commit=post("/git/commits",{"tree":tree,"parents":[],"message":"Verified encrypted campaign media"})["sha"]
post("/git/refs",{"ref":"refs/heads/ad-assets-20261212","sha":commit})
