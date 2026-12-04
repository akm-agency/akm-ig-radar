"""Persist actual per-account Graph observations in the encrypted Radar hourly chart."""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from pult import patch_ui
    from transport import Radar, get_key, seal, unseal
except ModuleNotFoundError:  # local development checkout
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "publisher"))
    from pult import patch_ui
    from transport import Radar, get_key, seal, unseal


MSK = timezone(timedelta(hours=3))
HISTORY = "data/hourly-observations.enc"
BACKUP_STATUS = "data/hourly-backup-status.enc"
HOUR = re.compile(r"\d{4}-\d\d-\d\dT\d\d:00")
USERNAME = re.compile(r"[a-z0-9_.]{1,30}")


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


def read_encrypted(radar, base, path):
    return json.loads(unseal(radar.blob(base,path),radar.key))


def merge_status(old, new):
    if not new:
        return old
    if old.get("hour","") > new["hour"]:
        return old
    prior = old if old.get("hour") == new["hour"] else {}
    return {"hour":new["hour"], "unavailable_110":sorted(set(prior.get("unavailable_110",[])) | set(new["unavailable_110"])),
            "quota":bool(prior.get("quota") or new["quota"])}


def publish_hours_and_ui(radar, observed, now, status=None):
    for _ in range(4):
        base = radar.ref("main")
        paths = radar.files(base)
        existing = read_encrypted(radar,base,HISTORY) if HISTORY in paths else {}
        hours = merge_hours(existing,observed,now)
        changes = {}
        if status:
            previous = read_encrypted(radar,base,BACKUP_STATUS) if BACKUP_STATUS in paths else {}
            merged = merge_status(previous,status)
            if previous != merged:
                changes[BACKUP_STATUS] = seal(json.dumps(merged,separators=(",",":")).encode(),radar.key)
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


def hour_of(at):
    return at.astimezone(MSK).strftime("%Y-%m-%dT%H:00")


def graph_observations(net, users, now):
    """Only the Graph per-account timestamp belongs to its follower count."""
    observations = {}
    for name, row in ((net.get("graph") or {}).get("acc") or {}).items():
        if name not in users or not isinstance(row,dict):
            continue
        count = row.get("f")
        if type(count) is not int or count < 0:
            continue
        try:
            at = datetime.fromisoformat(row["at"])
            if at.tzinfo is None or not now - timedelta(days=7) <= at <= now:
                continue
        except (KeyError,TypeError,ValueError):
            continue
        observations.setdefault(hour_of(at),{})[name] = count
    return observations


def top_up(graph, tokens, users, observations, existing, bad, previous, clock):
    """Use the public repository's own graph-live reader for missing followers only."""
    now = clock()
    hour = hour_of(now)
    current = {**existing.get(hour,{}),**observations.get(hour,{})}
    skip = set(bad.get("u",[])) if bad.get("h") == hour[:13] else set()
    prior = previous if previous.get("hour") == hour else {}
    skip.update(prior.get("unavailable_110",[]))
    pending = sorted(users - current.keys() - skip)
    summary = {"hour":hour,"measured":len(users & current.keys()),"expected":len(users),
               "deferred":len((users-current.keys()) & skip),"attempted":0,"received":0,"state":"complete"}
    new_status = {"hour":hour,"unavailable_110":[],"quota":False}
    if not pending:
        return summary, None
    if prior.get("quota"):
        summary["state"] = "meta_quota"
        return summary, None
    if not tokens:
        summary["state"] = "missing_graph_credentials"
        return summary, None
    country = graph.country()
    if not re.fullmatch(r"[A-Z]{2}",country or "") or country in {"RU","XX","ZZ"}:
        summary["state"] = "no_verified_egress"
        return summary, None
    try:
        api = graph.Api(graph.USAGE_STOP)
        known = sorted(users & current.keys()) or sorted({name for rows in observations.values() for name in rows} - skip)
        me, token = graph.pick_token(api,tokens,(known + pending)[:3])
        for name in pending:
            if hour_of(clock()) != hour:
                summary["state"] = "hour_changed"
                break
            reply = api.get(me,token,fields="business_discovery.username(" + name + "){followers_count}")
            received = clock()
            measured_hour = hour_of(received)
            summary["attempted"] += 1
            if "error" in reply:
                code = str(reply["error"]).split(":",1)[0]
                if code == "110" and measured_hour == hour:
                    new_status["unavailable_110"].append(name)
                    summary["deferred"] += 1
                elif graph.LIMIT_RE.search(str(reply["error"])) or code in {"429","HTTP 429","80004"}:
                    raise graph.Stop("quota")
                else:
                    summary["state"] = "partial"
                continue
            count = (reply.get("business_discovery") or {}).get("followers_count")
            if type(count) is int and count >= 0:
                observations.setdefault(measured_hour,{})[name] = count
                summary["received"] += 1
                if measured_hour == hour:
                    summary["measured"] += 1
            else:
                summary["state"] = "partial"
    except graph.Stop:
        summary["state"] = "meta_quota"
        new_status["quota"] = True
    except (graph.BadConfig, OSError, ValueError, KeyError, TypeError) as exc:
        # Exceptions from the upstream reader can contain a URL with a token.
        summary["state"] = type(exc).__name__
    return summary, new_status if new_status["quota"] or new_status["unavailable_110"] else None


def main():
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    import graph_live

    radar = Radar(Path.cwd(),get_key())
    base = radar.ref("main")
    paths = radar.files(base)
    live = read_encrypted(radar,base,"data/live.enc")
    users = {row[0] for row in live["acc"] if isinstance(row,list) and row and
             isinstance(row[0],str) and USERNAME.fullmatch(row[0])}
    if not users:
        raise ValueError("No network accounts")
    net = read_encrypted(radar,base,"data/network.enc")
    clock = lambda: datetime.now(timezone.utc)
    observations = graph_observations(net,users,clock())
    existing = read_encrypted(radar,base,HISTORY) if HISTORY in paths else {}
    previous = read_encrypted(radar,base,BACKUP_STATUS) if BACKUP_STATUS in paths else {}
    tokens = [v.strip() for v in re.split(r"[,\s]+",os.environ.get("GRAPH_TOKENS","")) if v.strip()]
    summary, status = top_up(graph_live,tokens,users,observations,existing,net.get("apiBad") or {},previous,clock)
    publish_hours_and_ui(radar,observations,clock(),status)
    print("Graph follower backup: " + json.dumps(summary,sort_keys=True),flush=True)
    if summary["state"] not in {"complete","hour_changed"}:
        print("::warning::Incomplete Graph measurement. Available real observations were preserved.")
        return int(summary["measured"] == 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())


