// VoiceStudio safety: at most 60 minutes of preparation and 60 minutes of billable runtime.
const PREP_MAX=60*60*1000, RUN_MAX=60*60*1000, POLL=10000, MAX_GAP=45000;
export function confirmedStopped(group) {
  const s=group?.current_state,c=s?.instance_status_counts;
  return s?.status==='stopped' && c && ['running_count','creating_count','allocating_count','stopping_count'].every(k=>Number.isInteger(c[k])&&c[k]===0);
}
function base(env) {
  for(const k of ['SALAD_ORG','SALAD_PROJECT','SALAD_GROUP']) if(!/^[a-z][a-z0-9-]{1,62}$/.test(env[k]||'')) throw Error('Invalid resource');
  return `https://api.salad.com/api/public/organizations/${env.SALAD_ORG}/projects/${env.SALAD_PROJECT}/containers/${env.SALAD_GROUP}`;
}
export function evaluate(lease, group, now) {
  const c=group?.current_state?.instance_status_counts;
  if(!c || !['running_count','creating_count','allocating_count','stopping_count'].every(k=>Number.isInteger(c[k])&&c[k]>=0)) throw Error('Invalid status');
  const elapsed=now-lease.last_poll;
  if(elapsed<0||elapsed>MAX_GAP) throw Error('Monitoring gap');
  const isRunning=c.running_count>0;
  // PREP_MAX bounds only the wait for the instance to FIRST start running
  // (abandon a session stuck allocating/pulling forever). Once it has ever
  // run, only RUN_MAX governs - otherwise a slow image pull (e.g. a large,
  // uncached model image) silently eats into the user's actual working time
  // under the same 60-minute wall-clock deadline, stopping a session that
  // had barely been in active use.
  const hasRun=lease.was_running||isRunning;
  const charged=lease.charged_ms+(hasRun?elapsed:0);
  const prepExceeded=!hasRun&&now>=lease.created+PREP_MAX, runExceeded=charged>=RUN_MAX;
  // Every past "spontaneous" stop looked unexplained only because nothing
  // recorded which condition fired (#1803); stop_reason is diagnostic only
  // and never changes stop_requested's own value below.
  const reason=lease.stop_reason||(prepExceeded?'prep_max_exceeded':runExceeded?'run_max_exceeded':null);
  return {...lease,charged_ms:charged,was_running:isRunning,last_poll:now,stop_requested:lease.stop_requested||prepExceeded||runExceeded,stop_reason:reason};
}
// A single flaky poll of Salad's API (network blip, brief rate limit) must
// not fail-closed the whole session: retry a couple of times, comfortably
// inside one POLL tick, before letting the caller treat it as real
// monitoring loss. PREP_MAX/RUN_MAX/MAX_GAP enforcement is untouched.
async function fetchRetry(url,opts,tries=3){
 let lastErr;
 for(let i=0;i<tries;i++){
  try{const r=await fetch(url,opts);if(r.ok)return r;lastErr=new Error('HTTP '+r.status);}
  catch(e){lastErr=e;}
  if(i<tries-1)await new Promise(res=>setTimeout(res,1500));
 }
 throw lastErr;
}
export class Guard {
 constructor(state,env){this.state=state;this.env=env;}
 async fetch(req){
  const url=new URL(req.url),storage=this.state.storage;
  if(req.method==='POST'&&url.pathname==='/arm'){
   const previous=await storage.get('lease'),last=await storage.get('last');
   if(previous && (last?.state!=='confirmed_stopped'||await storage.getAlarm())) return Response.json({error:'active protection'}, {status:409});
   const now=Date.now(),lease={created:now,last_poll:now,charged_ms:0,was_running:false,stop_requested:false,stop_reason:null};
   await storage.put('lease',lease);await storage.put('last',null);await storage.setAlarm(now+POLL);
   return Response.json({armed:true,prep_deadline:now+PREP_MAX,run_limit_ms:RUN_MAX});
  }
  if(req.method==='POST'&&url.pathname==='/stop'){
   const lease=await storage.get('lease');if(!lease)return Response.json({error:'no lease'}, {status:409});
   lease.stop_requested=true;lease.stop_reason=lease.stop_reason||'explicit_stop_request';await storage.put('lease',lease);await storage.setAlarm(Date.now()+1000);
   return Response.json({requested:true},{status:202});
  }
  if(req.method==='GET'&&url.pathname==='/status')return Response.json({server_now:Date.now(),lease:await storage.get('lease'),alarm:await storage.getAlarm(),last:await storage.get('last')});
  return new Response('Not found',{status:404});
 }
 async alarm(){
  const storage=this.state.storage;let lease=await storage.get('lease');if(!lease)return;
  const headers={'Salad-Api-Key':this.env.SALAD_API_KEY};let endpoint;
  try{
   if(!this.env.SALAD_API_KEY)throw Error('Missing key');endpoint=base(this.env);
   const before=await fetchRetry(endpoint,{headers,signal:AbortSignal.timeout(10000)});const group=await before.json();
   if(!lease.stop_requested){
    const list=await fetchRetry(`https://api.salad.com/api/public/organizations/${this.env.SALAD_ORG}/projects/${this.env.SALAD_PROJECT}/containers`,{headers,signal:AbortSignal.timeout(10000)});
    const all=await list.json();
    if(!Array.isArray(all.items)||!all.items.some(x=>x.name===this.env.SALAD_GROUP)||all.items.some(x=>x.name!==this.env.SALAD_GROUP&&(x.autostart_policy!==false||!confirmedStopped(x)))){lease.stop_requested=true;lease.stop_reason=lease.stop_reason||'other_group_not_stopped';}
   }
   try{lease=evaluate(lease,group,Date.now());}catch(e){lease.stop_requested=true;lease.stop_reason=lease.stop_reason||('evaluate_error:'+(e&&e.message||'unknown'));}
   if(lease.stop_requested){
    if(!confirmedStopped(group))await fetchRetry(endpoint+'/stop',{method:'POST',headers,signal:AbortSignal.timeout(10000)});
    const check=await fetchRetry(endpoint,{headers,signal:AbortSignal.timeout(10000)});
    if(confirmedStopped(await check.json())){await storage.put('lease',lease);await storage.put('last',{state:'confirmed_stopped',at:Date.now(),charged_ms:lease.charged_ms,stop_reason:lease.stop_reason});return;}
   }
  }catch(e){
   lease.stop_requested=true;lease.stop_reason=lease.stop_reason||('guard_error:'+(e&&e.message||'unknown'));
   try{endpoint=endpoint||base(this.env);await fetchRetry(endpoint+'/stop',{method:'POST',headers,signal:AbortSignal.timeout(10000)});}catch(_){}
  }
  await storage.put('lease',lease);await storage.put('last',{state:lease.stop_requested?'stopping':'monitoring',at:Date.now(),charged_ms:lease.charged_ms,stop_reason:lease.stop_reason||null});
  await storage.setAlarm(Date.now()+POLL);
 }
}
export default {async fetch(req,env){const token=env.GUARD_TOKEN;if(!token||req.headers.get('Authorization')!==`Bearer ${token}`)return new Response('Unauthorized',{status:401});return env.GUARD.get(env.GUARD.idFromName('single-test')).fetch(req);}};
