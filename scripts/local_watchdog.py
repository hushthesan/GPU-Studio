"""Independent local safety monitor. Never starts a GPU; requests stop on uncertainty."""
import argparse,json,pathlib,re,time,urllib.request
PREP_MAX=3600; RUN_MAX=3600; POLL=10; MAX_GAP=45

def log_reason(reason):
    # Every past stop looked "spontaneous" after the fact because nothing
    # recorded *why* (#1803): this is the one place that decision is made,
    # so it is the one place that can write it down. Local-only (voice-data/
    # is already untracked), best-effort - a logging failure must never be
    # allowed to block or alter the actual stop decision above it.
    try:
        path=pathlib.Path(__file__).resolve().parent.parent/'voice-data'/'watchdog_stop_reasons.log'
        path.parent.mkdir(parents=True,exist_ok=True)
        with open(path,'a',encoding='utf-8') as f:
            f.write(f'{time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime())} local_watchdog {reason}\n')
    except Exception: pass

def update(lease,group,now):
    counts=group.get('current_state',{}).get('instance_status_counts',{})
    if any(not isinstance(counts.get(k),int) or counts[k]<0 for k in ('running_count','creating_count','allocating_count','stopping_count')): raise ValueError('Incomplete status')
    gap=now-lease['last'];
    if gap<0 or gap>MAX_GAP: raise ValueError('Monitoring interrupted')
    running=counts['running_count']>0
    # PREP_MAX only bounds the wait for the FIRST start (abandon a session
    # stuck allocating/pulling forever). Once it has ever run, only RUN_MAX
    # governs - otherwise a slow image pull eats into the user's actual
    # working time under the same 60-minute wall-clock deadline.
    has_run=lease['running'] or running
    if has_run: lease['charged']+=gap
    lease.update(last=now,running=running)
    if not has_run and now-lease['created']>=PREP_MAX: return True,'prep_max_exceeded'
    if lease['charged']>=RUN_MAX: return True,'run_max_exceeded'
    return False,None

def request_stop(org,project,group,token):
    if any(not re.fullmatch(r'[a-z][a-z0-9-]{1,62}',x) for x in (org,project,group)): raise ValueError('Invalid resource')
    url=f'https://api.salad.com/api/public/organizations/{org}/projects/{project}/containers/{group}/stop'
    req=urllib.request.Request(url,method='POST',headers={'Salad-Api-Key':token})
    with urllib.request.urlopen(req,timeout=10) as response:return response.status

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--org',required=True);ap.add_argument('--project',required=True);ap.add_argument('--group',required=True);a=ap.parse_args()
    if any(not re.fullmatch(r'[a-z][a-z0-9-]{1,62}',x) for x in (a.org,a.project,a.group)):raise SystemExit('Invalid resource')
    p=pathlib.Path(__file__).resolve().parent.parent/'.env';token=dict(x.split('=',1) for x in p.read_text().splitlines() if '=' in x)['SALAD_API_KEY']
    base=f'https://api.salad.com/api/public/organizations/{a.org}/projects/{a.project}/containers/{a.group}';start=time.monotonic();lease={'created':start,'last':start,'charged':0,'running':False};stop=False
    while True:
        # A single flaky poll of Salad's API (network blip, brief rate limit)
        # must not fail-closed the whole session: retry a few times, within
        # one POLL tick, before treating it as real monitoring loss. The
        # MAX_GAP check inside update() is untouched and still fails closed
        # if our own loop is genuinely stalled.
        group=None;last_exc=None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(urllib.request.Request(base,headers={'Salad-Api-Key':token}),timeout=10) as r:group=json.load(r)
                break
            except Exception as e:
                last_exc=e
                if attempt<2:time.sleep(2)
        try:
            if group is None:raise last_exc
            if not stop:
                stop,reason=update(lease,group,time.monotonic())
                if stop:log_reason(reason)
            c=group.get('current_state',{}).get('instance_status_counts',{})
            if stop and group.get('current_state',{}).get('status')=='stopped' and all(c.get(k)==0 for k in ('running_count','creating_count','allocating_count','stopping_count')): print('Stopped confirmed',flush=True);return
        except Exception as e:
            if not stop:log_reason('monitoring_unavailable:'+type(e).__name__)
            stop=True;print('Monitoring unavailable:',type(e).__name__,flush=True)
        if stop:
            try:print('Stop request:',request_stop(a.org,a.project,a.group,token),flush=True)
            except Exception as e:print('Stop retry:',type(e).__name__,flush=True)
        time.sleep(POLL)
if __name__=='__main__':main()
