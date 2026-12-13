import unittest
from unittest.mock import patch
from datetime import datetime,timezone,timedelta
import ad_worker as w

T=datetime(2026,12,13,8,tzinfo=timezone.utc)
A='rocksfalls'
P={'timestamp':(T-timedelta(minutes=120)).isoformat(),'media_product_type':'REELS',
   'caption':'same   text', 'permalink':'https://www.instagram.com/reel/test/','id':'987'}
AS={'caption':'Same text','since':0}
ROW={'account':A,'key':'k','video':'v','slot_msk':'2026-12-13 09:00','status':'scheduled'}

class Tests(unittest.TestCase):
    def test_gap(self):
        self.assertFalse(w.free(A,[P],[],T))
        self.assertTrue(w.free(A,[P],[],T+timedelta(minutes=5)))
        self.assertFalse(w.free(A,[],[dict(ROW,slot_msk='2026-12-13 12:59')],T))
        self.assertTrue(w.free('coverededit',[],[ROW],T))
    def test_duplicates(self):
        r={}
        self.assertFalse(w.decide(r,AS,[P]))
        self.assertEqual(r['state'],'verified')
        self.assertFalse(w.decide({},AS,[P,P]))
        self.assertFalse(w.decide({'state':'intent'},AS,[]))
        self.assertFalse(w.decide({'media_id':'345'},AS,[]))
        self.assertTrue(w.decide({},AS,[]))
    def test_blank(self):
        r={}
        self.assertFalse(w.decide(r,dict(AS,caption=''),[dict(P,caption='')]))
        self.assertEqual(r['state'],'review')
        r={'media_id':'987'}
        self.assertFalse(w.decide(r,dict(AS,caption=''),[dict(P,caption='')]))
        self.assertEqual(r['state'],'verified')
    def setUp(self):
        w.ledger={'k':{'state':'pending','container':'123'}}
        w.plan={'assets':{'v':AS}}
    def simulate(self,events,late=False):
        def checkpoint(): events.append(w.ledger['k']['state'])
        def send(*args,**kw):
            events.append('publish')
            raise TimeoutError()
        with patch.object(w,'now',return_value=T), patch.object(w,'feed',side_effect=[[],[P] if late else []]), patch.object(w,'fixed_rows',return_value=[]), patch.object(w.publish,'call',return_value={'status_code':'FINISHED'}), patch.object(w,'checkpoint',side_effect=checkpoint),patch.object(w,'meta_post',side_effect=send):
            w.step(A,[ROW],'test')
    def test_timeout(self):
        events=[]
        with self.assertRaises(TimeoutError): self.simulate(events)
        self.simulate(events)
        self.assertEqual(events,['intent','publish'])
    def test_just_published(self):
        events=[]
        self.simulate(events,True)
        self.assertEqual(events,[])
        self.assertEqual(w.ledger['k']['state'],'verified')
    def test_bad_uri(self):
        with patch.object(w,'media',return_value=b'data'),patch.object(w,'meta_post',return_value=('123','https://invalid.example/123')),patch.object(w.requests,'post') as post:
            with self.assertRaises(ValueError): w.prepare(A,'',AS)
            post.assert_not_called()

if __name__=='__main__': unittest.main()
