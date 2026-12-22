#!/usr/bin/env bash
# Перезапуск цепочки с ноутбука: в pub/restart.txt пишется id запуска, который надо сменить (новый код workflow/секреты).
if [ "$(tr -d '[:space:]' < pub/restart.txt 2>/dev/null)" = "$GITHUB_RUN_ID" ]; then echo "перезапуск по restart.txt"; kill "$PPID"; exit 0; fi
# Сохраняет статусы облака в main, не теряя строк, дописанных ноутбуком.
cp pub/schedule.json /tmp/s.json; cp pub/cloud_status.json /tmp/c.json
for i in 1 2 3 4 5 6; do
  git fetch -q --depth=1 origin main && git reset -q --hard origin/main
  python - <<'PY'
import json
mine = {r["key"]: r for r in json.load(open("/tmp/s.json", encoding="utf-8"))}
cur = json.load(open("pub/schedule.json", encoding="utf-8"))
out = []
for r in cur:
    m = mine.get(r["key"])
    # Only import pre-send notes/holds for the identical scheduled job.
    # Reservations and receipts use their own CAS, never replay them from /tmp.
    mutable = {"note", "status", "errors", "error"}
    take = (m and m != r and r.get("status") == "scheduled"
            and m.get("status") in {"scheduled", "blocked", "missed", "verify"}
            and all(r.get(k) == m.get(k) for k in (r.keys() | m.keys()) - mutable)
            and m.get("errors", 0) >= r.get("errors", 0))
    out.append(m if take else r)
json.dump(out, open("pub/schedule.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
PY
  cp /tmp/c.json pub/cloud_status.json
  git add pub/schedule.json pub/cloud_status.json
  git diff --cached --quiet && exit 0
  git commit -qm "IG publish: статус" && git push -q origin HEAD:main && exit 0
  sleep 7
done
