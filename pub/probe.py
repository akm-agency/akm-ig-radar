"""Какой токен из GRAPH_TOKENS может публиковать в каждый наш канал. Токены не печатаются."""
import json, os, re, urllib.request, urllib.parse
API = "https://graph.facebook.com/v21.0"
toks = [t for t in re.split(r"[,\s]+", os.environ.get("GRAPH_TOKENS", "")) if t.strip()]
ids = json.load(open("pub/igids.json"))
def get(path, tok, **p):
    p["access_token"] = tok
    try:
        with urllib.request.urlopen(f"{API}/{path}?" + urllib.parse.urlencode(p), timeout=30) as r:
            return json.load(r)
    except Exception as e:
        return {"error": type(e).__name__}
out = {"tokens": len(toks), "accounts": {}}
for acc, ig in ids.items():
    hit = None
    for i, t in enumerate(toks):
        if get(ig, t, fields="username").get("username"):
            lim = get(f"{ig}/content_publishing_limit", t, fields="quota_usage")
            hit = {"token_index": i, "publish": "data" in lim}
            break
    out["accounts"][acc] = hit
json.dump(out, open("pub/probe_result.json", "w"), indent=1)
print(json.dumps(out, indent=1))
