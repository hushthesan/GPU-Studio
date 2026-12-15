"""Stop the protected VoiceStudio group and verify termination; no credentials printed."""
import json,pathlib,time,urllib.request,urllib.error
ROOT=pathlib.Path(__file__).resolve().parent.parent
GROUP='gpu-voice-manual'
def main():
 e=dict(x.split('=',1) for x in (ROOT/'.env').read_text(encoding='utf-8').splitlines() if '=' in x and not x.startswith('#'))
 try:
  from collect_voice import collect
  collect(e['VOICE_GATEWAY_URL'],e['STUDIO_PASSWORD'],ROOT/'voice-data'/'configurations')
  print('Profils et configurations sauvegard?s.',flush=True)
 except Exception:
  print('Sauvegarde non disponible ; arr?t demand? quand m?me.',flush=True)
 guard='https://gpu-studio-safety.'+e['GPU_WORKERS_SUBDOMAIN']+'.workers.dev/stop'
 base='https://api.salad.com/api/public/organizations/midas-voice/projects/default/containers/'+GROUP
 for url,head in ((guard,{'Authorization':'Bearer '+e['GUARD_TOKEN'],'User-Agent':'Mozilla/5.0'}),(base+'/stop',{'Salad-Api-Key':e['SALAD_API_KEY']})):
  try:
   with urllib.request.urlopen(urllib.request.Request(url,method='POST',headers=head),timeout=10):pass
  except (urllib.error.URLError,TimeoutError):print('Une demande d’arrêt doit être revérifiée.',flush=True)
 for _ in range(30):
  try:
   with urllib.request.urlopen(urllib.request.Request(base,headers={'Salad-Api-Key':e['SALAD_API_KEY']}),timeout=10) as r:g=json.load(r)
   s=g.get('current_state',{});c=s.get('instance_status_counts',{})
   if s.get('status')=='stopped' and all(c.get(k)==0 for k in ('running_count','creating_count','allocating_count','stopping_count')):
    print('GPU arrêté et arrêt confirmé.');return
  except (urllib.error.URLError,TimeoutError,ValueError):pass
  time.sleep(2)
 raise SystemExit('Arrêt non confirmé : vérifiez immédiatement SaladCloud.')
if __name__=='__main__':main()
