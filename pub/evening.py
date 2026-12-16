"""One approved AKM Reels batch. Keep the Drive locations and captions off the public branch."""
from pathlib import Path
import os,sys,subprocess,json,base64,hashlib,time,re,concurrent.futures,datetime as dt,urllib.parse
import requests
from cryptography.hazmat.primitives.asymmetric import rsa,padding
from cryptography.hazmat.primitives import serialization,hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from publish import token_for,call,API
PLAN_HASH="895ef6afa44b0b525603262a87f065ad829db853b08642cbca6d43d48e2ed9a9"
BR='akm-reels-20261216'
UTC=dt.timezone.utc
DEADLINE=dt.datetime(2026,12,16,23,57,tzinfo=UTC)
STATUS='pub/run16.json'
SOURCE='pub/dec16.bin'
NAMES=json.load(open('pub/igids.json'))
def now():return dt.datetime.now(UTC)
def digest(v):return hashlib.sha256(v).hexdigest()
def sig(s):return digest(' '.join((s or '').split()).encode())
def git(*opts):
 return subprocess.check_output(['git',*opts],stderr=subprocess.DEVNULL,timeout=90)
def push(data):
 Path(STATUS).write_text(json.dumps(data,indent=1,sort_keys=True))
 git('add',STATUS)
 if not git('diff','--cached','--name-only'):return
 git('-c','user.name=AKM Reels','-c','user.email=actions@users.noreply.github.com','commit','-qm','Reconcile Dec 16 Reels queue')
 for i in range(3):
  try:
   git('push','origin','HEAD:refs/heads/'+BR)
   return
  except Exception:
   git('fetch','-q','origin',BR)
   git('rebase','FETCH_HEAD')
 raise RuntimeError('state not saved')
def get_plan(data):
 key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
 data['public']=key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo).decode()
 push(data)
 for i in range(90):
  time.sleep(10)
  git('fetch','-q','origin',BR)
  try:en=git('show','FETCH_HEAD:'+SOURCE)
  except subprocess.CalledProcessError:continue
  if digest(en)==data.get('previous'):continue
  raw=AESGCM(key.decrypt(en[:256],padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()),algorithm=hashes.SHA256(),label=None))).decrypt(en[256:268],en[268:],b'AKM-20261216')
  if digest(raw)!=PLAN_HASH:raise ValueError('different batch')
  git('merge','--ff-only','FETCH_HEAD')
  data.pop('public',None)
  return json.loads(raw)
 raise TimeoutError('missing plan')
def latest(u):
 return call('GET',NAMES[u]+'/media',tokens[u],fields='id,username,timestamp,permalink,media_product_type,caption',limit=50)['data']
def match(feed,r):
 for item in feed:
  if item.get('username','').lower()!=r['account']:raise ValueError('account mismatch')
  if item.get('media_product_type')=='REELS' and sig(item.get('caption'))==sig(r['caption']):
   link=item.get('permalink','')
   if not re.fullmatch(r'https://(www\.)?instagram\.com/(reel|p)/[a-zA-Z0-9_-]+/?',link):raise ValueError('no confirmed link')
   return dict(status='published',link=link,at=item['timestamp'])
def safe_feed(feed,r):
 return not any((now()-dt.datetime.fromisoformat(it['timestamp'])).total_seconds()<1200 for it in feed)
def active(r,slots):
 return not any(x['account']==r['account'] and x.get('status') in ('scheduled','publishing','approved') and abs((dt.datetime.strptime(x['slot_msk'],'%Y-%m-%d %H:%M').replace(tzinfo=dt.timezone(dt.timedelta(hours=3)))-now()).total_seconds())<22*60 for x in slots)
def fetch_media(r):
 assert re.fullmatch('[A-Za-z0-9_-]{10,80}',r['video'])
 f=Path(os.environ['RUNNER_TEMP'])/(r['key']+'.mp4')
 if not f.exists() or digest(f.read_bytes())!=r['sha256']:
  doc=requests.get('https://drive.google.com/uc',params={'export':'download','id':r['video']},timeout=50)
  if doc.status_code!=200 or digest(doc.content)!=r['sha256']:raise ValueError('media mismatch')
  f.write_bytes(doc.content)
 return f.read_bytes()
def post(path,token,**p):
 res=requests.post(API+'/'+path,headers={'Authorization':'Bearer '+token},data=p,allow_redirects=False,timeout=40)
 if not res.ok:
  err=res.json().get('error',{});raise RuntimeError('Graph '+str(err.get('code'))+'/'+str(err.get('error_subcode')))
 return res.json()
def prep(r):
 u=r['account']
 try:
  feed=latest(u);seen=match(feed,r)
  if seen:return seen
  data=fetch_media(r)
  tok=tokens[u]
  obj=post(NAMES[u]+'/media',tok,media_type='REELS',upload_type='resumable',share_to_feed='true',caption=r['caption'])
  cid=obj['id'];url=urllib.parse.urlsplit(obj['uri'])
  if url.scheme!='https' or url.netloc!='rupload.facebook.com' or url.path.split('/')[-1]!=cid:raise ValueError('bad endpoint')
  sent=requests.post(obj['uri'],headers={'Authorization':'OAuth '+tok,'offset':'0','file_size':str(len(data)),'Content-Type':'application/octet-stream'},data=data,allow_redirects=False,timeout=100)
  if not sent.ok or not sent.json().get('success'):return dict(status='retry',note='upload '+str(sent.status_code))
  return dict(status='processing',cid=cid,note='')
 except Exception as e:return dict(status='retry',note=reason(e))
def reason(e):
 return str(e)[:46] if type(e)==RuntimeError and str(e).startswith('Graph ') else type(e).__name__
def ready(r,row):
 u=r['account']
 try:
  st=call('GET',row['cid'],tokens[u],fields='status_code')['status_code']
  if st=='FINISHED':return dict(status='scheduled',note='')
  if now().timestamp()-row['changed']>1200 and st=='IN_PROGRESS':return dict(status='retry',note='stale processing')
  if st=='PUBLISHED':return dict(status='verify')
  if st in ('ERROR','EXPIRED'):return dict(status='retry',note=st)
  return {}
 except Exception as e:return dict(note=reason(e))
def live():
 git('fetch','-q','--depth=1','--filter=blob:none','origin','main')
 return json.loads(git('show','FETCH_HEAD:pub/schedule.json'))
def main():
 if now()>=DEADLINE:return
 begin=time.monotonic()
 data={'run':os.environ['GITHUB_RUN_ID'],'status':'awaiting handoff','rows':{}}
 if Path(SOURCE).exists():data['previous']=digest(Path(SOURCE).read_bytes())
 if Path(STATUS).exists():data['rows']=json.loads(Path(STATUS).read_text())['rows']
 jobs=get_plan(data)
 assert len(jobs)==64 and set(r['account'] for r in jobs)==set(NAMES)
 assert len({r['key'] for r in jobs})==64
 rows=data['rows']
 for r in jobs:
  rows.setdefault(r['key'],dict(slot=r['slot'],status='queued',attempts=0))
 data.update(status='checking access')
 push(data)
 for u,ig in NAMES.items():
  tok=token_for(ig)
  if tok and call('GET',ig,tok,fields='username').get('username','').lower()==u:tokens[u]=tok
 data.update(active=sorted(tokens),status='running')
 for r in jobs:
  if r['account'] not in tokens:rows[r['key']]['status']='no-access'
 push(data)
 print('Covered:',len(tokens),'of',len(NAMES),flush=True)
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
  while now()<DEADLINE and time.monotonic()-begin<343*60:
   if all(a['status'] in ('published','no-access','failed') for a in rows.values()):break
   batch=[];checking=[]
   for r in jobs:
    v=rows[r['key']]
    if v['status'] in ('queued','retry'):
     if v['attempts']>=3:v.update(status='failed');continue
     if v['status']=='retry' and now().timestamp()-v.get('changed',0)<150:continue
     if len(batch)<8:batch.append(r)
    elif v['status']=='processing':checking.append(r)
   for r,result in zip(batch,pool.map(prep,batch)):
    v=rows[r['key']];v.update(result);v['attempts']+=1;v['changed']=int(time.time())
   for r,result in zip(checking,pool.map(lambda r:ready(r,rows[r['key']]),checking)):
    rows[r['key']].update(result)
   if batch or checking:push(data)
   due=[r for r in jobs if rows[r['key']]['status'] in ('scheduled','verify','publishing') and now()>=dt.datetime.fromisoformat(r['slot'])]
   if due:
    try:slots=live()
    except Exception:time.sleep(45);continue
    for r in due:
     u=r['account'];v=rows[r['key']]
     try:
      feed=latest(u);found=match(feed,r)
      if found:v.update(found);continue
      if v['status']!='scheduled':continue
      if not safe_feed(feed,r) or not active(r,slots):continue
      if now()>=DEADLINE:break
      v.update(status='publishing',intent=now().isoformat());push(data)
      if now()>=DEADLINE:break
      ret=post(NAMES[u]+'/media_publish',tokens[u],creation_id=v['cid'])
      v.update(status='verify',media_id=ret['id'])
      found=match(latest(u),r)
      if found:v.update(found)
     except subprocess.CalledProcessError:raise
     except Exception as e:v.update(note=reason(e))
     push(data)
    push(data)
   if batch or due:print('Batch state:',{s:sum(a['status']==s for a in rows.values()) for s in {v['status'] for v in rows.values()}},flush=True)
   time.sleep(7 if batch else 20 if checking else 45)
 data['status']='finished'
 for v in rows.values():
  if v['status']=='scheduled':v['status']='not-sent'
 push(data)
tokens={}
if __name__=='__main__':main()
