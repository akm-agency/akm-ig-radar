"""Read-only inventory of public Instagram links. No tokens or captions in logs."""
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

START = int(datetime.fromisoformat("2026-12-11T00:00:00+02:00").timestamp())


def inventory(name, ig, token, get):
    args = dict(fields="username,timestamp,permalink,caption,media_product_type",
                limit=100, since=START)
    seen = set()
    result = []
    while True:
        page = get("GET", f"{ig}/media", token, **args)
        for row in page["data"]:
            if row.get("username","").lower() != name:
                raise ValueError("account mismatch")
            ts = datetime.fromisoformat(row["timestamp"])
            if ts.timestamp() < START:
                continue
            match = re.fullmatch(r"https://(?:www\.)?instagram\.com/(?:p|reel)/([\w-]+)/?", row.get("permalink",""))
            if not match:
                raise ValueError("invalid link")
            reel = row.get("media_product_type") == "REELS"
            caption = " ".join((row.get("caption") or "").split())
            digest = hashlib.sha256(caption.encode()).hexdigest() if reel and caption else "-"
            result.append([name, ts.astimezone(timezone.utc).isoformat(), "R" if reel else "P", match[1], digest])
        if not page.get("paging",{}).get("next"):
            return result
        cursor = page["paging"]["cursors"]["after"]
        if cursor in seen or len(seen) >= 5:
            raise ValueError("incomplete feed")
        seen.add(cursor)
        args["after"] = cursor


def main():
    import publish
    accounts = json.loads(Path(__file__).with_name("igids.json").read_text())
    failed = 0
    for name, ig in accounts.items():
        try:
            token = publish.token_for(ig)
            if not token:
                raise ValueError("no coverage")
            rows = inventory(name, ig, token, publish.call)
            for item in rows:
                print("IG_AUDIT", *item)
            print("IG_READ", name, len(rows), flush=True)
        except Exception as exc:
            print("IG_SKIP", name, type(exc).__name__, flush=True)
            failed += 1
    return int(failed > 0)


if __name__ == "__main__":
    raise SystemExit(main())
