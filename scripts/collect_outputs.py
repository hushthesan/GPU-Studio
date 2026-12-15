"""Download ComfyUI outputs via a separately secured loopback proxy, without credentials in URLs."""
import argparse,base64,hashlib,json,os,pathlib,tempfile,time,urllib.parse,urllib.request

def collect(base,out,opener=urllib.request.urlopen, password=None):
    u=urllib.parse.urlsplit(base)
    local=u.scheme=='http' and u.hostname in ('127.0.0.1','localhost','::1')
    remote=u.scheme=='https' and bool(u.hostname) and u.hostname.endswith('.salad.cloud') and len(password or '')>=32
    if not (local or remote) or u.username or u.password or u.path not in ('','/') or u.query or u.fragment:
        raise ValueError('An authenticated Salad endpoint or loopback proxy is required')
    if remote:
        token=base64.b64encode(('studio:'+password).encode()).decode()
        raw_opener=opener
        if opener is urllib.request.urlopen:
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, req, fp, code, msg, headers, newurl): return None
            raw_opener=urllib.request.build_opener(NoRedirect()).open
        def opener(url, timeout):
            req=urllib.request.Request(url,headers={'Authorization':'Basic '+token,'User-Agent':'Mozilla/5.0'})
            return raw_opener(req,timeout=timeout)
    out.mkdir(parents=True,exist_ok=True)
    with opener(base.rstrip('/')+'/history',timeout=20) as r: history=json.load(r)
    count=0
    for job_id,job in history.items():
        for node_id,node in job.get('outputs',{}).items():
            for media in (item for kind in ('images','gifs','videos','audio') for item in node.get(kind,[])):
                name=media.get('filename',''); sub=media.get('subfolder',''); typ=media.get('type','output')
                if not name or pathlib.PurePosixPath(name).name!=name or pathlib.PureWindowsPath(name).name!=name or typ!='output': continue
                query=urllib.parse.urlencode({'filename':name,'subfolder':sub,'type':typ})
                identity=hashlib.sha256((str(job_id)+'\0'+str(node_id)+'\0'+sub+'\0'+name).encode()).hexdigest()
                target=out / (identity[:16]+'_'+name)
                if target.exists(): continue
                with opener(base.rstrip('/')+'/view?'+query,timeout=120) as r:
                    blob=r.read()
                fd,temp=tempfile.mkstemp(dir=out,prefix='.download-')
                try:
                    with os.fdopen(fd,'wb') as f: f.write(blob);f.flush();os.fsync(f.fileno())
                    if not target.exists():os.replace(temp,target);count+=1
                finally:
                    if os.path.exists(temp):os.unlink(temp)
    return count

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--proxy',default='http://127.0.0.1:8189');ap.add_argument('--interval',type=int,default=20);args=ap.parse_args()
    if args.interval<5: raise SystemExit('Minimum interval is 5 seconds')
    root=pathlib.Path(__file__).resolve().parent.parent;out=root/'outputs'
    env=dict(x.split('=',1) for x in (root/'.env').read_text().splitlines() if '=' in x)
    password=env.get('STUDIO_PASSWORD')
    while True:
        try: print('New outputs:',collect(args.proxy,out,password=password),flush=True)
        except Exception as e: print('Collection unavailable:',type(e).__name__,flush=True)
        time.sleep(args.interval)
if __name__=='__main__':main()
