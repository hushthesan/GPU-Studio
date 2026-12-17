import importlib.util, pathlib, unittest
p=pathlib.Path(__file__).resolve().parent.parent/'scripts'/'start_voice.py'
s=importlib.util.spec_from_file_location('voice_gate',p); m=importlib.util.module_from_spec(s);s.loader.exec_module(m)

class Gate(unittest.TestCase):
 def test_rejects_unsafe_groups(self):
  digest='a'*64
  expected=m.AUTO_GPU_CLASSES
  group={'name':m.GROUP,'priority':'high','replicas':1,'autostart_policy':False,'pending_change':False,'container':{'image':m.IMAGE_PREFIX+digest,'resources':{'gpu_classes':expected}},'networking':{'port':3900,'auth':False,'dns':'test.salad.cloud'},'current_state':{'status':'stopped','instance_status_counts':dict.fromkeys(('allocating_count','creating_count','running_count','stopping_count'),0)}}
  m.validate(group,digest,expected)
  group['replicas']=2
  with self.assertRaises(ValueError):m.validate(group,digest,expected)
  group['replicas']=1; group['current_state']['instance_status_counts']['running_count']=1
  with self.assertRaises(ValueError):m.validate(group,digest,expected)
  group['current_state']['instance_status_counts']['running_count']=0
  with self.assertRaises(ValueError):m.validate(group,'b'*64,expected)
  group['pending_change']=True
  with self.assertRaises(ValueError):m.validate(group,digest,expected)
  group['pending_change']=False
  with self.assertRaises(ValueError):m.validate(group,digest,[m.GPU_CLASSES['3090']])

if __name__ == '__main__':unittest.main()
