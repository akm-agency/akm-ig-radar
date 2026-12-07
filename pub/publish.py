"""Облачный публикатор каруселей (GitHub Actions, без ноутбука).
Расписание — pub/schedule.json: {key, account, ig_id, slot_msk, status, caption, urls}. Слайды уже на Pages.
Токены — секреты GRAPH_TOKENS + IG_TOKENS (через пробел/запятую); канал публикуется, только если какой-то токен его видит.
Каждый запуск пишет pub/cloud_status.json (heartbeat, covered) — ноутбучный публикатор такие каналы пропускает.
Токены не печатаются."""
import json, os, re, sys, time, urllib.parse, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone

API = "https://graph.facebook.com/v21.0"
MSK = timezone(timedelta(hours=3))
LATE = timedelta(minutes=90)
SCHED, STATUS = "pub/schedule.json", "pub/cloud_status.json"
TOKS = [t for t in re.split(r"[,\s]+", os.environ.get("GRAPH_TOKENS", "") + " " + os.environ.get("IG_TOKENS", "")) if t.strip()]
try:   # токены из любого секрета репозитория (имя секрета не важно): значения вида EAA…/IG…
    for v in json.loads(os.environ.get("ALL_SECRETS") or "{}").values():
        TOKS += [t for t in re.split(r"[,\s;\"'=]+", str(v)) if re.fullmatch(r"(EAA|IG)[A-Za-z0-9_-]{60,}", t)]
except ValueError:
    pass
TOKS = [p for t in TOKS for p in (re.findall(r"EAA[A-Za-z0-9_-]+?(?=EAA|$)", t) + [t] if t.startswith("EAA") else [t])]   # 07.12: токены, вставленные подряд без пробела
TOKS = list(dict.fromkeys(TOKS))


class GErr(Exception):
    pass


def call(method, path, tok, **p):
    p["access_token"] = tok
    url, data = f"{API}/{path}", None
    if method == "GET":
        url += "?" + urllib.parse.urlencode(p)
    else:
        data = urllib.parse.urlencode(p).encode()
    for n in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method), timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            try:
                err = json.load(e).get("error", {})
            except Exception:
                err = {}
            msg = f"{err.get('code')}/{err.get('error_subcode')}: {str(err.get('message'))[:150]}"
            if n == 2 or err.get("code") not in (1, 2, 4, 17, 32, 613, -1, 9004):
                raise GErr(msg)
        except (urllib.error.URLError, TimeoutError) as e:
            if n == 2:
                raise GErr(type(e).__name__)
        time.sleep(20 * (n + 1))


def token_for(ig, cache={}):
    if ig not in cache:
        cache[ig] = None
        for t in TOKS:
            try:
                if call("GET", ig, t, fields="username").get("username"):
                    cache[ig] = t
                    break
            except GErr:
                pass
    return cache[ig]


def wait_ready(cid, tok):
    for _ in range(60):
        st = call("GET", cid, tok, fields="status_code").get("status_code")
        if st == "FINISHED":
            return
        if st == "ERROR":
            raise GErr("контейнер ERROR")
        time.sleep(5)
    raise GErr("контейнер не готов")


def publish(row, tok):
    ig, cap = row["ig_id"], row["caption"]
    now = datetime.now(timezone.utc)
    for it in call("GET", f"{ig}/media", tok, fields="caption,timestamp,permalink,media_product_type", limit=10).get("data", []):
        if (it.get("caption") or "")[:120].strip() == cap[:120].strip():
            row.update(status="published", permalink=it.get("permalink"), note="найден в ленте (уже вышел)")
            return
        ts = datetime.strptime(it["timestamp"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        gap = timedelta(minutes=15) if it.get("media_product_type") == "REELS" else timedelta(hours=2) - timedelta(minutes=5)
        if now - ts < gap:   # 06.12: карусель — 2 ч, рилс сети — 1 ч (3 поста за ночь между рилсами)
            row["note"] = f"облако: последний пост {int((now - ts).total_seconds() // 60)} мин назад — жду"
            return "wait"
    kids = []
    for u in row["urls"]:
        kids.append(call("POST", f"{ig}/media", tok, image_url=u, is_carousel_item="true")["id"])
    for k in kids:
        wait_ready(k, tok)
    cont = call("POST", f"{ig}/media", tok, media_type="CAROUSEL", children=",".join(kids), caption=cap)["id"]
    wait_ready(cont, tok)
    row.update(status="publishing", creation_id=cont)
    mid = call("POST", f"{ig}/media_publish", tok, creation_id=cont)["id"]
    link = call("GET", mid, tok, fields="permalink").get("permalink")
    row.update(status="published", media_id=mid, permalink=link, by="cloud",
               published_at=datetime.now(MSK).isoformat(timespec="seconds"))


def main():
    rows = json.load(open(SCHED, encoding="utf-8"))
    now = datetime.now(MSK)
    covered = sorted({r["account"] for r in rows if token_for(r["ig_id"])})
    json.dump({"heartbeat": now.isoformat(timespec="seconds"), "covered": covered, "tokens": len(TOKS)},
              open(STATUS, "w"), indent=1)
    changed = []
    for row in rows:
        if row.get("status") != "scheduled" or row["account"] not in covered:
            continue
        slot = datetime.strptime(row["slot_msk"], "%Y-%m-%d %H:%M").replace(tzinfo=MSK)
        if now < slot:
            continue
        if now - slot > LATE:
            row.update(status="missed"); changed.append(row["key"]); continue
        print("публикую", row["account"], row["key"], row["slot_msk"], flush=True)
        try:
            if publish(row, token_for(row["ig_id"])) == "wait":
                print("  ", row["note"])
            else:
                print("  ГОТОВО", row.get("permalink"))
        except Exception as e:
            row["errors"] = row.get("errors", 0) + 1
            row["error"] = f"{type(e).__name__}: {str(e)[:200]}"
            if row["errors"] >= 3 or row.get("status") == "publishing":
                row["status"] = "failed"
            print("  ОШИБКА", row["error"])
        changed.append(row["key"])
    json.dump(rows, open(SCHED, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("покрыто облаком:", covered)


if __name__ == "__main__":
    main()
