"""Offline checks. No external API or production remote."""
import copy
from datetime import datetime, timedelta
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import sys
sys.path.insert(0,str(Path(__file__).parent))
import feed_guard as guard
import publish as runner


def job(**kw):
    d=dict(key="example",account="example",ig_id="1",caption="No. Just one!",
           urls=["https://example.invalid/a.jpg"],status='scheduled',
           slot_msk=datetime.now(guard.MSK).strftime("%Y-%m-%d %H:%M"))
    d.update(kw)
    return d


class TestGuard(unittest.TestCase):
    def test_internal_caption_blocked_before_media_creation(self):
        for cap in ("Title\n\nPhoto credits · https://akm-agency.github.io/akm-ig-radar/i/abcd/",
                    "AKM-Agency.GitHub.io", "akm-agency.\u200bgithub%2Eio",
                    "https://github.com/akm-agency/akm-ig-radar/",
                    "https://raw.githubusercontent.com/akm-agency/akm-ig-radar/main/test"):
            r = job(caption=cap)
            with patch.object(runner, "call", side_effect=AssertionError("network")):
                self.assertEqual(runner.publish(r, "stub", [r]), "blocked")
                self.assertEqual(r["status"], "blocked")

    def test_slide_descriptions(self):
        calls = []
        def dummy(action, path, tok, **kwargs):
            calls.append(kwargs)
            return {"id": str(len(calls))}
        with patch.object(runner,"call",side_effect=dummy),patch.object(runner,"wait_ready"):
            runner.prepare_feed("1","Story",["x","y"],"stub",["First","Second"])
            self.assertEqual([x.get("alt_text") for x in calls],["First","Second",None])
            self.assertEqual([x.get("caption") for x in calls],[None,None,"Story"])
            calls.clear()
            runner.prepare_feed("1","Story",["x","y"],"stub")
            self.assertTrue(all("alt_text" not in x for x in calls))
            with self.assertRaises(runner.GErr):
                runner.prepare_feed("1","Story",["x","y"],"stub",["First"])

    def test_duplicates(self):
        r=job()
        for other in [r.copy(),job(key="2",caption="other"),job(key="x",slot_msk="old",urls=["/b"],caption="NO just one",status="published"),
                      job(key="3",slot_msk="old",caption="other",status="verify"),
                      job(key="4",slot_msk="old",caption="other",status="failed",intent="x")]:
            with self.assertRaises(guard.Unsafe):
                guard.unique(r,[r,other])
        guard.unique(r,[r,job(key="cancelled",status="cancelled")])
        for k in guard.ATTEMPT:
            with self.assertRaises(guard.Unsafe):
                guard.unique(job(**{k:"taken"}),[r])

    def test_network_retry_forbidden(self):
        for e in [TimeoutError(),urllib.error.HTTPError("url",500,"bad",{},io.BytesIO(b'{"error":{"code":1}}'))]:
            with patch.object(runner.urllib.request,"urlopen",side_effect=e) as network:
                with self.assertRaises(runner.GErr):
                    runner.call("POST","1/media_publish","test",creation_id="x")
                self.assertEqual(network.call_count,1)

    def simulate(self,*,result=None,feed=None,lose_lock=False,no_link=False):
        r=job(frame_ids=["x"])
        writes=[]; sends=[]; queries=[]
        def store(before,after,**kw):
            if lose_lock:raise guard.Unsafe("changed")
            writes.append(after.copy())
        def api(method,path,tok,**kw):
            if path=="1/media" and method=="GET":
                queries.append(1)
                return {"data":feed(len(queries)) if feed else []}
            if method=="POST":
                self.assertEqual(path,"1/media_publish")
                self.assertEqual(writes[-1]["status"],"publishing")
                self.assertTrue(kw["once"])
                sends.append(1)
                if result:raise result
                return {"id":"p"}
            self.assertEqual(path,"p")
            return {} if no_link else {"permalink":"https://example.invalid/p"}
        with patch.object(runner.qa,"radar",return_value=["x"]),patch.object(guard,"write_state",side_effect=store),patch.object(guard,"visual",return_value=["x"]),patch.object(runner,"call",side_effect=api),patch.object(runner,"prepare_feed",return_value="c"):
            try:runner.publish(r,"test",[r])
            except guard.Unsafe:self.assertFalse(sends);return r,writes,sends
        return r,writes,sends

    def test_once(self):
        r,writes,sends=self.simulate()
        self.assertEqual([x['status'] for x in writes],['publishing','published'])
        self.assertEqual(len(sends),1)
        self.assertTrue(r['permalink'])

    def test_uncertain(self):
        for kw in [dict(result=TimeoutError()),dict(no_link=True)]:
            r,writes,sends=self.simulate(**kw)
            self.assertEqual(len(sends),1)
            self.assertEqual(writes[-1]['status'],'verify')
            with self.assertRaises(guard.Unsafe):guard.unique(dict(r,status="scheduled"),[r])

    def test_conflict(self):
        self.assertFalse(self.simulate(lose_lock=True)[2])
        for at in (1,2,3):
            def feed(q):
                return [] if q<at else [dict(id="new",timestamp=datetime.now(guard.MSK).isoformat(),caption="NO JUST ONE",media_type="IMAGE")]
            self.assertFalse(self.simulate(feed=feed)[2])

    def test_ink_gate(self):
        r=job(experiment='ink-v1',approved=True)
        with patch.object(runner,"call",side_effect=AssertionError):
            self.assertEqual(runner.publish(r,'test',[r]),"blocked")

    def test_compare_swap_real_git(self):
        def git(*args):
            return subprocess.run(['git',*args],capture_output=True,check=True).stdout
        prev=Path.cwd()
        with tempfile.TemporaryDirectory() as root:
            try:
                os.chdir(root)
                git('init','--bare','-b','main','repo')
                git('clone','repo','seed')
                def setup():
                    git('config','user.email','test@example.invalid')
                    git('config','user.name','Local test')
                os.chdir('seed');setup()
                Path("pub").mkdir()
                r=job()
                Path(guard.SCHEDULE).write_text(json.dumps([r]))
                Path('outside').write_text('unchanged')
                git('add','.');git('commit','-m','seed');git('push','origin','main')
                os.chdir(root)
                git('clone','--depth=1','--sparse',Path('repo').resolve().as_uri(),'runner')
                os.chdir('runner');setup()
                git('sparse-checkout','set','pub')
                claim=dict(r,status="publishing",creation_id="winner",frame_ids=['x'])
                guard.write_state(r,claim,reserve=True)
                with self.assertRaises(guard.Unsafe):
                    guard.write_state(r,dict(claim,creation_id="loser"),reserve=True)
                self.assertEqual(json.loads(git("show","FETCH_HEAD:"+guard.SCHEDULE)),[claim])
                done=dict(claim,status="published",permalink="link")
                guard.write_state(claim,done)
                git('fetch','origin','main')
                self.assertEqual(json.loads(git("show","FETCH_HEAD:"+guard.SCHEDULE)),[done])
                self.assertEqual(git('show','FETCH_HEAD:outside'),b'unchanged')
            finally:os.chdir(prev)


if __name__=="__main__":unittest.main()
