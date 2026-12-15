// PoC safety guard. No endpoint starts a GPU. Validate against a mock before deployment.
export function confirmedStopped(group) {
  const s = group?.current_state, c = s?.instance_status_counts;
  return s?.status === 'stopped' && c &&
    ['running_count','creating_count','allocating_count','stopping_count'].every(k => Number.isInteger(c[k]) && c[k] === 0);
}
function base(env) {
  for (const k of ['SALAD_ORG','SALAD_PROJECT','SALAD_GROUP'])
    if (!/^[a-z][a-z0-9-]{1,62}$/.test(env[k] || '')) throw Error('Invalid configured resource');
  return `https://api.salad.com/api/public/organizations/${env.SALAD_ORG}/projects/${env.SALAD_PROJECT}/containers/${env.SALAD_GROUP}`;
}
export class Guard {
  constructor(state, env) { this.state=state; this.env=env; }
  async fetch(req) {
    const url = new URL(req.url);
    if (req.method === 'POST' && url.pathname === '/arm') {
      const now=Date.now(), old=await this.state.storage.get('deadline');
      const last=await this.state.storage.get('last');
      if (old && (last?.state !== 'confirmed_stopped' || await this.state.storage.getAlarm())) return Response.json({error:'already armed; cannot extend deadline'}, {status:409});
      await this.state.storage.put('last', null);
      const deadline=now+13*60*1000;
      await this.state.storage.put('deadline', deadline);
      await this.state.storage.setAlarm(deadline);
      return Response.json({armed:true,deadline});
    }
    if (req.method === 'POST' && url.pathname === '/stop') {
      await this.state.storage.put('deadline', Date.now());
      await this.state.storage.setAlarm(Date.now()+1000);
      return Response.json({requested:true}, {status:202});
    }
    if (req.method === 'GET' && url.pathname === '/status') {
      return Response.json({server_now:Date.now(),deadline:await this.state.storage.get('deadline'),alarm:await this.state.storage.getAlarm(),last:await this.state.storage.get('last')});
    }
    return new Response('Not found',{status:404});
  }
  async alarm() {
    let state='unconfirmed';
    try {
      const headers={'Salad-Api-Key':this.env.SALAD_API_KEY};
      if (!this.env.SALAD_API_KEY) throw Error('Missing credentials');
      const endpoint=base(this.env);
      const before=await fetch(endpoint,{headers,signal:AbortSignal.timeout(10000)});
      if (!before.ok) throw Error('Status request failed');
      if (confirmedStopped(await before.json())) state='confirmed_stopped';
      else {
        await fetch(endpoint+'/stop',{method:'POST',headers,signal:AbortSignal.timeout(10000)});
        const check=await fetch(endpoint,{headers,signal:AbortSignal.timeout(10000)});
        if (!check.ok) throw Error('Status request failed');
        if (confirmedStopped(await check.json())) state='confirmed_stopped';
      }
    } catch (_) { state='unconfirmed'; }
    await this.state.storage.put('last',{state,at:Date.now()});
    // Keep retrying until positively confirmed; alarms and platform availability remain best effort.
    if (state !== 'confirmed_stopped') await this.state.storage.setAlarm(Date.now()+20000);
  }
}
export default {
  async fetch(req, env) {
    const token=env.GUARD_TOKEN;
    if (!token || req.headers.get('Authorization') !== `Bearer ${token}`) return new Response('Unauthorized',{status:401});
    return env.GUARD.get(env.GUARD.idFromName('single-test')).fetch(req);
  }
};
