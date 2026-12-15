import pathlib,sys,tempfile,types,unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'gateway'))
from voice_prefetch import prepare
class PrefetchTest(unittest.TestCase):
 def test_pinned_bundle(self):
  old = {name:sys.modules.get(name) for name in ['services','services.omnivoice_checkpoint']}
  services=types.ModuleType('services'); services.__path__=[]
  checkpoint=types.ModuleType('services.omnivoice_checkpoint')
  checkpoint.resolve_omnivoice_checkpoint=lambda:'k2-fsa/OmniVoice'
  checkpoint.omnivoice_pin_kwargs=lambda _: {'revision':'a'*40}
  sys.modules['services']=services;sys.modules['services.omnivoice_checkpoint']=checkpoint
  try:
   with tempfile.TemporaryDirectory() as tmp:
    sub=pathlib.Path(tmp)/'audio_tokenizer';sub.mkdir()
    for name in ('config.json','model.safetensors','preprocessor_config.json','LICENSE'):(sub/name).touch()
    def download(**kwargs):
     self.assertEqual(kwargs,{'repo_id':'k2-fsa/OmniVoice','revision':'a'*40,'allow_patterns':['audio_tokenizer/*']});return tmp
    self.assertEqual(prepare(download),tmp)
    (sub/'LICENSE').unlink()
    with self.assertRaises(ValueError):prepare(download)
  finally:
   for k,v in old.items():
    if v is None:sys.modules.pop(k,None)
    else:sys.modules[k]=v
if __name__=='__main__':unittest.main()
