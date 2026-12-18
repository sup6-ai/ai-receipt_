import hashlib
import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integration'))
from desktop_service import requested_action, matches_device

class WebsiteDesktopLinkTests(unittest.TestCase):
    def test_connect(self):
        self.assertEqual(requested_action(['aireceipt://connect?server=https%3A%2F%2Fexample.org'],''),('connect','https://example.org',None))
    def test_disconnect(self):
        device=hashlib.sha256(b'test').hexdigest()
        self.assertEqual(requested_action(['aireceipt://disconnect?server=https%3A%2F%2Fexample.org&device='+device],''),('disconnect','https://example.org',device))
        cfg={'url':'https://example.org','token':'test'}
        self.assertTrue(matches_device(cfg,'https://example.org',device))
        self.assertFalse(matches_device(cfg,'https://other.example.org',device))
        self.assertFalse(matches_device(dict(cfg,token='different'),'https://example.org',device))
    def test_invalid(self):
        for link in ['aireceipt://disconnect?server=https://example.org', 'aireceipt://connect?server=https://example.org&token=x','aireceipt://disconnect?server=https://example.org&device=bad','aireceipt://connect?server=http://example.org']:
            with self.assertRaises(ValueError):requested_action([link],'')
