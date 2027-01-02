"""One persistent reservation per feed send. Never store Graph media URLs or tokens."""
import concurrent.futures
import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

SCHEDULE = 'pub/schedule.json'
PENDING = {'publishing', 'verify', 'intent'}
ATTEMPT = ('creation_id', 'media_id', 'intent', 'attempt_id', 'permalink', 'publishing', 'verify')
MSK = timezone(timedelta(hours=3))


class Unsafe(Exception):
    pass


def norm(s):
    return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', s or '').casefold())


def asset(u):
    p = urllib.parse.urlsplit(u)
    a = urllib.parse.unquote(p.path)
    if p.hostname == 'raw.githubusercontent.com':
        a = re.sub(r'^/akm-agency/akm-ig-radar/[^/]+/', '/akm-ig-radar/', a)
    return a


def attempted(row):
    return any(row.get(k) for k in ATTEMPT)


def same_caption(a, b):
    a, b = norm(a), norm(b)
    return bool(a and b and (a == b or (min(len(a),len(b)) >= 120 and a[:120] == b[:120])))


def unique(row, rows):
    if row.get('approved') is False or attempted(row) or row.get('status') != 'scheduled':
        raise Unsafe('не отправлять повторно или без согласования')
    if sum(t['key'] == row['key'] for t in rows) != 1:
        raise Unsafe('ключ отсутствует или повторяется')
    paths = {asset(u) for u in row['urls']}
    if not paths or len(paths) != len(row['urls']):
        raise Unsafe('повтор карточки внутри комплекта')
    for t in rows:
        if t['key'] == row['key']:
            continue
        state = t.get('status')
        if state not in PENDING | {'scheduled','published'} and not attempted(t):
            continue
        same = t.get('account') == row['account'] or t.get('ig_id') == row['ig_id']
        if same and t.get('slot_msk') == row['slot_msk'] and not (state == 'cancelled' and not attempted(t)):
            raise Unsafe('занятый слот')
        if paths.intersection(asset(u) for u in t.get('urls', [])):
            raise Unsafe('совпадает файл в журнале или очереди')
        if row.get('frame_ids') and set(row['frame_ids']).intersection(t.get('frame_ids', [])):
            raise Unsafe('повтор JPG в журнале или очереди')
        if (same or len(norm(row['caption'])) >= 50) and same_caption(row['caption'],t.get('caption')):
            raise Unsafe('совпадает подпись в журнале или очереди')


def feed(call, row, tok):
    data = call('GET', str(row['ig_id'])+'/media', tok,
                fields='id,caption,timestamp,permalink,media_product_type,media_type,media_url', limit=50)
    if not isinstance(data.get('data'), list):
        raise ValueError('нет данных ленты')
    now = datetime.now(timezone.utc)
    delay = False
    for it in data['data']:
        if not it.get('id') or not it.get('timestamp'):
            raise ValueError('неполный ответ ленты')
        if same_caption(row['caption'], it.get('caption')):
            raise Unsafe('совпадает подпись в ленте, требуется проверка')
        ts = datetime.fromisoformat(it['timestamp'].replace('Z','+00:00'))
        gap = 15 if it.get('media_product_type') == 'REELS' else 115
        delay |= now-ts < timedelta(minutes=gap)
    return data['data'], delay


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def download(url):
    p = urllib.parse.urlsplit(url)
    host = p.hostname or ''
    if (p.scheme != 'https' or p.port not in (443,None) or p.username or
        not (host in ('akm-agency.github.io','raw.githubusercontent.com') or
             host.endswith(('.cdninstagram.com','.fbcdn.net','.instagram.com')))):
        raise ValueError('неизвестный источник карточки')
    with urllib.request.build_opener(NoRedirect).open(url, timeout=12) as res:
        data = res.read(10000001)
    if not 0 < len(data) <= 10000000:
        raise ValueError('ошибка размера')
    return data


def thumbs(blobs):
    buf = struct.pack('>I',len(blobs)) + b''.join(struct.pack('>I',len(b))+b for b in blobs)
    out = subprocess.run(['java','-Djava.awt.headless=true','-Xmx512m',
                          str(Path(__file__).with_name('Thumbs.java'))],
                         input=buf, capture_output=True, check=True, timeout=45).stdout
    if len(out) != 2000*len(blobs):
        raise ValueError('не все изображения прочитаны')
    return [out[i:i+2000] for i in range(0,len(out),2000)]


def features(pic):
    # Compare gradients inside the photo, leaving the layout, text and borders out.
    parts = []
    for y0 in (11,14,17,20,23):
        v = [pic[i+1]-pic[i] for y in range(y0,y0+16)
             for i in range(40*y+7,40*y+32)]
        scale = math.sqrt(sum(x*x for x in v))
        if scale > 130:
            parts.append([x/scale for x in v])
    return parts


def similar(a, b, fa, fb):
    if sum(abs(x-y) for x,y in zip(a,b)) < 2000*2:
        return True
    return any(sum(x*y for x,y in zip(u,v)) > .946 for u in fa for v in fb)


def visual(call, row, tok, items, *, expected):
    urls = list(row['urls'])
    used = []
    for it in items:
        if it.get('media_product_type') == 'REELS' or it.get('media_type') == 'VIDEO':
            continue
        if it.get('media_type') not in ('IMAGE','CAROUSEL_ALBUM'):
            raise ValueError('нет формата')
        u = it.get('media_url')
        if not u and it.get('media_type') == 'CAROUSEL_ALBUM':
            u = call('GET', it['id']+'/children',tok,fields='media_url',limit=1)['data'][0]['media_url']
        if not u:
            raise ValueError('нет обложки')
        used.append(u)
        if len(used) >= 12:
            break
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        blobs = list(pool.map(download,urls+used))
    hashes = [hashlib.sha256(b).hexdigest() for b in blobs[:len(urls)]]
    if len(expected)!=len(hashes):
        raise Unsafe('QC: неполный набор кадров')
    for n,(actual,reviewed) in enumerate(zip(hashes,expected),1):
        if actual!=reviewed:
            raise Unsafe(f'QC: изменён слайд {n}')
    ids = [h[:24] for h in hashes]
    if row.get('frame_ids') and ids != row['frame_ids']:
        raise Unsafe('карточки изменены после согласования')
    pics = thumbs(blobs)
    vectors = list(map(features,pics))
    for i in range(len(urls)):
        for j in range(i+1,len(pics)):
            if similar(pics[i],pics[j],vectors[i],vectors[j]):
                raise Unsafe('повтор фото в ленте или в карусели')
    return ids


def write_state(expected, updated, *, reserve=False):
    """CAS via a non-forced fast forward. No token handling, no edits to the checkout.
    Before sending, a lost push reply is indistinguishable from a lost race. Stop.
    A lost receipt leaves a durable publishing reservation, never a new attempt.
    """
    def git(*args, data=None, env=None):
        return subprocess.run(['git', *args], input=data, capture_output=True,
                              check=True,timeout=35,env=env).stdout.strip()
    for attempt in range(3):
        git('fetch','-q','--depth=1','origin','refs/heads/main')
        base = git('rev-parse','FETCH_HEAD').decode()
        rows = json.loads(git('show',base+':'+SCHEDULE))
        current = [i for i,t in enumerate(rows) if t.get('key') == expected['key']]
        if len(current)!=1 or rows[current[0]] != expected:
            raise Unsafe('строка изменилась, отправка запрещена')
        if reserve:
            unique(dict(expected, frame_ids=updated['frame_ids']), rows)
            if expected.get('approved') is True:
                import quality_gate as qa
                if git("show",base+":pub/feed_reviews.json") != qa.REGISTRY.read_bytes().strip():
                    raise Unsafe("QC: реестр изменился, нужна новая сверка")
        rows[current[0]] = updated
        raw = json.dumps(rows,ensure_ascii=False,indent=1).encode()
        with tempfile.TemporaryDirectory() as work:
            env = dict(os.environ,GIT_INDEX_FILE=os.path.join(work,'index'))
            git('read-tree',base,env=env)
            blob = git('hash-object','-w','--stdin',data=raw).decode()
            git('update-index','--cacheinfo','100644,'+blob+','+SCHEDULE,env=env)
            tree = git('write-tree','--missing-ok',env=env).decode()
            if git('diff-tree','--no-commit-id','--name-only','-r',base,tree).decode()!=SCHEDULE:
                raise Unsafe('постороннее изменение')
            oid = git('commit-tree',tree,'-p',base,'-m','IG feed: '+('reserve' if reserve else 'receipt')).decode()
        try:
            git('push','-q','origin',oid+':refs/heads/main')
            return
        except subprocess.CalledProcessError:
            if attempt==2:
                raise
    raise Unsafe('не удалось подтвердить запись')
