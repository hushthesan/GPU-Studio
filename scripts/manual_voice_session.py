"""Guarded manual VoiceStudio session; never generates audio automatically."""
import base64, json, pathlib, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.common.exceptions import TimeoutException
ROOT=pathlib.Path(__file__).resolve().parent.parent

def main():
 env=dict(x.split('=',1) for x in (ROOT/'.env').read_text(encoding='utf-8').splitlines() if '=' in x and not x.startswith('#'))
 base=env['VOICE_GATEWAY_URL'].rstrip('/');parsed=urllib.parse.urlsplit(base)
 if parsed.scheme!='https' or not parsed.hostname or not parsed.hostname.endswith('.salad.cloud') or parsed.path or parsed.query or parsed.fragment:raise RuntimeError('Invalid origin')
 snapshots=sorted((ROOT/'voice-data'/'configurations').glob('*.tar.gz'))
 if not snapshots:raise RuntimeError('No local snapshot')
 basic='Basic '+base64.b64encode(('studio:'+env['STUDIO_PASSWORD']).encode()).decode()
 opt=Options();opt.add_argument('--no-first-run');opt.add_argument('--new-window');opt.add_argument('--user-data-dir='+str(ROOT/'voice-data'/'browser'))
 driver=webdriver.Chrome(options=opt);started=False;collector=None
 try:
  driver.get('data:text/html;charset=utf-8,<title>VoiceStudio</title><p>VoiceStudio : préparation sécurisée en cours...</p>')
  if '--manual-start' in sys.argv:
   started=True
   print('SURVEILLANCE PRETE : demarrage manuel autorise.',flush=True)
  else:
   subprocess.run([sys.executable,str(ROOT/'scripts'/'start_voice.py'),'--authorized'],check=True,timeout=110);started=True
  print('Démarrage protégé demandé ; restauration en attente.',flush=True)
  deadline=time.monotonic()+3600;restored=False;submitted=False
  while time.monotonic()<deadline:
   try:
    req=urllib.request.Request(base+'/',headers={'User-Agent':'Mozilla/5.0'})
    try:
     with urllib.request.urlopen(req,timeout=8) as r: status=r.status
    except urllib.error.HTTPError as ex: status=ex.code
    if status != 401:time.sleep(5);continue
    if not restored:
     data=snapshots[-1].read_bytes();req=urllib.request.Request(base+'/_studio/restore',data=data,headers={'Authorization':basic,'Origin':base,'Content-Type':'application/gzip','User-Agent':'Mozilla/5.0'},method='POST')
     try:
      submitted=True
      with urllib.request.urlopen(req,timeout=90) as r:restored=r.status==200
     except urllib.error.HTTPError as ex:
      if ex.code==409 and submitted:restored=True
      else:raise
     if restored:print('Sauvegarde restaurée avant le démarrage de VoiceStudio.',flush=True)
    req=urllib.request.Request(base+'/',headers={'Authorization':basic,'User-Agent':'Mozilla/5.0'})
    with urllib.request.urlopen(req,timeout=8) as r:
     if r.status==200:break
   except (urllib.error.URLError, TimeoutError):pass
   time.sleep(5)
  else:raise RuntimeError('Service unavailable before preparation deadline')
  driver.execute_cdp_cmd('Network.enable',{});driver.execute_cdp_cmd('Network.setExtraHTTPHeaders',{'headers':{'Authorization':basic}})
  driver.get(base+'/');driver.execute_cdp_cmd('Network.setExtraHTTPHeaders',{'headers':{}})
  driver.set_script_timeout(90)
  auth_script="""const key=arguments[0], done=arguments[arguments.length-1];fetch('/api/auth/session',{method:'POST',credentials:'include',headers:{'Authorization':'Bearer '+key,'Content-Type':'application/json','X-VoiceStudio-CSRF':'1'},body:JSON.stringify({transport:'cookie'})}).then(r=>done(r.status)).catch(()=>done(0));"""
  # A cold backend can still be warming up its selected engine (e.g. loading
  # CosyVoice's weights into VRAM for the first time this process) when this
  # first authenticated request lands; one slow attempt must not abort the
  # whole session.
  result=None
  for attempt in range(2):
   try:
    result=driver.execute_async_script(auth_script,env['OMNIVOICE_API_KEY']);break
   except TimeoutException:
    if attempt==1:raise
    print('Authentification lente ; nouvelle tentative...',flush=True)
  if result not in (200, 204):raise RuntimeError('Native authentication failed (HTTP '+str(result)+')')
  driver.refresh()
  collector_log=open(ROOT/'voice-data'/'collector.log','a',buffering=1,encoding='utf-8')
  collector=subprocess.Popen([sys.executable,str(ROOT/'scripts'/'collect_voice.py'),'--watch','--interval','60'],creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),stdout=collector_log,stderr=collector_log)
  print('PRÊT : interface ouverte, authentification native active.',flush=True)
  group='https://api.salad.com/api/public/organizations/midas-voice/projects/default/containers/gpu-voice-manual'
  while True:
   time.sleep(10)
   if not driver.window_handles:break
   try:
    with urllib.request.urlopen(urllib.request.Request(group,headers={'Salad-Api-Key':env['SALAD_API_KEY']}),timeout=10) as r:state=json.load(r)['current_state']['status']
    if state=='stopped':break
   except Exception:pass
 finally:
  if collector:collector.terminate()
  if started:
   subprocess.run([sys.executable,str(ROOT/'scripts'/'stop_voice.py')],timeout=110,check=False)
  try:driver.quit()
  except Exception:pass
if __name__=='__main__':main()
