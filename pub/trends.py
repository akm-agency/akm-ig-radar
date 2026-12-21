"""Облачный детектор трендов и новостей AKM (GitHub Actions, без ноутбука).
11.12, владелец: «давай да, свой облачный детектор трендов и новостей» — тест «тренды день в день» (ТЗ 12–18.12 п. 5).

Сигналы:
  trend — пост конкурента моложе 24 ч, у которого лайки или комментарии в час ≥ ×3 к норме этой страницы
          (норма — медиана постов 1–14 дней; поправка на возраст: к часу h пост набирает ≈ √(h/24) суточного).
          Graph business_discovery с наших страниц (pub/igids.json), токены — секреты GRAPH_TOKENS/IG_TOKENS.
  news  — Google News RSS за сутки по запросам ниш (pub/trends_sources.json → news).
Страницы назначаются правилом темы (pub/topic_rule.py — копия ig_autopost/topic_rule.py): только «on» и «adjacent».

Выход: pub/trends.json — [{id, kind, title, url, seen_at, src_at, source, accounts, why, score}] за последние 36 ч.
Файл переписывается, только если изменился состав (id/страницы), чтобы не плодить коммиты.
pub/trends_status.json — сводка прогона и независимый радар динамики pulse. Токены не печатаются.
"""
import hashlib
import json
import math
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import topic_rule  # noqa: E402

API = "https://graph.facebook.com/v21.0"
UTC = timezone.utc
OUT, STATUS = HERE / "trends.json", HERE / "trends_status.json"
KEEP_H = 36
TREND_X = 3.0
USAGE_STOP = 75          # % лимита приложения Meta (11.12: фон graph-live держит 65–66%); выше — стоп, запас публикатору
PER_RUN = 50             # конкурентов за прогон: по давности проверки + повторные замеры (раз в 90 мин ≈ 35 вызовов в час)
BUC_STOP = 60            # % лимита страницы-отправителя (business use case) — она же публикует свои посты
NEWS_PER_PAGE = 4
TRENDS_PER_PAGE = 4

TOKS = [t for t in re.split(r"[,\s]+", os.environ.get("GRAPH_TOKENS", "") + " " + os.environ.get("IG_TOKENS", "")) if t.strip()]
TOKS = [p for t in TOKS for p in (re.findall(r"EAA[A-Za-z0-9_-]+?(?=EAA|$)", t) + [t] if t.startswith("EAA") else [t])]
TOKS = list(dict.fromkeys(TOKS))
ERR = []
USAGE = [0]
CALLS = [0]


class Stop(Exception):
    pass


def gget(path, tok, ig=None, **p):
    if USAGE[0] >= USAGE_STOP:
        raise Stop(f"лимит приложения {USAGE[0]}%")
    p["access_token"] = tok
    url = f"{API}/{path}?{urllib.parse.urlencode(p)}"
    try:
        with urllib.request.urlopen(url, timeout=40) as r:
            CALLS[0] += 1
            _usage(r.headers, ig)
            return json.load(r)
    except urllib.error.HTTPError as e:
        CALLS[0] += 1
        _usage(e.headers, ig)
        try:
            err = json.load(e).get("error", {})
            return {"error": f"{err.get('code', e.code)}: {str(err.get('message', ''))[:120]}"}
        except Exception:
            return {"error": f"HTTP {e.code}"}
    except Exception as e:
        return {"error": type(e).__name__}


BUC = {}      # ig отправителя → % его лимита (x-business-use-case-usage)


def _usage(h, ig=None):
    keys = ("call_count", "total_cputime", "total_time")
    try:
        app = [int(json.loads(h.get("x-app-usage") or "{}").get(k, 0)) for k in keys]
        buc = [int(x.get(k, 0)) for items in json.loads(h.get("x-business-use-case-usage") or "{}").values() for x in items for k in keys]
        USAGE[0] = max(app or [0])
        APP[0] = USAGE[0]
        if ig and buc:
            BUC[ig] = max(buc)
    except Exception:
        pass


APP = [0]
SND = []


SENDERS = HERE / "trends_senders.json"    # ig → sha256(токена)[:10]: пробы токенов дороги (11.12: 47–56 вызовов), делаем их раз


def th(t):
    return hashlib.sha256(t.encode()).hexdigest()[:10]


def senders():
    """(ig_id, токен) наших страниц для business_discovery."""
    ids = json.loads((HERE / "igids.json").read_text(encoding="utf-8"))
    by = {th(t): t for t in TOKS}
    cache = json.loads(SENDERS.read_text(encoding="utf-8")) if SENDERS.exists() else {}
    out = [(ig, by[h]) for ig, h in cache.items() if h in by]
    if len(out) >= 4:
        return out
    found = {}
    for t in TOKS:
        for acc, ig in sorted(ids.items()):
            if ig in found:
                continue
            if gget(ig, t, fields="id").get("id"):
                found[ig] = th(t)
                break
        if len(found) >= 6:
            break
    if found and found != cache:
        SENDERS.write_text(json.dumps(found, indent=1), encoding="utf-8")
    return [(ig, by[h]) for ig, h in found.items()]


def ts(s):
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("Timezone required")
    return d.astimezone(UTC)


def words(t):
    return {w for w in re.findall(r"[a-z0-9]+", (t or "").lower()) if len(w) > 3}


def clean_cap(c):
    c = re.sub(r"\s+", " ", c or "").strip()
    return c


AD = re.compile(r"(?i)promo code|link in (my )?bio|use code|sponsored|#ad\b|giveaway|crownri|vavada|casino")


SRC = {}


def assign(cover, caption, pages, niche_of=None):
    """Страницы, которым подходит находка (правило темы): [(acc, 'on'|'adjacent', причина)].
    Кроме topic_rule — строгий якорь ниши (must/not из trends_sources.json), если источник не нишевый для этой страницы."""
    out = []
    for acc in pages:
        if acc not in (niche_of or []):
            t = f"{cover} {(caption or '')[:300]}"
            if not re.search(SRC["must"].get(acc, "."), t, re.I) or (SRC["not"].get(acc) and re.search(SRC["not"][acc], t, re.I)):
                continue
        cls, why = topic_rule.classify(acc, cover, caption)
        if cls in ("on", "adjacent"):
            out.append((acc, cls, why))
    return out


def competitor_trends(src, now, observer=None):
    comps = src["competitors"]
    snd = senders()
    SND.extend(snd)
    if not snd:
        ERR.append("нет токена с business_discovery")
        return [], 0
    found, seen_ok = [], 0
    fields = ("followers_count,media.limit(30){id,caption,like_count,comments_count,timestamp,permalink,media_product_type,media_type}")
    niche = sorted(kv for kv in comps.items() if kv[1].get("group") == "Ниша")        # нишевые — каждый прогон
    gen = sorted(kv for kv in comps.items() if kv[1].get("group") != "Ниша")          # общие — по кругу, без состояния: по номеру полуторачасия
    k = max(0, PER_RUN - len(niche))
    off = (int(now.timestamp() // 5400) * k) % max(1, len(gen))
    order = niche + (gen[off:] + gen[:off])[:k]
    if observer is not None:
        order = observer.order(PER_RUN)
    for i, (u, meta) in enumerate(order):
        free = [x for x in snd if BUC.get(x[0], 0) < BUC_STOP]
        if not free:
            ERR.append(f"конкуренты: остановлено на {i}/{len(comps)} — лимит страниц-отправителей {max(BUC.values())}%")
            break
        ig, tok = free[i % len(free)]
        try:
            r = gget(ig, tok, ig=ig, fields=f"business_discovery.username({u}){{{fields}}}")
        except Stop as e:
            ERR.append(f"конкуренты: остановлено на {i}/{len(comps)} — {e}")
            break
        if observer is not None:
            observer.tried(u)
        bd = r.get("business_discovery")
        if not bd:
            if len(ERR) < 25:
                ERR.append(f"@{u}: {str(r.get('error'))[:70]}")
            continue
        seen_ok += 1
        media = (bd.get("media") or {}).get("data") or []
        if observer is not None:
            try:
                observer.observe(u, (bd.get("media") or {}).get("data"))
            except Exception:
                observer.bad += 1
        valid = []
        for m in media:
            try:
                ts(m["timestamp"])
                valid.append(m)
            except (TypeError, KeyError, ValueError, AttributeError, OverflowError):
                continue
        media = valid
        old = [m for m in media if 24 <= (now - ts(m["timestamp"])).total_seconds() / 3600 <= 14 * 24]
        ml = [m.get("like_count") or 0 for m in old if m.get("like_count")]
        mc = [m.get("comments_count") or 0 for m in old if m.get("comments_count") is not None]
        if len(ml) < 5:
            continue
        nl, nc = max(1.0, statistics.median(ml)), max(1.0, statistics.median(mc) if mc else 1.0)
        for m in media:
            if not m.get("timestamp"):
                continue
            h = (now - ts(m["timestamp"])).total_seconds() / 3600
            if not 1.5 <= h <= 24:
                continue
            f = math.sqrt(h / 24)
            xl = (m.get("like_count") or 0) / (nl * f)
            xc = (m.get("comments_count") or 0) / (nc * f) if (m.get("comments_count") or 0) >= 20 else 0
            x = max(xl, xc)
            if x < TREND_X:
                continue
            cap = clean_cap(m.get("caption"))
            if AD.search(cap):
                continue
            cover = cap[:160]
            acc = assign(cover, cap, meta["pages"], SRC["niche"].get(u))
            if not acc:
                continue
            what = "лайки" if xl >= xc else "комментарии"
            found.append({
                "id": "t-" + str(m["id"]), "kind": "trend", "title": cover[:140] or f"@{u} {m.get('media_product_type', '')}",
                "url": m.get("permalink"), "src_at": ts(m["timestamp"]).isoformat(timespec="minutes"), "source": "@" + u,
                "accounts": [a for a, _, _ in acc], "fit": {a: c for a, c, _ in acc},
                "why": f"@{u}: {what} в час ×{x:.1f} к норме страницы за {h:.0f} ч ({m.get('like_count')} лайков, "
                       f"{m.get('comments_count')} комм.; медиана {int(nl)}), {m.get('media_product_type', '').lower() or 'post'}",
                "score": round(x, 1)})
    return found, seen_ok


def gnews(q):
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": q + " when:1d", "hl": "en-US", "gl": "US", "ceid": "US:en"})
    root = None
    for n in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (akm-trends)"}), timeout=30) as r:
                root = ET.fromstring(r.read())
            break
        except Exception as e:
            if n == 2:
                ERR.append(f"news «{q}»: {type(e).__name__} {getattr(e, 'code', '')}")
                return []
            time.sleep(5 * (n + 1))
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        srcname = (it.findtext("source") or "").strip()
        if srcname and title.endswith(" - " + srcname):
            title = title[: -len(srcname) - 3].strip()
        try:
            at = parsedate_to_datetime(it.findtext("pubDate")).astimezone(UTC)
        except Exception:
            continue
        out.append({"title": title, "url": (it.findtext("link") or "").strip(), "at": at, "source": srcname})
    return out


def news(src, now):
    clusters = []      # [{items, pages}]
    for acc, qs in src["news"].items():
        for q in qs:
            for n in gnews(q)[:40]:
                if now - n["at"] > timedelta(hours=26):
                    continue
                W = words(n["title"])
                if len(W) < 3:
                    continue
                for c in clusters:
                    if len(W & c["w"]) / len(W | c["w"]) >= 0.35:
                        break
                else:
                    c = {"w": W, "items": [], "pages": set()}
                    clusters.append(c)
                if all(x["url"] != n["url"] for x in c["items"]):
                    c["items"].append(n)
                c["pages"].add(acc)
            time.sleep(1.5)
    out = []
    for c in clusters:
        lead = max(c["items"], key=lambda x: (len(x["title"]) < 140, x["at"]))
        srcs = sorted({x["source"] for x in c["items"] if x["source"]})
        acc = assign(lead["title"], " ".join(x["title"] for x in c["items"][:5]), sorted(c["pages"]))
        if not acc:
            continue
        first = min(x["at"] for x in c["items"])
        out.append({
            "id": "n-" + hashlib.md5(re.sub(r"[^a-z0-9]", "", lead["title"].lower()).encode()).hexdigest()[:10],
            "kind": "news", "title": lead["title"][:160], "url": lead["url"], "src_at": first.isoformat(timespec="minutes"),
            "source": ", ".join(srcs[:4]), "accounts": [a for a, _, _ in acc], "fit": {a: k for a, k, _ in acc},
            "why": f"Google News за сутки: {len(srcs) or 1} изд. ({', '.join(srcs[:3])})",
            "score": round(len(srcs) + (0.5 if any(k == "on" for _, k, _ in acc) else 0), 1)})
    return out


def cap_per_page(items, per):
    items.sort(key=lambda x: -x["score"])
    cnt, out = {}, []
    for x in items:
        acc = [a for a in x["accounts"] if cnt.get(a, 0) < per]
        if not acc:
            continue
        for a in acc:
            cnt[a] = cnt.get(a, 0) + 1
        x["accounts"] = acc
        x["fit"] = {a: x["fit"][a] for a in acc}
        out.append(x)
    return out


def main():
    now = datetime.now(UTC)
    src = json.loads((HERE / "trends_sources.json").read_text(encoding="utf-8"))
    SRC.update(src)
    old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else []
    prev = {x["id"]: x for x in old}
    old_st = json.loads(STATUS.read_text(encoding="utf-8")) if STATUS.exists() else {}
    observer = None
    try:
        from pulse import Pulse
        observer = Pulse(old_st.get("pulse"), src["competitors"], now)
    except Exception:
        ERR.append("pulse: initialization failed")
    tr, ok = [], 0
    if TOKS:
        tr, ok = competitor_trends(src, now, observer)
    else:
        ERR.append("нет секретов GRAPH_TOKENS/IG_TOKENS")
    nw = news(src, now)
    fresh = cap_per_page(tr, TRENDS_PER_PAGE) + cap_per_page([x for x in nw if x["score"] >= 2], NEWS_PER_PAGE)
    for x in fresh:
        x["seen_at"] = prev.get(x["id"], {}).get("seen_at") or now.isoformat(timespec="minutes")
        if x["id"] in prev:   # страницы, назначенные раньше, не теряем (ноутбук мог уже поставить задание)
            x["accounts"] = sorted(set(x["accounts"]) | set(prev[x["id"]].get("accounts") or []))
    ids = {x["id"] for x in fresh}
    keep = [x for x in old if x["id"] not in ids and now - datetime.fromisoformat(x["seen_at"]) <= timedelta(hours=KEEP_H)]
    res = sorted(fresh + keep, key=lambda x: x["seen_at"], reverse=True)
    res = [x for x in res if now - datetime.fromisoformat(x["seen_at"]) <= timedelta(hours=KEEP_H)]
    sig = lambda L: sorted((x["id"], tuple(sorted(x["accounts"]))) for x in L)
    changed = sig(res) != sig(old)
    st = {"at": now.isoformat(timespec="minutes"), "competitors_seen": ok, "competitors": len(src["competitors"]),
          "graph_calls": CALLS[0], "usage_pct": USAGE[0], "app_usage": APP[0], "buc_usage": BUC, "senders": len(SND), "trends": sum(x["kind"] == "trend" for x in res),
          "news": sum(x["kind"] == "news" for x in res), "new": len(ids - set(prev)), "errors": ERR[:25]}
    if changed:
        OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    if observer is not None:
        try:
            st["pulse"] = observer.report()
        except Exception:
            ERR.append("pulse: summary failed")
            st["errors"] = ERR[:25]
    if "pulse" not in st:
        st["pulse_stale"] = True
        if "pulse" in old_st:
            st["pulse"] = old_st["pulse"]
    # Save the sample clock even when the legacy shortlist did not change.
    temp = STATUS.with_suffix(".tmp")
    temp.write_text(json.dumps(st, ensure_ascii=False, separators=(",",":")), encoding="utf-8")
    temp.replace(STATUS)
    print(json.dumps({k: v for k, v in st.items() if k not in ("errors","pulse")}, ensure_ascii=False), "| ошибок", len(ERR), "| изменено" if changed else "| без изменений")
    for e in ERR[:10]:
        print("  ", e)


if __name__ == "__main__":
    main()
