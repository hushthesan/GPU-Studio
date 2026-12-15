"""Explicitly authorised GPU start; fails closed on missing group, alarm or protections."""
import argparse,json,pathlib,subprocess,sys,time,urllib.request
ROOT=pathlib.Path(__file__).resolve().parent.parent
GPU_3090='a5db5c50-cbcb-4596-ae80-6a0c8090d80f'
GROUP='gpu-studio-poc'

def load_env(): return dict(x.split('=',1) for x in (ROOT/'.env').read_text().splitlines() if '=' in x)
def request(url,headers,method='GET'):
    q=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0',**headers},method=method)
    with urllib.request.urlopen(q,timeout=10) as r:
        data=r.read();return json.loads(data) if data else {}
def verify_group(group):
    if group.get('name')!=GROUP or group.get('priority')!='high' or group.get('replicas')!=1: raise ValueError('Group policy incorrect')
    if group.get('autostart_policy') is not False or group.get('scheduled-scaling-enabled') is True: raise ValueError('Automatic start or scaling must be disabled')
    if group.get('container',{}).get('image')!='ghcr.io/hushthesan/gpu-studio:trial': raise ValueError('Incorrect image')
    net=group.get('networking',{}); dns=net.get('dns','')
    if net.get('port')!=8080 or net.get('auth') is not False or not dns.endswith('.salad.cloud'): raise ValueError('Unexpected gateway configuration')
    resources=group.get('container',{}).get('resources',{})
    if resources.get('gpu_classes')!=[GPU_3090]: raise ValueError('Incorrect GPU class')
    if group.get('current_state',{}).get('status')!='stopped': raise ValueError('Group must be stopped')

def ready(status,now):
    deadline=status.get('deadline'); alarm=status.get('alarm')
    return isinstance(deadline,int) and alarm==deadline and now+60000<deadline<=now+14*60000

def main():
    raise SystemExit('Ancien lanceur ComfyUI d?sactiv? : migration VoiceStudio non valid?e.')
    parser=argparse.ArgumentParser();parser.add_argument('--authorized-paid-test',action='store_true');args=parser.parse_args()
    if not args.authorized_paid_test:raise SystemExit('Start is disabled without explicit paid test authorization.')
    d=load_env();base='https://api.salad.com/api/public/organizations/midas-voice/projects/default/containers/'+GROUP
    guard='https://gpu-studio-safety.'+d['GPU_WORKERS_SUBDOMAIN']+'.workers.dev';salad_h={'Salad-Api-Key':d['SALAD_API_KEY']};guard_h={'Authorization':'Bearer '+d['GUARD_TOKEN']}
    group=request(base,salad_h);verify_group(group)
    proxy_url='https://'+group['networking']['dns']
    arm=request(guard+'/arm',guard_h,'POST')
    if not arm.get('armed'):raise SystemExit('Remote watchdog not armed: no start.')
    status=request(guard+'/status',guard_h)
    if not isinstance(status.get('server_now'),int) or not ready(status,status['server_now']):raise SystemExit('Remote alarm not verified: no start.')
    watcher=subprocess.Popen([sys.executable,str(ROOT/'scripts'/'local_watchdog.py'),'--org','midas-voice','--project','default','--group',GROUP,'--seconds','780'],creationflags=getattr(subprocess,'CREATE_NEW_CONSOLE',0))
    time.sleep(1)
    if watcher.poll() is not None:raise SystemExit('Local watchdog failed: no start.')
    try:
        request(base+'/start',salad_h,'POST')
        subprocess.Popen([sys.executable,str(ROOT/'scripts'/'collect_outputs.py'),'--proxy',proxy_url],creationflags=getattr(subprocess,'CREATE_NEW_CONSOLE',0))
        print('Start accepted; watchdogs and local output collection running. Open:',proxy_url)
    except Exception:
        try: request(base+'/stop',salad_h,'POST')
        except Exception: pass
        raise SystemExit('Start outcome uncertain; stop requested; watchdogs remain armed.')
if __name__=='__main__':main()
