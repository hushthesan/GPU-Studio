import importlib.util,pathlib,time,unittest
p=pathlib.Path(__file__).resolve().parent.parent/'scripts'/'start_test.py';s=importlib.util.spec_from_file_location('gate',p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
class Gate(unittest.TestCase):
 def test_alarm_must_exist_and_match(self):
  n=int(time.time()*1000);self.assertTrue(m.ready({'deadline':n+780000,'alarm':n+780000},n));self.assertFalse(m.ready({'deadline':n+780000},n));self.assertFalse(m.ready({'deadline':n+780000,'alarm':n+779999},n));self.assertFalse(m.ready({'deadline':n+10,'alarm':n+10},n))
 def test_wrong_gpu_or_auto_start(self):
  group={'name':m.GROUP,'priority':'high','replicas':1,'autostart_policy':False,'container':{'image':'ghcr.io/hushthesan/gpu-studio:trial','resources':{'gpu_classes':[m.GPU_3090]}},'networking':{'port':8080,'auth':False,'dns':'example.salad.cloud'},'current_state':{'status':'stopped'}};m.verify_group(group);group['replicas']=2
  with self.assertRaises(ValueError):m.verify_group(group)
if __name__=='__main__':unittest.main()
