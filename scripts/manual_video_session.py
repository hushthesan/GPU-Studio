"""Guarded manual VideoStudio session; never queues a generation automatically."""
import base64, json, pathlib, subprocess, sys, threading, time, urllib.error, urllib.parse, urllib.request
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
ROOT=pathlib.Path(__file__).resolve().parent.parent
HEALTH_DEADLINE_S=300  # abort + save diagnostics if ComfyUI itself never answers within 5 billable minutes

def save_diagnostics(base,basic):
 try:
  req=urllib.request.Request(base+'/_studio/diag',headers={'Authorization':basic,'User-Agent':'Mozilla/5.0'})
  with urllib.request.urlopen(req,timeout=15) as r:data=r.read()
 except Exception as ex:data=('(diagnostics fetch failed: %r)'%ex).encode()
 out=ROOT/'video-data'/'diagnostics'
 out.mkdir(parents=True,exist_ok=True)
 path=out/time.strftime('%Y%m%dT%H%M%S.log')
 path.write_bytes(data)
 print('Diagnostics ComfyUI sauvegardes : '+str(path),flush=True)

def quit_driver(driver,profile_dir,timeout=15):
 done=threading.Event()
 def _q():
  try:driver.quit()
  except Exception:pass
  done.set()
 threading.Thread(target=_q,daemon=True).start()
 if not done.wait(timeout):
  print('driver.quit() bloque ; fermeture forcee des processus Chrome lies a ce profil.',flush=True)
  try:
   subprocess.run(['powershell','-NoProfile','-Command',
    "Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
    "Where-Object { $_.CommandLine -like '*"+str(profile_dir)+"*' } | "
    "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"],
    timeout=30,check=False)
  except Exception:pass

def main():
 env=dict(x.split('=',1) for x in (ROOT/'.env').read_text(encoding='utf-8').splitlines() if '=' in x and not x.startswith('#'))
 base=env['VIDEO_GATEWAY_URL'].rstrip('/');parsed=urllib.parse.urlsplit(base)
 if parsed.scheme!='https' or not parsed.hostname or not parsed.hostname.endswith('.salad.cloud') or parsed.path or parsed.query or parsed.fragment:raise RuntimeError('Invalid origin')
 snapshots=sorted((ROOT/'video-data'/'configurations').glob('*.tar.gz'))
 if not snapshots:raise RuntimeError('No local snapshot')
 basic='Basic '+base64.b64encode(('studio:'+env['VIDEO_STUDIO_PASSWORD']).encode()).decode()
 opt=Options();opt.add_argument('--no-first-run');opt.add_argument('--new-window');opt.add_argument('--user-data-dir='+str(ROOT/'video-data'/'browser'))
 driver=webdriver.Chrome(options=opt);started=False;collector=None
 try:
  driver.get('data:text/html;charset=utf-8,<title>VideoStudio</title><p>VideoStudio : preparation securisee en cours...</p>')
  if '--manual-start' in sys.argv:
   started=True
   print('SURVEILLANCE PRETE : demarrage manuel autorise.',flush=True)
  else:
   subprocess.run([sys.executable,str(ROOT/'scripts'/'start_video.py'),'--authorized'],check=True,timeout=110);started=True
  print('Demarrage protege demande ; restauration en attente.',flush=True)
  deadline=time.monotonic()+3600;restored_once=False;running_since=None
  while time.monotonic()<deadline:
   try:
    req=urllib.request.Request(base+'/',headers={'User-Agent':'Mozilla/5.0'})
    try:
     with urllib.request.urlopen(req,timeout=8) as r: status=r.status
    except urllib.error.HTTPError as ex: status=ex.code
    if status != 401:time.sleep(5);continue
    if running_since is None:running_since=time.monotonic()
    # Always (re-)submit the restore on every 401: the server treats an
    # already-restored instance as 409 (harmless), and this self-heals if the
    # container crashes and restarts mid-session (a fresh instance has no
    # restore marker, but a client-side "already restored" flag would
    # otherwise never resend it, deadlocking the server's restore-wait loop).
    data=snapshots[-1].read_bytes();req=urllib.request.Request(base+'/_studio/restore',data=data,headers={'Authorization':basic,'Origin':base,'Content-Type':'application/gzip','User-Agent':'Mozilla/5.0'},method='POST')
    try:
     with urllib.request.urlopen(req,timeout=120) as r:ok=r.status==200
    except urllib.error.HTTPError as ex:
     ok=ex.code==409
     if not ok:raise
    if ok and not restored_once:restored_once=True;print('Sauvegarde restauree avant le demarrage de VideoStudio.',flush=True)
    # ComfyUI itself, independent of this gateway (which can answer 401/502
    # while the real backend on 8188 is down/crash-looping/stuck).
    health_req=urllib.request.Request(base+'/_studio/health',headers={'Authorization':basic,'User-Agent':'Mozilla/5.0'})
    try:
     with urllib.request.urlopen(health_req,timeout=8) as r:healthy=r.status==200
    except Exception:healthy=False
    if healthy:
     req=urllib.request.Request(base+'/',headers={'Authorization':basic,'User-Agent':'Mozilla/5.0'})
     with urllib.request.urlopen(req,timeout=8) as r:
      if r.status==200:break
    elif running_since is not None and time.monotonic()-running_since>=HEALTH_DEADLINE_S:
     save_diagnostics(base,basic)
     raise RuntimeError('ComfyUI injoignable apres 5 minutes de fonctionnement facturable')
   except (urllib.error.URLError, TimeoutError):pass
   time.sleep(5)
  else:raise RuntimeError('Service unavailable before preparation deadline')
  driver.execute_cdp_cmd('Network.enable',{});driver.execute_cdp_cmd('Network.setExtraHTTPHeaders',{'headers':{'Authorization':basic}})
  driver.get(base+'/');driver.execute_cdp_cmd('Network.setExtraHTTPHeaders',{'headers':{}})
  collector_log=open(ROOT/'video-data'/'collector.log','a',buffering=1,encoding='utf-8')
  collector=subprocess.Popen([sys.executable,str(ROOT/'scripts'/'collect_video.py'),'--watch','--interval','60'],creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),stdout=collector_log,stderr=collector_log)
  print('PRET : interface ComfyUI ouverte, authentification active.',flush=True)
  org=env.get('SALAD_ORG','midas-voice');project=env.get('SALAD_PROJECT','default')
  group=f'https://api.salad.com/api/public/organizations/{org}/projects/{project}/containers/gpu-video-manual'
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
   subprocess.run([sys.executable,str(ROOT/'scripts'/'stop_video.py')],timeout=110,check=False)
  quit_driver(driver,ROOT/'video-data'/'browser')
if __name__=='__main__':main()
