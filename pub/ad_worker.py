"""One finite campaign. All clocks UTC internally. The main carousel queue is read-only."""
import base64, hashlib, json, os, re, sys, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
import requests
from nacl.secret import SecretBox
import publish

REPO = 'akm-agency/akm-ig-radar'
REF = 'codex/reels-20261212'
BASE = 'https://api.github.com/repos/' + REPO + '/'
IDS = json.loads(Path(__file__).with_name('igids.json').read_text())
UTC = timezone.utc
MSK = timezone(timedelta(hours=3))
GAP = timedelta(minutes=125)
END = datetime(2026,12,17,tzinfo=UTC)
FIELDS = 'username,timestamp,permalink,caption,media_product_type'
def now():
    return datetime.now(UTC)

def slot(r):
    return datetime.strptime(r['slot_msk'],'%Y-%m-%d %H:%M').replace(tzinfo=MSK)

def gh(path, data=None, optional=False, raw=False):
    h={'Authorization':'Bearer '+os.environ['GH_TOKEN']}
    if raw: h['Accept']='application/vnd.github.raw+json'
    r=requests.request('GET' if data is None else 'PUT',BASE+path,json=data,headers=h,timeout=60,allow_redirects=False)
    if optional and r.status_code==404: return None
    r.raise_for_status()
    return r.content if raw else r.json()

def read(name,optional=False):
    doc=gh('contents/pub/ad12.'+name+'?ref='+REF,optional=optional)
    if doc is None: return None, None
    return json.loads(box.decrypt(base64.b64decode(doc['content']))),doc['sha']

def write(name,value,sha=None):
    data=dict(branch=REF,message='Reels 12 Dec • '+name,content=base64.b64encode(box.encrypt(json.dumps(value).encode())).decode())
    if sha: data['sha']=sha
    return gh('contents/pub/ad12.'+name,data)['content']['sha']

def media(asset):
    parts=[]
    for oid in asset['chunks']:
        if not re.fullmatch('[a-f0-9]{40}',oid): raise ValueError()
        parts.append(box.decrypt(gh('git/blobs/'+oid,raw=True)))
    data=b''.join(parts)
    if hashlib.sha256(data).hexdigest()!=asset['sha256']: raise ValueError('Video checksum')
    return data

def feed(a,tok):
    since=int(datetime(2026,12,10,tzinfo=UTC).timestamp())
    doc=publish.call('GET', IDS[a]+'/media', tok, fields=FIELDS, since=since, limit=100)
    if doc.get('paging',{}).get('next'): raise ValueError('Truncated feed')
    if any(r.get('username','').lower()!=a for r in doc['data']): raise ValueError('Wrong feed')
    return doc['data']

def normalize(s):
    return ' '.join((s or '').split()).casefold()

def matches(asset,posts):
    start=asset['since']
    return [p for p in posts if p['media_product_type']=='REELS' and
            datetime.fromisoformat(p['timestamp']).timestamp()>=start and
            normalize(p.get('caption'))==normalize(asset['caption'])]

def free(a,posts,fixed,current):
    if any(current-datetime.fromisoformat(r['timestamp'])<GAP for r in posts): return False
    for r in fixed:
        if r['account']!=a or r['status'] not in ('scheduled','hold','publishing','pending'): continue
        if -GAP <= slot(r)-current <= GAP: return False
    return True

def meta_post(a,tok,edge,**data):
    # Never retry a write after a lost response.
    res=requests.post(publish.API+'/'+IDS[a]+'/'+edge,headers={'Authorization':'Bearer '+tok},
                      data=data,timeout=65,allow_redirects=False)
    res.raise_for_status()
    mid=res.json()['id']
    if not re.fullmatch('[0-9]+',mid): raise ValueError()
    return (mid,res.json().get('uri')) if edge=='media' else mid

def prepare(a,tok,asset):
    body=media(asset)
    cid,uri=meta_post(a,tok,'media',media_type='REELS',caption=asset['caption'],share_to_feed='true',upload_type='resumable')
    u=urlsplit(uri or '')
    if u.scheme!='https' or u.netloc!='rupload.facebook.com' or u.path.rsplit('/',1)[-1]!=cid: raise ValueError('Upload address')
    reply=requests.post(uri,headers={'Authorization':'OAuth '+tok,'offset':'0','file_size':str(len(body)),
                                   'Content-Type':'application/octet-stream'},data=body,timeout=150,allow_redirects=False)
    if not reply.ok or reply.json().get('success') is not True: raise ValueError('Transfer failed')
    return cid

def confirm(rec,p):
    if not re.fullmatch(r'https://(?:www\.)?instagram\.com/(?:p|reel)/[\w-]+/?',p['permalink']): raise ValueError()
    rec.update(state='verified',media_id=p['id'],link=p['permalink'],published=p['timestamp'])

def decide(rec,asset,posts):
    found=matches(asset,posts)
    if rec.get('media_id'): found=[p for p in found if str(p['id'])==str(rec['media_id'])]
    if rec.get('link'): found=[p for p in found if p['permalink'].rstrip('/')==rec['link'].rstrip('/')]
    if len(found)==1 and (normalize(asset['caption']) or rec.get('media_id') or rec.get('link')):
        confirm(rec,found[0])
        return False
    if found or rec.get('media_id') or rec.get('link') or rec.get('state') in ('intent','review','verified'):
        rec['state']='review'
        return False
    return True

def fixed_rows():
    return plan['fixed']+json.loads(gh('contents/pub/schedule.json?ref=main',raw=True))

def step(a,rows,tok):
    posts=feed(a,tok)
    pending=[]
    for row in rows:
        rec=ledger[row['key']]
        if rec['state']=='verified': continue
        asset=plan['assets'][row['video']]
        if decide(rec,asset,posts): pending.append(row)
        elif rec['state']=='review': return
    if not pending: return
    row=pending[0]
    rec=ledger[row['key']]
    asset=plan['assets'][row['video']]
    if slot(row)>now() or not free(a,posts,fixed_rows(),now()): return
    if not rec.get('container'):
        quota=publish.call('GET',IDS[a]+'/content_publishing_limit',tok,fields='quota_usage,config')['data'][0]
        if quota['quota_usage']>=quota['config']['quota_total']: return
        rec['container']=prepare(a,tok,asset)
        return
    state=publish.call('GET',rec['container'],tok,fields='status_code')['status_code']
    if state in ('ERROR','EXPIRED'):
        rec.pop('container')
        rec['failed']=rec.get('failed',0)+1
        if rec['failed']>=2: rec['state']='review'
        return
    if state=='PUBLISHED':
        rec['state']='review'
        return
    if state!='FINISHED': return
    posts=feed(a,tok)
    if not decide(rec,asset,posts) or not free(a,posts,fixed_rows(),now()) or now()>=END: return
    rec['state']='intent'
    checkpoint()
    rec['media_id']=meta_post(a,tok,'media_publish',creation_id=rec['container'])
    checkpoint()

def checkpoint():
    global sha
    sha=write('ledger',ledger,sha)

def validate(plan):
    rows=plan['rows']
    if len(rows)!=126 or len(set(r['key'] for r in rows))!=126 or len(plan['assets'])!=14: raise ValueError()
    for a in IDS:
        batch=[r for r in rows if r['account']==a]
        if len(batch)!=len({r['video'] for r in batch}) or len(batch)!=(14 if a in ('firstandlastdrink','spottedhollywood') else 7): raise ValueError()
        if not all(r['video'] in plan['assets'] and r['key']==a+'/tg-'+r['video'] for r in batch): raise ValueError()
        for r in batch: slot(r)
    if len(IDS)!=16: raise ValueError()

def main():
    global box,plan,ledger,sha
    if os.environ['GITHUB_REPOSITORY']!=REPO or os.environ['GITHUB_REF_NAME']!=REF: raise ValueError()
    box=SecretBox(base64.b64decode(os.environ.pop('AD_KEY')))
    plan,_=read('stage')
    validate(plan)
    active,_=read('active',True)
    if active is None:
        for asset in plan['assets'].values(): media(asset)
        for a,ig in IDS.items():
            tok=publish.token_for(ig)
            if not tok or not feed(a,tok): raise ValueError('Missing feed')
        fixed_rows()
        if not read('ready',True)[0]: write('ready',{'verified':True})
        print('16 accounts and 14 video checksums verified',flush=True)
        for _ in range(90):
            active,_=read('active',True)
            if active: break
            time.sleep(10)
        if not active: raise RuntimeError('Handoff incomplete')
    if active['batch']!=plan['batch']: raise ValueError()
    ledger,sha=read('ledger',True)
    if ledger is None:
        ledger=active['receipts']
        checkpoint()
    if len(ledger)!=126: raise ValueError()
    if all(v['state']=='verified' for v in ledger.values()): return
    jobs={a:sorted([r for r in plan['rows'] if r['account']==a],key=slot) for a in IDS}
    pause={}
    stop=time.monotonic()+4.7*3600
    while now()<END and time.monotonic()<stop:
        if read('pause',True)[0]: return
        for a,rows in jobs.items():
            if time.monotonic()>=stop: break
            if pause.get(a,0)>time.time(): continue
            if not any(ledger[r['key']]['state']!='verified' and slot(r)<=now() for r in rows): continue
            before=json.dumps(ledger)
            try:
                tok=publish.token_for(IDS[a])
                if not tok: raise ValueError()
                step(a,rows,tok)
                pause[a]=time.time()+(85 if any(ledger[r['key']].get('container') and ledger[r['key']]['state']=='pending' for r in rows) else 480)
            except Exception as exc:
                print('Deferred',a,type(exc).__name__,flush=True)
                pause[a]=time.time()+900
                if any(v['state']=='intent' for v in ledger.values()): raise
            if json.dumps(ledger)!=before: checkpoint()
        count=sum(v['state']=='verified' for v in ledger.values())
        print('Verified',count,'of 126, review',sum(v['state']=='review' for v in ledger.values()),flush=True)
        if count==126: return
        time.sleep(90)
    if now()>=END: raise RuntimeError('Campaign expiry')

if __name__=='__main__':
    try: main()
    except Exception as exc:
        print('Stopped safely:',type(exc).__name__)
        sys.exit(1)
