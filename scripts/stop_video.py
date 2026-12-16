"""Stop the protected VideoStudio group and verify termination; no credentials printed."""
import json,pathlib,time,urllib.request,urllib.error
ROOT=pathlib.Path(__file__).resolve().parent.parent
GROUP='gpu-video-manual'
def main():
 e=dict(x.split('=',1) for x in (ROOT/'.env').read_text(encoding='utf-8').splitlines() if '=' in x and not x.startswith('#'))
 try:
  from collect_video import collect
  collect(e['VIDEO_GATEWAY_URL'],e['VIDEO_STUDIO_PASSWORD'],ROOT/'video-data'/'configurations')
  print('Productions et configurations sauvegardees.',flush=True)
 except Exception:
  print('Sauvegarde non disponible ; arret demande quand meme.',flush=True)
 guard='https://gpu-studio-safety-video.'+e['GPU_WORKERS_SUBDOMAIN']+'.workers.dev/stop'
 base='https://api.salad.com/api/public/organizations/'+e['SALAD_ORG']+'/projects/'+e['SALAD_PROJECT']+'/containers/'+GROUP
 for url,head in ((guard,{'Authorization':'Bearer '+e['VIDEO_GUARD_TOKEN'],'User-Agent':'Mozilla/5.0'}),(base+'/stop',{'Salad-Api-Key':e['SALAD_API_KEY']})):
  try:
   with urllib.request.urlopen(urllib.request.Request(url,method='POST',headers=head),timeout=10):pass
  except (urllib.error.URLError,TimeoutError):print('Une demande d arret doit etre reverifiee.',flush=True)
 for _ in range(30):
  try:
   with urllib.request.urlopen(urllib.request.Request(base,headers={'Salad-Api-Key':e['SALAD_API_KEY']}),timeout=10) as r:g=json.load(r)
   s=g.get('current_state',{});c=s.get('instance_status_counts',{})
   if s.get('status')=='stopped' and all(c.get(k)==0 for k in ('running_count','creating_count','allocating_count','stopping_count')):
    print('GPU arrete et arret confirme.');return
  except (urllib.error.URLError,TimeoutError,ValueError):pass
  time.sleep(2)
 raise SystemExit('Arret non confirme : verifiez immediatement SaladCloud.')
if __name__=='__main__':main()
