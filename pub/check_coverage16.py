"""Compare only the requested handles with managed pages. No uploads."""
from publish import call,TOKS,GErr
from hashlib import sha256
from collections import Counter
import datetime as dt
if dt.datetime.now(dt.timezone.utc)>=dt.datetime(2026,12,17,tzinfo=dt.timezone.utc):raise SystemExit(0)
wanted={'8c1cd8821016dbd3b45455d9ed2ffd646b102788cc9348ba3510aeb302fc53e1', 'b6b56f25768dc2ee361a6448246df239267c3dcb3c70441d3a7a238958cf1f82', 'e3eec7ff6441430328aa8a351d2d42f5f45e991dcb444167161c9727fa59c5ec', 'edc7bf1b9ce5283d9fc4bc08710ad243b76bc882a8f075bf421aba122a24c097', '739239d5f1d2ca58523a04a6284fcb7bf57ecc53d35048952030f2b31a43f78b', 'ac6baa6862a657d32d0c7bc1382ee57cdd414a83a92689d5526a37782e6b5257', '4b82f2665a576bfe038c1e0e3544d20d1e6bb082cba680b88822958a64607968', '959e600762e2ee1deccff6b128d02855a088128fb883af45af9118b5dd8c6b8a', '5de9ba680adf931925f997fbb1154614e0b0d91a93050cb7d040e31d6a0ff6ac', '6b7e0dd82b9f2d544acd5f6560bcdfe5da2973661dd120d9bb8f0bda051719e0', 'e0582772bd8ac2d0a8205276e1dc1ac2210f896560351d1d704efc61625512e5', '471e8601591aa756823d5db0f240d225363c818fa912ea796a112c2c27c59bd3', 'bfadeab2c6ca4fb351a2ddffe03b2e05230da788e627129a2a7ca1e882ba98e6', '08d343d22ed504b5b857c588563b760078979051e094a09518e1215ea41e3dd1', '9b28bd767289744d987298fb787da2de25a1e8b5a4fb33502a74a6745d785a3f', '6b3fc6fbc9fa4e901c044c334644a2e6146430825794ccdd9d63c04111960ee1', 'e27a68faa7062ee7ef4b72fc4d541f7e5a3faa7535482c98d9b72780ae276a22', 'c5d84946418aba3df4b35a79d463362fab298dd56f79dad9ac60ffbd14fbcfa9', 'ebc1fe2ecf15143e2998c02271194019a8c0c5ec2c65c35cfc7d9827df549600', '0ea4e2a8e15d813c45ac5668a159b45d96bae2182606b5adc5a450f195dd50b0', '6a8cd550570464c53047f3783b39517109a750d10bfa1570ea3e03eb52c1a975', '353df7f51cdd852a22d60446453bd92563516e01db7b7df0f56b30e7bc9ab992'}
stats=Counter()
found=set()
seen=set()
for token in TOKS:
 for endpoint,fields in [('me/assigned_instagram_accounts','id,username'),('me/accounts','instagram_business_account{id,username}'),('me','id,username')]:
  try:
   r=call('GET',endpoint,token,fields=fields,**({'limit':100} if endpoint!='me' else {}))
  except GErr:continue
  stats[endpoint]+=1
  for a in r.get('data',[r]):
   v=a.get('instagram_business_account',a)
   if not v or 'username' not in v:continue
   h=sha256(v['username'].lower().encode()).hexdigest()
   seen.add(h)
   if h in wanted:
    try:
     if 'data' in call('GET',v['id']+'/content_publishing_limit',token,fields='quota_usage'):found.add(h)
    except GErr:pass
print('MATCHES',len(seen & wanted),len(found),len(seen),dict(stats))
for h in seen & wanted:print('MATCH',h,h in found)
