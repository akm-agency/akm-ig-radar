"""Облачный публикатор каруселей и одиночных фото (GitHub Actions, без ноутбука).
Расписание — pub/schedule.json: {key, account, ig_id, slot_msk, status, caption, urls}. Слайды уже на Pages.
Токены — секреты GRAPH_TOKENS + IG_TOKENS (через пробел/запятую); канал публикуется, только если какой-то токен его видит.
Каждый запуск пишет pub/cloud_status.json (heartbeat, covered) — ноутбучный публикатор такие каналы пропускает.
Токены не печатаются."""
import json, os, re, sys, time, urllib.parse, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone

import feed_guard as guard
import quality_gate as qa

API = "https://graph.facebook.com/v21.0"
MSK = timezone(timedelta(hours=3))
LATE = timedelta(minutes=90)
SCHED, STATUS = "pub/schedule.json", "pub/cloud_status.json"
TOKS = [t for t in re.split(r"[,\s]+", os.environ.get("GRAPH_TOKENS", "") + " " + os.environ.get("IG_TOKENS", "")) if t.strip()]
# Only the two explicitly configured Instagram credential lists are in scope.
TOKS = [p for t in TOKS for p in (re.findall(r"EAA[A-Za-z0-9_-]+?(?=EAA|$)", t) + [t] if t.startswith("EAA") else [t])]   # 07.12: токены, вставленные подряд без пробела
TOKS = list(dict.fromkeys(TOKS))


class GErr(Exception):
    pass


def call(method, path, tok, *, once=False, **p):
    p["access_token"] = tok
    url, data = f"{API}/{path}", None
    if method == "GET":
        url += "?" + urllib.parse.urlencode(p)
    else:
        data = urllib.parse.urlencode(p).encode()
    sending = method == "POST" and path.endswith("/media_publish")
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
            if sending or n == 2 or err.get("code") not in (1, 2, 4, 17, 32, 613, -1, 9004):
                raise GErr(msg)
        except (urllib.error.URLError, TimeoutError) as e:
            if sending or n == 2:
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


def prepare_feed(ig, caption, urls, tok, alt_texts=None):
    """Single IMAGE containers carry their own caption and have no children."""
    if not isinstance(urls, list) or not 1 <= len(urls) <= 10:
        raise GErr("expected 1–10 feed images")
    if alt_texts is not None and (not isinstance(alt_texts, list) or len(alt_texts) != len(urls) or
            any(not isinstance(s, str) or not 1 <= len(s.strip()) <= 1000 or
                re.search(r"(?i)https?://|github[.]io|www[.]", s) for s in alt_texts)):
        raise GErr("invalid slide description")
    qa.text(caption)
    for value in alt_texts or []:
        qa.text(value,alt=True)
    def description(i):
        return {"alt_text": alt_texts[i]} if alt_texts else {}
    if len(urls) == 1:
        cont = call("POST", f"{ig}/media", tok, image_url=urls[0], caption=caption, **description(0))["id"]
    else:
        kids = [call("POST", f"{ig}/media", tok, image_url=u,
                     is_carousel_item="true", **description(i))["id"] for i, u in enumerate(urls)]
        for kid in kids:
            wait_ready(kid, tok)
        cont = call("POST", f"{ig}/media", tok, media_type="CAROUSEL",
                    children=",".join(kids), caption=caption)["id"]
    wait_ready(cont, tok)
    return cont


def publish(row, tok, rows):
    if not tok:
        raise ValueError('нет доступа')
    guard.unique(row, rows)
    ig, cap = row["ig_id"], row["caption"]
    try:
        hashes = qa.radar(row)
    except qa.Rejected as e:
        row.update(status="blocked",note=str(e))
        return "blocked"
    pilot = row.get("experiment") == "ink-v1"
    if pilot:
        from topic_rule import ink_check
        reason = ink_check(row)
        if reason:
            row.update(status="blocked", note=reason)
            return "blocked"
        if row.get("expires_msk") and datetime.now(MSK) >= datetime.fromisoformat(row["expires_msk"]).astimezone(MSK):
            row.update(status="missed", note="срок актуальности прошёл")
            return "blocked"
    recent, delay = guard.feed(call, row, tok)
    if delay:
        row["note"] = "жду интервал между публикациями"
        return "wait"
    # No public POST until both the real feed and the latest queue have been checked.
    ids = guard.visual(call, row, tok, recent, expected=hashes)
    if ids != row.get("frame_ids"):
        raise guard.Unsafe("QC: кадры не совпали с допуском")
    guard.unique(dict(row, frame_ids=ids), rows)
    if qa.radar(row) != hashes or cap != row['caption']:
        raise guard.Unsafe("QC: версия изменилась при проверке")
    cont = prepare_feed(ig, cap, row["urls"], tok, row.get("alt_texts"))
    fresh, delay = guard.feed(call, row, tok)
    if delay or {i["id"] for i in fresh} != {i["id"] for i in recent}:
        row["note"] = "лента изменилась во время сборки, отложено"
        return "wait"
    deadline = datetime.strptime(row['slot_msk'], '%Y-%m-%d %H:%M').replace(tzinfo=MSK) + LATE
    if row.get('expires_msk'):
        deadline = min(deadline,datetime.fromisoformat(row['expires_msk']).astimezone(MSK))
    if datetime.now(MSK) >= deadline:
        row.update(status="missed", note="срок прошёл при сборке")
        return "blocked"
    reserved = dict(row, status="publishing", creation_id=cont,
                    intent=datetime.now(MSK).isoformat(timespec="seconds"), frame_ids=ids)
    reserved.pop('note',None)
    guard.write_state(row, reserved, reserve=True)
    row.clear()
    row.update(reserved)
    try:
        # Another publisher may have posted during the reservation round trip.
        last, delay = guard.feed(call, row, tok)
        if delay or {i["id"] for i in last} != {i["id"] for i in fresh} or datetime.now(MSK) >= deadline:
            row.update(status="verify", note="окно или лента изменились, отправка отменена")
            return "blocked"
        if qa.radar(row) != hashes or cap != row["caption"]:
            row.update(status="verify",note="QC: версия изменилась перед выпуском")
            return "blocked"
        mid = call("POST", f"{ig}/media_publish", tok, once=True, creation_id=cont)["id"]
        row.update(status="verify",media_id=mid,by="cloud")
        link = call("GET", mid, tok, fields="permalink").get("permalink")
        if not link:
            row["note"] = "нет ссылки, сверить результат вручную"
            return "blocked"
        row.update(status="published", permalink=link,
                   published_at=datetime.now(MSK).isoformat(timespec="seconds"))
    except Exception:
        row.update(status="verify",note="неоднозначный результат, без повторной отправки")
        return "blocked"
    finally:
        guard.write_state(reserved, row)


def main():
    rows = json.load(open(SCHED, encoding="utf-8"))
    now = datetime.now(MSK)
    covered = sorted({r["account"] for r in rows if token_for(r["ig_id"])})
    json.dump({"heartbeat": now.isoformat(timespec="seconds"), "covered": covered, "tokens": len(TOKS), "feed_guard": "once-v1", "quality_gate": qa.VERSION},
              open(STATUS, "w"), indent=1)
    changed = []
    for row in rows:
        if row.get("status") != "scheduled" or row["account"] not in covered:
            continue
        if guard.attempted(row):
            row.update(status="verify", note="сначала проверить прежнюю попытку")
            continue
        slot = datetime.strptime(row["slot_msk"], "%Y-%m-%d %H:%M").replace(tzinfo=MSK)
        if now < slot:
            continue
        if now - slot > LATE:
            row.update(status="missed"); changed.append(row["key"]); continue
        print("публикую", row["account"], row["key"], row["slot_msk"], flush=True)
        try:
            if publish(row, token_for(row["ig_id"]), rows) in ("wait", "blocked"):
                print("  ", row["note"])
            elif row.get("permalink"):
                print("  ГОТОВО")
            else:
                print("  проверка выхода")
        except guard.Unsafe as e:
            row.update(status="verify" if guard.attempted(row) else "blocked", note=str(e))
            print("  проверка:",row["note"])
        except Exception as e:
            row["errors"] = row.get("errors", 0) + 1
            row["error"] = type(e).__name__
            if guard.attempted(row):
                row["status"] = "verify"
            elif row["errors"] >= 3 or row.get("status") == "publishing":
                row["status"] = "blocked"
            print("  ОШИБКА", row["error"])
        changed.append(row["key"])
    json.dump(rows, open(SCHED, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("покрыто облаком:", covered)


if __name__ == "__main__":
    main()
