import importlib.util, pathlib, unittest
from unittest.mock import patch
p=pathlib.Path(__file__).resolve().parent.parent/'scripts'/'local_watchdog.py'
s=importlib.util.spec_from_file_location('guardlocal',p); m=importlib.util.module_from_spec(s); s.loader.exec_module(m)
class LocalGuardTests(unittest.TestCase):
    def test_rejects_injection(self):
        with self.assertRaises(ValueError): m.request_stop('../x','test','test','token')
    def test_post_without_token_in_url(self):
        class Reply:
            status=202
            def __enter__(self): return self
            def __exit__(self,*args): pass
        with patch('urllib.request.urlopen',return_value=Reply()) as fn:
            self.assertEqual(m.request_stop('org','project','group','private'),202)
            req=fn.call_args.args[0]; self.assertEqual(req.method,'POST')
            self.assertNotIn('private',req.full_url); self.assertEqual(req.get_header('Salad-api-key'),'private')
if __name__=='__main__': unittest.main()
