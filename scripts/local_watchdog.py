"""Local independent safety timer: stop-only, never starts an instance."""
import argparse, pathlib, re, time, urllib.request

def request_stop(org, project, group, token):
    if any(not re.fullmatch(r'[a-z][a-z0-9-]{1,62}', x) for x in (org,project,group)): raise ValueError('Invalid resource')
    url=f'https://api.salad.com/api/public/organizations/{org}/projects/{project}/containers/{group}/stop'
    req=urllib.request.Request(url,method='POST',headers={'Salad-Api-Key':token})
    with urllib.request.urlopen(req,timeout=10) as response: return response.status

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--org',required=True); ap.add_argument('--project',required=True); ap.add_argument('--group',required=True); ap.add_argument('--seconds',type=int,default=780); a=ap.parse_args()
    if not 1 <= a.seconds <= 780: raise SystemExit('Maximum local timeout: 780 seconds')
    p=pathlib.Path(__file__).resolve().parent.parent/'.env'
    data=dict(line.split('=',1) for line in p.read_text(encoding='utf-8').splitlines() if '=' in line)
    token=data['SALAD_API_KEY']; deadline=time.monotonic()+a.seconds
    while time.monotonic() < deadline: time.sleep(max(0,min(2,deadline-time.monotonic())))
    while True:
        try: print('Stop request status:',request_stop(a.org,a.project,a.group,token),flush=True)
        except Exception as exc: print('Stop request failed:',type(exc).__name__,flush=True)
        time.sleep(20)
if __name__=='__main__': main()
