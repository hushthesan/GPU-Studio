import importlib.util,io,json,pathlib,tempfile,unittest
p=pathlib.Path(__file__).resolve().parent.parent/'scripts'/'collect_outputs.py';s=importlib.util.spec_from_file_location('collector',p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
class Collector(unittest.TestCase):
 def test_reject_external(self):
  with tempfile.TemporaryDirectory() as d:
   with self.assertRaises(ValueError):m.collect('https://evil.test',pathlib.Path(d))
 def test_save_and_skip_unsafe_and_duplicates(self):
  history={'1':{'outputs':{'1':{'images':[{'filename':'one.png','type':'output'},{'filename':'../bad','type':'output'}]}}}}
  def opener(url,timeout): return io.BytesIO(json.dumps(history).encode() if url.endswith('/history') else b'picture')
  with tempfile.TemporaryDirectory() as d:
   p=pathlib.Path(d);self.assertEqual(m.collect('http://127.0.0.1:8189',p,opener),1);self.assertEqual(next(p.glob('*_one.png')).read_bytes(),b'picture');self.assertEqual(m.collect('http://127.0.0.1:8189',p,opener),0)
if __name__=='__main__':unittest.main()
