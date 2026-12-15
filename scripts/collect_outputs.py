"""Download ComfyUI outputs via a separately secured loopback proxy, without credentials in URLs."""
import argparse,json,pathlib,time,urllib.parse,urllib.request

def collect(base,out,opener=urllib.request.urlopen):
    u=urllib.parse.urlsplit(base)
    if u.scheme!='http' or u.hostname not in ('127.0.0.1','localhost','::1') or u.username or u.password or u.path not in ('','/'):
        raise ValueError('A secured loopback proxy is required')
    out.mkdir(parents=True,exist_ok=True)
    with opener(base.rstrip('/')+'/history',timeout=20) as r: history=json.load(r)
    count=0
    for job in history.values():
        for node in job.get('outputs',{}).values():
            for media in node.get('images',[]):
                name=media.get('filename',''); sub=media.get('subfolder',''); typ=media.get('type','output')
                if not name or pathlib.PurePosixPath(name).name!=name or pathlib.PureWindowsPath(name).name!=name or typ!='output': continue
                query=urllib.parse.urlencode({'filename':name,'subfolder':sub,'type':typ})
                target=out / name
                if target.exists(): continue
                with opener(base.rstrip('/')+'/view?'+query,timeout=120) as r:
                    blob=r.read()
                try:
                    with target.open('xb') as f: f.write(blob)
                    count+=1
                except FileExistsError: pass
    return count

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--proxy',default='http://127.0.0.1:8189');ap.add_argument('--interval',type=int,default=20);args=ap.parse_args()
    if args.interval<5: raise SystemExit('Minimum interval is 5 seconds')
    out=pathlib.Path(__file__).resolve().parent.parent/'outputs'
    while True:
        try: print('New outputs:',collect(args.proxy,out),flush=True)
        except Exception as e: print('Collection unavailable:',type(e).__name__,flush=True)
        time.sleep(args.interval)
if __name__=='__main__':main()
