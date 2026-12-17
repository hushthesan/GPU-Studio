import importlib.util,pathlib,unittest
from unittest.mock import patch
p=pathlib.Path(__file__).resolve().parent.parent/'scripts'/'local_watchdog.py';s=importlib.util.spec_from_file_location('guardlocal',p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
class LocalGuardTests(unittest.TestCase):
 def test_rejects_injection(self):
  with self.assertRaises(ValueError):m.request_stop('../x','test','test','token')
 def test_post_without_token_in_url(self):
  class Reply:
   status=202
   def __enter__(self):return self
   def __exit__(self,*args):pass
  with patch('urllib.request.urlopen',return_value=Reply()) as fn:
   self.assertEqual(m.request_stop('org','project','group','private'),202);req=fn.call_args.args[0];self.assertEqual(req.method,'POST');self.assertNotIn('private',req.full_url)
 def test_elapsed_and_disconnect(self):
  lease={'created':0,'last':0,'charged':0,'running':False};counts={'running_count':1,'creating_count':0,'allocating_count':0,'stopping_count':0}
  stop,reason=m.update(lease,{'current_state':{'instance_status_counts':counts}},10);self.assertFalse(stop);self.assertIsNone(reason);self.assertEqual(lease['charged'],10)
  with self.assertRaises(ValueError):m.update(lease,{'current_state':{'instance_status_counts':counts}},100)
 def test_prep_deadline_does_not_cut_off_a_session_already_running(self):
  # Regression for the VideoStudio incident: a slow image pull left a long
  # gap before the instance first ran, then PREP_MAX kept applying as an
  # absolute wall-clock deadline even after it had been running for a
  # while, stopping a session whose actual (billable) running time was
  # nowhere near RUN_MAX. Once running has started, only RUN_MAX may stop it.
  counts={'running_count':1,'creating_count':0,'allocating_count':0,'stopping_count':0}
  lease={'created':0,'last':m.PREP_MAX-1,'charged':100,'running':True}
  stop,reason=m.update(lease,{'current_state':{'instance_status_counts':counts}},m.PREP_MAX+10)
  self.assertFalse(stop);self.assertIsNone(reason)
 def test_prep_deadline_still_applies_while_never_run(self):
  counts={'running_count':0,'creating_count':1,'allocating_count':0,'stopping_count':0}
  lease={'created':0,'last':m.PREP_MAX-1,'charged':0,'running':False}
  stop,reason=m.update(lease,{'current_state':{'instance_status_counts':counts}},m.PREP_MAX+10)
  self.assertTrue(stop);self.assertEqual(reason,'prep_max_exceeded')
 def test_run_max_reason_is_logged(self):
  counts={'running_count':1,'creating_count':0,'allocating_count':0,'stopping_count':0}
  lease={'created':0,'last':0,'charged':m.RUN_MAX-1,'running':True}
  stop,reason=m.update(lease,{'current_state':{'instance_status_counts':counts}},1)
  self.assertTrue(stop);self.assertEqual(reason,'run_max_exceeded')
if __name__=='__main__':unittest.main()
