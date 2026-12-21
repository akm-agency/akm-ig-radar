from datetime import datetime, timezone, timedelta
from pathlib import Path
import tempfile, io, contextlib, unittest, json
from unittest.mock import patch
from pulse import Pulse, parse, minute, match_window, rate, MSK
import trends

T=datetime(2026,12,21,17,0,tzinfo=timezone.utc)
one={'alpha':{'group':'Ниша','pages':[]}}
def media(key, stamp, l=12, c=3, fmt='IMAGE', cap='private sample text'):
    return dict(id=str(key),media_type=fmt, media_product_type="FEED",
                timestamp=stamp.isoformat(), like_count=l,comments_count=c,
                caption=cap,permalink='https://www.instagram.com/p/'+str(key)+'/?discard=1')

def simulate(count=5, step=60, l=40,c=7, base=10, fmt='IMAGE', miss=False):
    st={}
    for i in range(count, -1, -1):
        a=T-timedelta(days=i)
        key='test'+str(i)
        p=Pulse(st,one,a+timedelta(minutes=60))
        p.observe('alpha',[media(key,a,None if miss and not i else 10,3,fmt if i else 'IMAGE')])
        p=Pulse(p.report(),one,a+timedelta(minutes=(60+step if i else 120)))
        p.observe('alpha',[media(key,a,10+base if i else l,5 if i else c,fmt if i else 'IMAGE')])
        st=p.report()
    return st['signals'][0]

class Check(unittest.TestCase):
    def test_slide_pass(self):
        r=simulate()
        self.assertEqual((r['status'],r['likes']['x'],r['likes']['n']),('confirmed',3,5))
        self.assertEqual(r['format'],'photo')
    def test_no_rounding(self):
        self.assertEqual(simulate(l=39)['status'],'measured')
    def test_low_volume(self):
        self.assertEqual(simulate(count=4)['status'],'measured')
        self.assertNotIn('x',simulate(base=0)['likes'])
        self.assertEqual(simulate(l=11,c=12)['status'],'measured')
    def test_no_mix(self):
        for fmt in ['CAROUSEL_ALBUM','VIDEO']:
            self.assertEqual(simulate(fmt=fmt)['likes']['n'],0)
        self.assertEqual(simulate(step=120)['likes']['n'],0)
    def test_hidden(self):
        q=simulate(miss=True,c=25)
        self.assertEqual(q['status'],'confirmed')
        self.assertNotIn('delta',q['likes'])
        self.assertEqual(q['comments']['delta'],22)
        self.assertIsNone(rate([0,5],[90,2],1))
    def test_single(self):
        p=Pulse({},one,T)
        p.observe('alpha',[media('news',T-timedelta(hours=2),500)]+[media('past'+str(i),T-timedelta(days=2+i)) for i in range(5)])
        t=p.report()
        self.assertEqual(t['signals'][0]['status'],'watch')
        self.assertNotIn('private sample text',json.dumps(t))
        self.assertNotIn('discard',json.dumps(t))
        self.assertFalse(Pulse(t,one,T+timedelta(hours=7)).report()['signals'])
        self.assertFalse(Pulse(t,one,T+timedelta(days=15)).report()['samples'])
    def test_sales_copy(self):
        for caption in ("Tickets for #MainEvent are ON SALE now!", "Get your tickets now",
                        "Watch the replay on PPV!", "Tickets available now"):
            self.assertFalse(parse(media("sale1",T,cap=caption)))
        self.assertTrue(parse(media("news1",T,cap="Prices of tickets for last night's game doubled.")))

    def test_skip(self):
        self.assertFalse(parse(media('xyzz',T,cap='#ad promo')))
        self.assertFalse(parse(media('xyzz',T,l=None,c=None)))
        self.assertFalse(parse({**media('xyzz',T),'permalink':'https://example.org/p/xyzz/'}))
        p=Pulse({},one,T)
        p.observe('alpha',[media('test',T+timedelta(minutes=30)),media('abcd',T-timedelta(hours=24)),{'id':'noise'}])
        self.assertEqual(len(p.report()['samples']),0)
    def test_repeat(self):
        p=Pulse({},one,T);m=media('zzzz',T-timedelta(hours=1))
        p.observe('alpha',[m,m]);p.observe('alpha',[m])
        self.assertEqual(len(p.report()['samples'][0][-1]),1)
        p=Pulse(p.report(),one,T+timedelta(minutes=90));p.observe('alpha',[m])
        self.assertEqual(p.report()['signals'],[])
    def test_cursor(self):
        state={};seen=set(); pages={str(i):{'group':'Ниша'if i<37 else 'Общие'} for i in range(103)}
        for i in range(103):
            p=Pulse(state,pages,T+timedelta(minutes=i*90))
            a=p.order(50)
            self.assertEqual(len(a),50)
            k=a[0][0];p.tried(k);seen.add(k);state=p.report()
        self.assertEqual(len(seen),103)
        self.assertEqual(state['unique_read_24h'],0)
    def test_dedicated_recheck(self):
        p=Pulse({},dict(one,b={},c={},d={}),T)
        p.tried('alpha');p.tried('b')
        p.hot['alpha']=p.t+300
        z=Pulse(p.report(),p.comps,T+timedelta(minutes=90))
        self.assertEqual(z.order(1)[0][0],'alpha')
    def test_stop(self):
        orig=trends.USAGE[0]
        try:
            trends.USAGE[0]=80
            with patch.object(trends,'senders',return_value=[('stub','dummy')]),patch('urllib.request.urlopen',side_effect=AssertionError):
                z=Pulse({},one,T)
                self.assertEqual(trends.competitor_trends(dict(competitors=one),T,z),([],0))
                self.assertEqual(z.report()['tried'],{})
        finally:trends.USAGE[0]=orig
    def test_workflow_no_new_io(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);status=root/'trends_status.json';out=root/'trends.json'
            out.write_text('[]')
            (root/'trends_sources.json').write_text(json.dumps({'competitors':one,'niche':{}}))
            sample=media('test1',datetime.now(timezone.utc)-timedelta(hours=3))
            with patch.multiple(trends,HERE=root,OUT=out,STATUS=status,TOKS=['unused'],ERR=[],SND=[]),patch.object(trends,'senders',return_value=[('stub','dummy')]),patch.object(trends,'gget',return_value={'business_discovery':{'media':{'data':[sample]}}}) as get,patch.object(trends,'news',return_value=[]),contextlib.redirect_stdout(io.StringIO()):
                trends.main()
                self.assertEqual(get.call_count,1)
                self.assertEqual(json.loads(status.read_text())['pulse']['unique_read_24h'],1)
                self.assertNotIn('dummy',status.read_text())
                self.assertNotIn('private sample',status.read_text())
                self.assertEqual(out.read_text(),'[]')
                self.assertEqual(len(list(root.iterdir())),3)

if __name__=='__main__':unittest.main()