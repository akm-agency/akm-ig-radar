"""Check public recent Reels against four approved caption fingerprints. Read only."""
from publish import call,token_for
import re,json,datetime as dt
from hashlib import sha256
from pathlib import Path
if dt.datetime.now(dt.timezone.utc)>=dt.datetime(2026,12,17,tzinfo=dt.timezone.utc):raise SystemExit(0)
wanted=['08d343d22ed504b5b857c588563b760078979051e094a09518e1215ea41e3dd1', '0ea4e2a8e15d813c45ac5668a159b45d96bae2182606b5adc5a450f195dd50b0', '353df7f51cdd852a22d60446453bd92563516e01db7b7df0f56b30e7bc9ab992', '471e8601591aa756823d5db0f240d225363c818fa912ea796a112c2c27c59bd3', '4b82f2665a576bfe038c1e0e3544d20d1e6bb082cba680b88822958a64607968', '5de9ba680adf931925f997fbb1154614e0b0d91a93050cb7d040e31d6a0ff6ac', '6a8cd550570464c53047f3783b39517109a750d10bfa1570ea3e03eb52c1a975', '6b3fc6fbc9fa4e901c044c334644a2e6146430825794ccdd9d63c04111960ee1', '6b7e0dd82b9f2d544acd5f6560bcdfe5da2973661dd120d9bb8f0bda051719e0', '739239d5f1d2ca58523a04a6284fcb7bf57ecc53d35048952030f2b31a43f78b', '8c1cd8821016dbd3b45455d9ed2ffd646b102788cc9348ba3510aeb302fc53e1', '959e600762e2ee1deccff6b128d02855a088128fb883af45af9118b5dd8c6b8a', '9b28bd767289744d987298fb787da2de25a1e8b5a4fb33502a74a6745d785a3f', 'ac6baa6862a657d32d0c7bc1382ee57cdd414a83a92689d5526a37782e6b5257', 'b6b56f25768dc2ee361a6448246df239267c3dcb3c70441d3a7a238958cf1f82', 'bfadeab2c6ca4fb351a2ddffe03b2e05230da788e627129a2a7ca1e882ba98e6', 'c5d84946418aba3df4b35a79d463362fab298dd56f79dad9ac60ffbd14fbcfa9', 'e0582772bd8ac2d0a8205276e1dc1ac2210f896560351d1d704efc61625512e5', 'e27a68faa7062ee7ef4b72fc4d541f7e5a3faa7535482c98d9b72780ae276a22', 'e3eec7ff6441430328aa8a351d2d42f5f45e991dcb444167161c9727fa59c5ec', 'ebc1fe2ecf15143e2998c02271194019a8c0c5ec2c65c35cfc7d9827df549600', 'edc7bf1b9ce5283d9fc4bc08710ad243b76bc882a8f075bf421aba122a24c097']
caps=['64d1ce2e4c49345033f14313f7b83b6373417cff3b45cc327152cde7931aba0e', '81bbf4d736ae348b3e9da6646e43532785faadc37f73018bf85b3f05f4686e54', '8954798bcc5d34f0ad94843c1bb12cf5a2df9d9f3e11932ce541829ce02b499e', 'f74ce459050247155a7ede60e7329f8eba74e559b23c1da71ec648e2908c0cd8']
names={sha256(u.encode()).hexdigest():u for u in re.findall('[a-z0-9_.]{3,30}',Path('pulse/cloud.html').read_text().lower())}
ig=json.load(open('pub/igids.json'))['rocksfalls']
tok=token_for(ig)
for n,h in enumerate(wanted):
 if h not in names:continue
 u=names[h]
 try:
  g=call('GET',ig,tok,fields='business_discovery.username('+u+'){username,media.limit(24){caption,media_type,timestamp,permalink}}')['business_discovery']
  if g['username'].lower()!=u: continue
  entries=g['media']['data']
  print('CHECKED',n,len(entries))
  for item in entries:
   sig=sha256(' '.join((item.get('caption') or '').split()).encode()).hexdigest()
   link=item.get('permalink','')
   if sig in caps and item.get('media_type')=='VIDEO' and re.fullmatch(r'https://(www[.])?instagram[.]com/(reel|p)/[a-zA-Z0-9_-]+/?',link):
    tm=dt.datetime.fromisoformat(item['timestamp'])
    print('FOUND',n,caps.index(sig),tm.isoformat(),link)
 except Exception as e:print('SKIP',n,type(e).__name__)
