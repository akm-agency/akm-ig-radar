"""Publish encrypted Site exports and observed follower counts to the existing Radar."""
import hashlib
import hmac
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from pult import install_ui, patch_ui
    from transport import BRANCH, Radar, get_key, git, seal, unseal
except ModuleNotFoundError:  # local development checkout
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "publisher"))
    from pult import install_ui, patch_ui
    from transport import BRANCH, Radar, get_key, git, seal, unseal


SITE = "https://akm-cloud-clock.divineguild.chatgpt.site"
MSK = timezone(timedelta(hours=3))
HISTORY = "data/hourly-observations.enc"
MAX_FILE = 8 * 1024 * 1024
MAX_MANIFEST = 2 * 1024 * 1024
FRAME = re.compile(r"frames/[a-z0-9_.]{1,30}__cloud-[a-z0-9-]{1,96}/[0-9a-f]{64}\.enc")
HOUR = re.compile(r"\d{4}-\d\d-\d\dT\d\d:00")
USERNAME = re.compile(r"[a-z0-9_.]{1,30}")
SHA = re.compile(r"[0-9a-f]{64}")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class SiteHTTPError(RuntimeError):
    def __init__(self, status):
        self.status = status
        super().__init__(f"Private Site returned HTTP {status}")


class Site:
    def __init__(self, origin, bearer):
        if origin.rstrip("/") != SITE or not bearer or any(c.isspace() for c in bearer):
            raise ValueError("Owner Site origin/credential invalid")
        self.bearer = bearer

    def get(self, path, limit, missing_ok=False):
        return self._read("GET",path,limit,45,missing_ok)

    def tick(self):
        return json.loads(self._read("POST","/api/tick",16384,180))

    def _read(self, method, path, limit, timeout, missing_ok=False):
        read_path = path in {"/api/hours","/api/export/manifest.json"} or (
            path.startswith("/api/export/") and (FRAME.fullmatch(path[12:]) or
            re.fullmatch(r"snapshots/[0-9a-f]{64}\.enc",path[12:])))
        if not (method == "GET" and read_path or method == "POST" and path == "/api/tick"):
            raise ValueError("Unexpected private Site path or method")
        req = urllib.request.Request(SITE + path,method=method,data=b"" if method == "POST" else None,headers={
            "OAI-Sites-Authorization":"Bearer " + self.bearer, "Cache-Control":"no-cache",
            "User-Agent":"akm-radar-relay",
        })
        try:
            with urllib.request.build_opener(NoRedirect()).open(req,timeout=timeout) as resp:
                result = resp.read(limit + 1)
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code == 404 and missing_ok:
                return None
            raise SiteHTTPError(exc.code) from None
        except OSError:
            raise RuntimeError("Private Site unavailable") from None
        if len(result) > limit:
            raise ValueError("Site response exceeds size limit")
        return result


def backup_tick(site):
    """The public relay exports previously observed hours even if a new tick fails."""
    try:
        report = site.tick()
        hour = report.get("hour_msk")
        counts = [report.get(key) for key in ("measured","expected","unavailable_110")]
        if not isinstance(hour,str) or not HOUR.fullmatch(hour) or not all(type(n) is int and 0 <= n <= 38 for n in counts):
            raise ValueError("Invalid tick status")
        result = "deferred" if report.get("state") == "deferred" else (report.get("last") or {}).get("state")
        states = {"complete","partial","deferred","transport","meta_quota","no_verified_network_route"}
        if result not in states:
            raise ValueError("Unknown tick state")
        attempted = (report.get("last") or {}).get("attempted")
        attempted = attempted if result != "deferred" and type(attempted) is int and 0 <= attempted <= 38 else 0
        print(f"Backup follower tick: {result}; hour {hour} MSK, measured {counts[0]}/{counts[1]}, unavailable 110: {counts[2]}, attempted: {attempted}",flush=True)
    except Exception as exc:
        reason = f"HTTP {exc.status}" if isinstance(exc,SiteHTTPError) else type(exc).__name__
        print(f"::warning::Backup follower tick unavailable ({reason}). Continuing export of existing hours and cards.",flush=True)


def index_manifest(data):
    doc = json.loads(data)
    if not (isinstance(doc,dict) and set(doc) == {"version","files"} and type(doc["version"]) is int
            and doc["version"] == 1 and isinstance(doc["files"],list) and 1 <= len(doc["files"]) <= 10000):
        raise ValueError("Invalid export manifest")
    items = {}
    for row in doc["files"]:
        if not (isinstance(row,dict) and set(row) == {"path","bytes","sha256"}
                and isinstance(row["path"],str) and (row["path"] == "cards.enc" or FRAME.fullmatch(row["path"]))
                and row["path"] not in items and isinstance(row["sha256"],str) and SHA.fullmatch(row["sha256"])
                and type(row["bytes"]) is int and 37 <= row["bytes"] <= MAX_FILE):
            raise ValueError("Invalid manifest item")
        items[row["path"]] = row
    if "cards.enc" not in items:
        raise ValueError("Manifest has no cards")
    return items


def current_tree(radar, base):
    if not base:
        return {}
    entries = git(radar.repo,"ls-tree","-r","-z",base).decode().split("\0")
    tree = {}
    for line in filter(None,entries):
        header,path = line.split("\t",1)
        mode,kind,oid = header.split()
        if mode != "100644" or kind != "blob" or path != "cards.enc" and not FRAME.fullmatch(path):
            raise ValueError("Unexpected paths in cloud publication branch")
        tree[path] = oid
    return tree


def verified(data, item):
    return (len(data) == item["bytes"] and data.startswith(b"AKM1") and
            hashlib.sha256(data).hexdigest() == item["sha256"])


def proof(key, git_oid, item):
    message = f"verified-relay-v1 {git_oid} {item['sha256']} {item['bytes']}".encode()
    return hmac.new(key,message,hashlib.sha256).hexdigest()


class Staged:
    """Git plumbing reads a single file at a time, even on a large first sync."""
    def __init__(self, paths):
        self.paths = paths

    def __bool__(self):
        return bool(self.paths)

    def items(self):
        for path, spool in self.paths:
            yield path,spool.read_bytes()


def public_cloud(radar, site, cache):
    for _ in range(4):
        base = radar.ref(BRANCH,optional=True)
        raw = site.get("/api/export/manifest.json",MAX_MANIFEST,missing_ok=True)
        if raw is None:
            print("Cloud manifest not ready")
            return
        items = index_manifest(raw)
        tree = current_tree(radar,base)
        with tempfile.TemporaryDirectory() as tmp:
            def fetch(pair):
                path,item = pair
                oid = tree.get(path)
                if oid:
                    stamp = proof(radar.key,oid,item)
                    if cache.get(item["sha256"]) == stamp:
                        return None
                    if verified(radar.blob(base,path),item):
                        cache[item["sha256"]] = stamp
                        return None
                target = "snapshots/" + item["sha256"] + ".enc" if path == "cards.enc" else path
                data = site.get("/api/export/" + target,item["bytes"])
                if not verified(data,item):
                    raise ValueError("Encrypted export hash, size or format mismatch")
                oid = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
                cache[item["sha256"]] = proof(radar.key,oid,item)
                hashed_path = hashlib.sha256(path.encode()).hexdigest()
                spool = Path(tmp)/hashed_path
                spool.write_bytes(data)
                return path,spool
            with ThreadPoolExecutor(max_workers=4) as executor:
                changed = list(filter(None,executor.map(fetch,items.items())))
            if site.get("/api/export/manifest.json",MAX_MANIFEST,missing_ok=True) != raw:
                continue
            try:
                radar.update(BRANCH,base,Staged(changed))
            except RuntimeError:
                if radar.ref(BRANCH,optional=True) != base:
                    continue
                raise
            print(f"Cloud manifest verified: {len(items)} encrypted files, {len(changed)} changed")
            return
    raise RuntimeError("Export or cloud branch kept changing")


def merge_hours(previous, observed, now):
    if not isinstance(previous,dict) or not isinstance(observed,dict):
        raise ValueError("Invalid hourly map")
    end = now.astimezone(MSK).replace(minute=0,second=0,microsecond=0)
    start = end-timedelta(hours=167)
    out = {}
    for source in (previous, observed):
        for hour, rows in source.items():
            if not HOUR.fullmatch(hour) or not isinstance(rows,dict):
                raise ValueError("Invalid Moscow hour record")
            date = datetime.fromisoformat(hour).replace(tzinfo=MSK)
            if not start <= date <= end:
                continue
            for name,value in rows.items():
                if not USERNAME.fullmatch(name):
                    raise ValueError("Invalid account in hourly ledger")
                if value is None:
                    continue
                if type(value) is not int or value < 0:
                    raise ValueError("Expected an observed nonnegative integer")
                out.setdefault(hour,{}).setdefault(name,value)
    return out


def publish_hours_and_ui(radar, observed, now):
    for _ in range(4):
        base = radar.ref("main")
        paths = radar.files(base)
        existing = json.loads(unseal(radar.blob(base,HISTORY),radar.key)) if HISTORY in paths else {}
        hours = merge_hours(existing,observed,now)
        changes = {}
        if hours != existing:
            changes[HISTORY] = seal(json.dumps(hours,sort_keys=True,separators=(",",":")).encode(),radar.key)
        original = radar.blob(base,"pulse/index.html")
        html = patch_ui(original.decode().replace("\r\n","\n")).encode()
        if html != original:
            changes["pulse/index.html"] = html
        if "pulse/cloud.html" not in paths or radar.blob(base,"pulse/cloud.html") != html:
            changes["pulse/cloud.html"] = html
        try:
            radar.update("main",base,changes)
        except RuntimeError:
            if radar.ref("main") != base:
                continue
            raise
        print(f"Radar main verified: {len(hours)} hourly buckets, {len(changes)} changed files")
        return
    raise RuntimeError("Radar main kept changing")


def main():
    radar = Radar(Path.cwd(),get_key())
    site = Site(os.environ["SITE_URL"],os.environ["SITE_BEARER"])
    cache_file = Path(os.environ.get("RUNNER_TEMP",tempfile.gettempdir()))/"radar-hash-cache"/"verified.json"
    try:
        cache = json.loads(cache_file.read_bytes())
        if not isinstance(cache,dict):
            cache = {}
    except (FileNotFoundError,ValueError):
        cache = {}
    errors = []
    backup_tick(site)
    try:
        public_cloud(radar,site,cache)
        cache_file.parent.mkdir(parents=True,exist_ok=True)
        cache_file.write_text(json.dumps(cache),encoding="utf-8")
    except Exception as exc:
        errors.append("cloud " + type(exc).__name__ + ": " + str(exc))
    try:
        observed = json.loads(site.get("/api/hours",MAX_MANIFEST))
        publish_hours_and_ui(radar,observed,datetime.now(timezone.utc))
    except Exception as exc:
        # The independent pult loader can still be restored during an outage.
        install_ui(radar)
        errors.append("hours " + type(exc).__name__ + ": " + str(exc))
    if errors:
        raise SystemExit(" | ".join(errors))


if __name__ == "__main__":
    main()
