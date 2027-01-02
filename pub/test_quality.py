"""Offline release checks. No platform access."""
import copy
import hashlib
import unittest
from unittest.mock import patch
from datetime import datetime
import quality_gate as qa
import feed_guard as guard
import publish as runner

class TestQuality(unittest.TestCase):
    def setUp(self):
        self.blobs = [b"first",b"second",b"last"]
        self.hashes = [hashlib.sha256(b).hexdigest() for b in self.blobs]
        self.row=dict(caption="What would you pick?", key="abc", ig_id="1", account="acct",
                      urls=["https://raw.githubusercontent.com/akm-agency/akm-ig-radar/"+"a"*40+f"/m/{i}.jpg" for i in range(3)],
                      frame_ids=[h[:24] for h in self.hashes], status="scheduled", approved=True,
                      slot_msk=datetime.now(guard.MSK).strftime("%Y-%m-%d %H:%M"))
        fp=qa.fingerprint("acct",self.row["caption"],self.hashes,identity=qa.radar_id(self.row))
        registry=patch.object(qa,"registry",return_value={fp:self.hashes})
        self.mock=registry.start()
        self.addCleanup(registry.stop)

    def test_bad_text(self):
        for junk in ["Photo credits · https://akm-agency.github.io/akm-ig-radar/i/a/",
                     "Photo credits", "Photo by John", "Instagram.com/page", "www . foo . com",
                     "t.me/name","https%253A%252F%252Fexample.com","ｈｔｔｐｓ：／／abc．xyz",
                     "akm-agency.\u200bgithub%2Eio","ex[.]com","abc dot site/path","http://127.0.0.1",
                     "report.json","@oldpage","#tags", "Follow → @acct", "Subscribe to our page",
                     "test@test.example","Source: desk", "Caption: Hello", "{{headline}}","[read](link)",
                     "null","undefined","turn1search2","<div>text</div>", "RU: привет", "IMG_7825.JPG",
                     "C:\\Users\\Me\\file", "UTM_source=s", "hello\u2060hi", "link in bio", "notes: draft",
                     "📸 via someone", "случайный перевод","A clean sentence.\n\nA clean sentence."]:
            with self.subTest(junk=junk), self.assertRaises(qa.Rejected):
                qa.text("A clean caption.\n\n"+junk)
        for junk in (None,"","  ","\n","...","😀"):
            with self.assertRaises(qa.Rejected):qa.text(junk)

    def test_valid(self):
        qa.text("I’d call that a win. 👀\n\nWhere would you go?")
        qa.text("Follow the path. Is 3.14 enough? It’s 8:00 in the U.S.")
        qa.text("Adapted from a photo by Hp.Baumeler (CC BY-SA 4.0).",alt=True)
        self.assertEqual(qa.radar(self.row),self.hashes)

    def test_reject_any_change_before_network(self):
        for field,value in [
            ("key","new"),("ig_id","2"),("account","other"),
            ("caption","A clean but changed title."),("caption","Photo credits · local.test"),
            ("urls",self.row['urls'][::-1]),("frame_ids",self.row['frame_ids'][::-1]),
            ("frame_ids",None),("alt_texts",["A","B","C"]),("alt_texts",["A","https://a.com","C"])]:
            row=dict(self.row,**{field:value})
            with self.subTest(field=field),patch.object(runner,"call",side_effect=AssertionError("API")):
                self.assertEqual(runner.publish(row,"test",[row]),"blocked")
                self.assertEqual(row["status"],"blocked")
        with self.assertRaises(guard.Unsafe):
            rejected=dict(self.row,approved=False)
            runner.publish(rejected,"test",[rejected])

    def test_no_review(self):
        self.mock.return_value={}
        with patch.object(runner,"call",side_effect=AssertionError("API")):
            self.assertEqual(runner.publish(self.row,"test",[self.row]),"blocked")

    def test_changed_jpeg_anywhere(self):
        for n in range(3):
            blobs=list(self.blobs)
            blobs[n]+=b"foreign overlay"
            with patch.object(guard,"download",side_effect=blobs),patch.object(guard,"feed",return_value=([],False)),patch.object(runner,"call",side_effect=AssertionError("API")):
                with self.assertRaisesRegex(guard.Unsafe,str(n+1)):
                    runner.publish(self.row,"test",[self.row])

    def test_revoked_after_preparation(self):
        def revoke(*args,**kwargs):
            self.mock.return_value={}
        with patch.object(guard,"feed",return_value=([],False)),patch.object(guard,"visual",return_value=self.row["frame_ids"]),patch.object(runner,"prepare_feed",return_value="c"),patch.object(guard,"write_state",side_effect=revoke),patch.object(runner,"call",side_effect=AssertionError("API")) as api:
            self.assertEqual(runner.publish(self.row,"test",[self.row]),"blocked")
            self.assertEqual(self.row["status"],"verify")
            api.assert_not_called()

    def test_corrupt_registry(self):
        with patch.object(qa,"REGISTRY") as path:
            path.read_text.return_value='{"version":"old"}'
            with self.assertRaises(qa.Rejected): self.real_registry()

    real_registry=staticmethod(qa.registry)

    def test_bad_preparation(self):
        with patch.object(runner,"call",side_effect=AssertionError("API")):
            with self.assertRaises(qa.Rejected):runner.prepare_feed("1","source: draft",["x"],"test")

