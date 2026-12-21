"""Read-only consumer of public Business Discovery counters.

No network, no publishing, no extra Graph requests. The existing job persists a
bounded sample window inside trends_status.json. Never retain captions, media
URLs with query parameters, internal account records or authorization data.
"""
import hashlib
import json
import re
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from statistics import median

MSK = timezone(timedelta(hours=3))
DAY = 1440  # minutes
MAX_BYTES = 480000
VERSION = 1
FORMATS = {"IMAGE": "photo", "CAROUSEL_ALBUM": "carousel", "VIDEO": "video"}
ADS = re.compile(r"#(?:ad|sponsored|giveaway|partner)\b|paid partnership|promo code|link in (?:my )?bio|use code|sponsored|giveaway|crownri|vavada|casino", re.I)


# Exclude sales copy, but keep editorial reporting about ticket prices.
PROMO = re.compile(
    r"\b(?:(?:buy|get|grab|secure|book) (?:your )?tickets?\b|tickets? (?:on sale|available now)"
    r"|tickets? for .{1,100}? (?:are |go )?(?:on sale|available|on presale|live)"
    r"|watch (?:the )?.{0,80}?\b(?:ppv|pay.per.view)\b)", re.I | re.S)


def when(t):
    return datetime.fromtimestamp(t*60, MSK).isoformat(timespec="minutes")


def minute(stamp):
    d = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("Missing timezone")
    return int(d.timestamp() // 60)


def counter(n):
    return n if type(n) is int and n >= 0 else None


def parse(m):
    caption = str(m.get("caption") or "")
    if ADS.search(caption) or PROMO.search(caption):
        return
    fmt = ("reel" if m.get("media_product_type") == "REELS"
           else FORMATS.get(m.get("media_type")))
    if not fmt or m.get("media_product_type") in {"STORY", "AD"}:
        return
    match = re.fullmatch(r"https://(?:www\.)?instagram\.com/(p|reel|tv)/([A-Za-z0-9_-]{4,40})/?(?:[?#].*)?", str(m.get("permalink", "")))
    if not match:
        return
    kind, code = match.groups()
    if kind == "reel":
        fmt = "reel"
    identifier = hashlib.sha256(code.encode()).hexdigest()[:16]
    likes = counter(m.get("like_count"))
    comments = counter(m.get("comments_count"))
    if likes is not None or comments is not None:
        return identifier, fmt, minute(m["timestamp"]), likes, comments, "https://www.instagram.com/"+kind+"/"+code+"/"


def rate(a, b, j):
    if a[j] is None or b[j] is None or b[j] < a[j] or b[0] <= a[0]:
        return None
    return (b[j]-a[j])*60/(b[0]-a[0])


def match_window(points, start, end):
    """One historical post contributes at most one pair at comparable ages."""
    span = end-start
    tolerance = max(15, min(75, round(end*.1)))
    pairs = []
    for i, a in enumerate(points):
        if abs(a[0]-start) > tolerance:
            continue
        for b in points[i+1:]:
            if abs(b[0]-end) > tolerance or abs(b[0]-a[0]-span) > span*.25:
                continue
            pairs.append((abs(a[0]-start)+abs(b[0]-end), a, b))
    return min(pairs, key=lambda x:x[0])[1:] if pairs else None


def metric(first, last, j, peers):
    """Changes over the most recent interval, not likes divided by total age."""
    summary = {"total": last[j]}
    current = rate(first,last,j) if first else None
    if current is None:
        return summary
    values = [rate(a,b,j) for a,b in peers]
    values = [v for v in values if v is not None]
    mid = median(values) if values else None
    summary.update(delta=last[j]-first[j], per_hour=round(current,2), n=len(values),
                   median_per_hour=round(mid,2) if mid is not None else None)
    if len(values)>=5 and mid and mid>0:
        summary["x"] = round(current/mid, 3)
        summary["passed"] = bool(current >= 3*mid and (j == 1 or last[j]>=20))
    return summary


def fair_order(comps, attempts, ok, hot, t, offset=0):
    """Interleave niche and general pages, rotate even across one-call runs."""
    def priority(u):
        return (attempts.get(u,0), ok.get(u,0), u)
    niche = sorted([u for u in comps if comps[u].get("group")=="Ниша"],key=priority)
    wide = sorted(set(comps)-set(niche),key=priority)
    order = []
    while niche or wide:
        for group in (niche,wide):
            if group:
                order.append(group.pop(0))
    order.sort(key=lambda u: attempts.get(u,0))
    # Every third slot can be used to revisit a promising public post.
    again = sorted((u for u in hot if u in comps and hot[u] > t
                    and t-attempts.get(u,0) >= 60), key=priority)
    result = []
    while order:
        u = again[0] if again and (len(result)+offset)%3==2 else order[0]
        result.append(u)
        order.remove(u)
        if u in again:
            again.remove(u)
    return result


class Pulse:
    def __init__(self, prev, comps, now):
        self.t = int(now.timestamp()//60)
        self.comps = comps
        prev = prev if isinstance(prev,dict) and prev.get("v")==VERSION else {}
        self.offset = int(prev.get("turn",0))%3
        self.attempts = {u:t for u,t in prev.get("tried",{}).items() if u in comps}
        self.ok = {u:t for u,t in prev.get("read",{}).items() if u in comps}
        self.hot = {u:t for u,t in prev.get("again",{}).items() if u in comps and t>self.t}
        self.rows = defaultdict(dict)
        # [public author, opaque post key, publication minute, format, age points].
        # Old material forms the normal distribution, including slow posts.
        for u,key,born,fmt,pts in prev.get("samples",[]):
            if u in comps and 0<=self.t-born<=14*DAY and pts:
                self.rows[u][key]=[born,fmt,pts]
        self.signals = {x["url"]:x for x in prev.get("signals",[])
                        if x.get("author") in comps and minute(x["expires_msk"])>self.t
                        and 0<=self.t-minute(x["sample_msk"])<=360}
        self.counts = defaultdict(int)
        self.bad = 0

    def order(self, limit):
        return [(u,self.comps[u]) for u in fair_order(self.comps,self.attempts,self.ok,self.hot,self.t,self.offset)[:limit]]

    def tried(self, u):
        if self.attempts.get(u)!=self.t:
            self.offset=(self.offset+1)%3
        self.attempts[u] = self.t

    def observe(self, u, media):
        self.tried(u)
        if not isinstance(media,list):
            self.bad += 1
            return
        self.ok[u] = self.t
        self.hot.pop(u,None)
        self.signals={k:v for k,v in self.signals.items() if v["author"]!=u}
        batch={}
        typical=defaultdict(list)
        for m in media:
            try:
                obs=parse(m)
                if obs:
                    key,fmt,born,l,c,url=obs
                    batch[key]=(fmt,born,l,c,url)
            except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
                self.bad+=1
        for fmt,born,l,c,url in batch.values():
            if DAY<=self.t-born<=14*DAY:
                if l is not None:
                    typical[fmt,1].append(l)
                if c is not None:
                    typical[fmt,2].append(c)
        for key,(fmt,born,l,c,url) in batch.items():
            age=self.t-born
            if age<0 or age>=DAY:
                continue
            self.counts[fmt]+=1
            record=self.rows[u].get(key)
            if not record or record[:2]!=[born,fmt]:
                record=self.rows[u][key]=[born,fmt,[]]
            pts=record[2]
            if pts and age-pts[-1][0]<15:
                continue
            pts.append([age,l,c])
            last=pts[-1]
            first=pts[-2] if len(pts)>1 and age-pts[-2][0]<=720 else None
            peers=[]
            if first:
                for other,(start,medium,history) in self.rows[u].items():
                    if other==key or medium!=fmt or not DAY<=self.t-start<=14*DAY:
                        continue
                    pair=match_window(history,first[0],age)
                    if pair:
                        peers.append(pair)
            stats=[metric(first,last,j,peers) for j in (1,2)]
            passed=any(d.get("passed") for d in stats)
            # A rough age curve is used for recheck priority ONLY. Never a hit.
            hints=[]
            for j in (1,2):
                v=typical[fmt,j]
                if age<30 or len(v)<5 or last[j] is None or median(v)<=0 or (j==2 and last[j]<20):
                    continue
                ratio=last[j]/(median(v)*(age/DAY)**.5)
                if ratio>=3:
                    hints.append({"metric":("likes" if j==1 else "comments"),"x":round(ratio,2),"n":len(v)})
            growing=any(d.get("delta",0)>0 for d in stats)
            if not passed and not hints and not growing:
                continue
            if hints or passed:
                self.hot[u]=max(self.hot.get(u,0),min(born+DAY,self.t+360))
            self.signals[url]=dict(author=u,url=url,format=fmt,published_msk=when(born),
                 first_msk=when(born+pts[0][0]),previous_msk=when(born+first[0]) if first else None,
                 sample_msk=when(self.t),expires_msk=when(min(born+DAY,born+pts[0][0]+DAY)),
                 status="confirmed" if passed else "measured" if growing else "watch",
                 likes=stats[0],comments=stats[1],estimates_only=hints)

    def report(self):
        def rank(v):
            return (int(v["status"]=="confirmed"),int(bool(v["estimates_only"])),
                    max(v[m].get("x",0) for m in ("likes","comments")),v["sample_msk"],
                    v["likes"].get("per_hour",0))
        signals=sorted(self.signals.values(),key=rank,reverse=True)
        picked=[]
        by_author=defaultdict(int)
        for x in signals:
            if x["status"]=="confirmed" or by_author[x["author"]]<3:
                picked.append(x)
                by_author[x["author"]]+=1
        rows=[]
        for u,posts in self.rows.items():
            for key,(born,fmt,pts) in posts.items():
                if len(pts)>1 or self.t-born<DAY:
                    rows.append([u,key,born,fmt,pts])
        rows.sort(key=lambda x:x[2],reverse=True)
        keep=[];size=0
        for r in rows:
            size+=len(json.dumps(r,separators=(',',':')))+1
            if size>MAX_BYTES:
                break
            keep.append(r)
        return dict(v=VERSION,turn=self.offset,at_msk=when(self.t),
            unique_read_24h=sum(0<=self.t-t<DAY for t in self.ok.values()),
            unique_read_72h=sum(0<=self.t-t<3*DAY for t in self.ok.values()),
            configured=len(self.comps),recent_posts_this_run=dict(self.counts),
            skipped_invalid=self.bad,signals= picked[:60],signals_truncated=max(0,len(picked)-60),
            samples_truncated=len(rows)-len(keep),tried=self.attempts,read=self.ok,
            again=self.hot,samples=keep)
