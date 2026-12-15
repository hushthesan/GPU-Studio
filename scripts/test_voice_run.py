"""One short synthetic-reference clone, followed by immediate guarded stop."""
import base64, io, json, os, pathlib, tarfile, tempfile, time, urllib.parse, urllib.request, wave
import requests
import websocket
from collect_voice import collect

ROOT = pathlib.Path(__file__).resolve().parent.parent
TEXT = 'Hello. This is a synthetic test voice, created only to verify a local voice generation system. The quick brown fox jumps over the lazy dog. Today we are testing a safe and temporary voice studio.'

def main():
    env = dict(line.split('=',1) for line in (ROOT/'.env').read_text(encoding='utf-8').splitlines() if '=' in line and not line.startswith('#'))
    base=env['VOICE_GATEWAY_URL'].rstrip('/'); parsed=urllib.parse.urlsplit(base)
    if parsed.scheme!='https' or not parsed.hostname or not parsed.hostname.endswith('.salad.cloud') or parsed.path or parsed.query or parsed.fragment: raise SystemExit('Invalid gateway URL')
    guard='https://gpu-studio-safety.'+env['GPU_WORKERS_SUBDOMAIN']+'.workers.dev'
    salad='https://api.salad.com/api/public/organizations/midas-voice/projects/default/containers/gpu-voice-final'
    s=requests.Session(); s.trust_env=False
    anonymous_session=requests.Session(); anonymous_session.trust_env=False
    basic='Basic '+base64.b64encode(('studio:'+env['STUDIO_PASSWORD']).encode()).decode()
    try:
        restored = False
        snapshots = sorted((ROOT/'voice-data'/'configurations').glob('*.tar.gz'))
        if not snapshots: raise RuntimeError('No local snapshot to restore')
        deadline=time.monotonic()+2400
        while time.monotonic()<deadline:
            try:
                anonymous=anonymous_session.get(base+'/',timeout=8,allow_redirects=False)
                if anonymous.status_code in (200, 201, 202, 204, 301, 302, 303, 307, 308):
                    raise RuntimeError('Gateway did not enforce authentication (HTTP '+str(anonymous.status_code)+')')
                if anonymous.status_code != 401:
                    time.sleep(5);continue
                if not restored:
                    with snapshots[-1].open('rb') as snapshot:
                        rr=s.post(base+'/_studio/restore',headers={'Authorization':basic,'Origin':base},data=snapshot,timeout=120,allow_redirects=False)
                    if rr.status_code not in (200, 409): raise RuntimeError('Snapshot restoration failed: HTTP '+str(rr.status_code))
                    restored=True
                    print('Local snapshot restored before application startup',flush=True)
                r=s.get(base+'/',headers={'Authorization':basic},timeout=8,allow_redirects=False)
                if r.status_code==200:break
            except requests.RequestException:pass
            time.sleep(5)
        else:raise RuntimeError('VoiceStudio unavailable before deadline')
        r=s.post(base+'/api/auth/session',json={'transport':'bearer'},headers={'Authorization':'Bearer '+env['OMNIVOICE_API_KEY'],'Origin':base},timeout=15,allow_redirects=False);r.raise_for_status();token=r.json()['token']
        r=s.post(base+'/api/auth/ws-ticket',json={'path':'/ws/tts'},headers={'Authorization':'Bearer '+token,'Origin':base},timeout=15,allow_redirects=False);r.raise_for_status();ticket=r.json()['ticket']
        cookie=s.cookies.get('__Host-gpu_studio')
        if not cookie: raise RuntimeError('Gateway session cookie missing')
        ws_url='wss://'+parsed.netloc+'/ws/tts?'+urllib.parse.urlencode({'ws_ticket':ticket})
        ws=websocket.create_connection(ws_url,timeout=15,cookie='__Host-gpu_studio='+cookie,origin=base,http_proxy_host=None)
        ws.close();print('WebSocket authentifié: OK',flush=True)
        headers={'Authorization':'Bearer '+token,'Origin':base}
        repo='k2-fsa/OmniVoice'
        r=s.get(base+'/models/licenses/details/'+repo,headers=headers,timeout=15,allow_redirects=False);r.raise_for_status();info=r.json()
        state=info.get('acceptance',{})
        if state.get('repo_id')!=repo or state.get('category')!='noncommercial' or 'CC-BY-NC' not in str(state.get('license','')):
            raise RuntimeError('Les conditions du modèle diffèrent des conditions acceptées')
        if not state.get('accepted'):
            r=s.post(base+'/models/licenses/accept',json={'repo_id':repo,'fingerprint':state['fingerprint'],'accepted':True},headers=headers,timeout=15,allow_redirects=False);r.raise_for_status()
            if not r.json().get('accepted'):raise RuntimeError('Acceptation de licence non confirmée')
        print('Licence OmniVoice non commerciale confirmée',flush=True)
        ref=ROOT/'voice-data'/'references'/'synthetic-test.wav'
        with ref.open('rb') as source:
            r=s.post(base+'/profiles',data={'name':'Synthetic test voice','kind':'clone','language':'en','ref_text':TEXT},files={'ref_audio':('reference.wav',source,'audio/wav')},headers=headers,timeout=30,allow_redirects=False)
        r.raise_for_status();profile=r.json()
        if not profile.get('id'):raise RuntimeError('Profil vocal non confirmé')
        path,digest=collect(base,env['STUDIO_PASSWORD'],ROOT/'voice-data'/'configurations')
        with tarfile.open(path,'r:gz') as archive:
            names=archive.getnames()
            if not any(name.endswith('omnivoice.db') for name in names) or not any(name.endswith('.wav') for name in names):
                raise RuntimeError('Sauvegarde du profil ou de la configuration incomplète')
        print('Profil et configuration sauvegardés:',path,'SHA256:',digest,flush=True)
        with ref.open('rb') as source:
            r=s.post(base+'/generate',data={'text':'Hello, this is a short voice cloning test.','language':'en','ref_text':TEXT},files={'ref_audio':('reference.wav',source,'audio/wav')},headers={'Authorization':'Bearer '+token,'Origin':base},timeout=360,allow_redirects=False)
        if not r.ok:
            try:
                body=r.json(); detail=body.get('detail',{})
                known = {'CSRF validation failed', 'authenticated consumer required', 'loopback origin required'}
                code = detail.get('code','non communiqué') if isinstance(detail,dict) else (detail if detail in known else 'non communiqué')
                print('Génération refusée, HTTP',r.status_code,'code:',code,flush=True)
                if isinstance(detail,dict) and code == 'model_licence_required':
                    for model in detail.get('models', []):
                        print('Modèle nécessitant une autorisation:',model.get('repo_id'), 'licence:',model.get('license'),flush=True)
            except ValueError:
                print('Génération refusée, HTTP',r.status_code,flush=True)
        r.raise_for_status()
        with wave.open(io.BytesIO(r.content),'rb') as audio:
            if audio.getnframes()==0:raise ValueError('Empty audio')
        dest=ROOT/'voice-data'/'productions';dest.mkdir(parents=True,exist_ok=True)
        fd,tmp=tempfile.mkstemp(dir=dest,prefix='.voice-')
        try:
            with os.fdopen(fd,'wb') as out:out.write(r.content);out.flush();os.fsync(out.fileno())
            result=dest/('voice-test-'+time.strftime('%Y%m%d-%H%M%S')+'.wav');os.replace(tmp,result)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
        print('Audio saved:',result,flush=True)
        path,digest=collect(base,env['STUDIO_PASSWORD'],ROOT/'voice-data'/'configurations');print('Snapshot saved:',path,'SHA256:',digest,flush=True)
    finally:
        for url, stop_headers in ((guard+'/stop',{'Authorization':'Bearer '+env['GUARD_TOKEN'],'User-Agent':'Mozilla/5.0'}), (salad+'/stop',{'Salad-Api-Key':env['SALAD_API_KEY']})):
            try:
                with urllib.request.urlopen(urllib.request.Request(url,method='POST',headers=stop_headers),timeout=8): pass
            except Exception: pass

if __name__=='__main__':main()
