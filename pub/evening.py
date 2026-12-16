"""Read-only check for the AKM Dec 16 run. No uploads or publishing."""
import datetime as dt, json
from pathlib import Path
from publish import token_for
if dt.datetime.now(dt.timezone.utc)<dt.datetime(2026,12,17,tzinfo=dt.timezone.utc):
    a=json.loads(Path('pub/igids.json').read_text())
    print('Active accounts:', sum(bool(token_for(i)) for i in a.values()),flush=True)
