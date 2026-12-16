import importlib.util, pathlib, unittest
p=pathlib.Path(__file__).resolve().parent.parent/'scripts'/'start_video.py'
s=importlib.util.spec_from_file_location('video_gate',p); m=importlib.util.module_from_spec(s);s.loader.exec_module(m)

class Gate(unittest.TestCase):
 def test_rejects_unsafe_groups(self):
  digest='a'*64
  group={'name':m.GROUP,'priority':'high','replicas':1,'autostart_policy':False,'pending_change':False,'container':{'image':m.IMAGE_PREFIX+digest,'resources':{'gpu_classes':[m.GPU]}},'networking':{'port':3910,'auth':False,'dns':'test.salad.cloud'},'current_state':{'status':'stopped','instance_status_counts':dict.fromkeys(('allocating_count','creating_count','running_count','stopping_count'),0)}}
  m.validate(group,digest)
  group['replicas']=2
  with self.assertRaises(ValueError):m.validate(group,digest)
  group['replicas']=1; group['current_state']['instance_status_counts']['running_count']=1
  with self.assertRaises(ValueError):m.validate(group,digest)
  group['current_state']['instance_status_counts']['running_count']=0
  with self.assertRaises(ValueError):m.validate(group,'b'*64)
  group['pending_change']=True
  with self.assertRaises(ValueError):m.validate(group,digest)

if __name__ == '__main__':unittest.main()
