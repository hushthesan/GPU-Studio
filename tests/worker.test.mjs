import assert from 'node:assert/strict';
import {Guard,evaluate,confirmedStopped} from '../watchdog/worker.js';
const counts={running_count:0,creating_count:0,allocating_count:0,stopping_count:0};
const group=(n=0,status='running')=>({current_state:{status,instance_status_counts:{...counts,running_count:n}}});
const initial={created:1000,last_poll:1000,charged_ms:0,was_running:false,stop_requested:false};
assert.equal(evaluate(initial,group(0),11000).charged_ms,0);
let lease=evaluate(initial,group(1),11000);assert.equal(lease.charged_ms,10000);
lease=evaluate(lease,group(0),21000);assert.equal(lease.charged_ms,20000);
assert.throws(()=>evaluate(initial,group(0),50000));
assert.equal(evaluate({...initial,charged_ms:3580000},group(1),11000).stop_requested,false);
assert.equal(evaluate({...initial,charged_ms:3590000},group(1),11000).stop_requested,true);
assert.equal(evaluate({...initial,created:-3600000},group(0),11000).stop_requested,true);
// Regression for the VideoStudio incident: once the instance has started
// running, PREP_MAX must stop applying as an absolute wall-clock deadline -
// a slow image pull eating most of the 60-minute prep window must not then
// cut off a session that has barely been running, with charged_ms nowhere
// near RUN_MAX.
assert.equal(evaluate({...initial,was_running:true,charged_ms:100000,created:0,last_poll:3600000-10},group(1),3600000+100).stop_requested,false);
assert.equal(evaluate({...initial,was_running:false,created:0,last_poll:3600000-10},group(0),3600000+100).stop_requested,true);
// stop_reason is diagnostic only (#1803): it must name the branch that
// fired without changing stop_requested's own value above.
assert.equal(evaluate({...initial,charged_ms:3590000},group(1),11000).stop_reason,'run_max_exceeded');
assert.equal(evaluate({...initial,created:-3600000},group(0),11000).stop_reason,'prep_max_exceeded');
assert.equal(evaluate(initial,group(1),11000).stop_reason,null);
assert.equal(confirmedStopped(group(0,'stopped')),true);assert.equal(confirmedStopped(group(1,'stopped')),false);
const data=new Map();let alarm=0;const storage={get:async k=>data.get(k),put:async(k,v)=>data.set(k,v),setAlarm:async v=>{alarm=v},getAlarm:async()=>alarm};
const g=new Guard({storage},{SALAD_ORG:'org',SALAD_PROJECT:'project',SALAD_GROUP:'group',SALAD_API_KEY:'secret'});
assert.equal((await g.fetch(new Request('https://test/arm',{method:'POST'}))).status,200);assert.ok(alarm>Date.now());
assert.equal((await g.fetch(new Request('https://test/arm',{method:'POST'}))).status,409);
globalThis.fetch=async url=>Response.json(url.endsWith('/containers')?{items:[{...group(0),name:'group'}]}:group(0));await g.alarm();assert.equal(data.get('last').state,'monitoring');
globalThis.fetch=async()=>{throw Error('network')};await g.alarm();assert.equal(data.get('last').state,'stopping');assert.ok(alarm>Date.now());

// Two independent studios (Voice/Video), each its own Guard Durable Object with
// its own storage, race to arm at the same time. Each guard only learns about
// the other group through Salad's own /containers list (polled once per alarm
// tick) — there is no direct coordination between the two DOs. This checks
// that once both groups are actually running, BOTH guards converge on
// stop_requested after their next tick, so no pair of studios can stay up
// together beyond one POLL interval, however the two /arm calls interleaved.
{
 const voiceData=new Map();let voiceAlarm=0;
 const voiceStorage={get:async k=>voiceData.get(k),put:async(k,v)=>voiceData.set(k,v),setAlarm:async v=>{voiceAlarm=v},getAlarm:async()=>voiceAlarm};
 const videoData=new Map();let videoAlarm=0;
 const videoStorage={get:async k=>videoData.get(k),put:async(k,v)=>videoData.set(k,v),setAlarm:async v=>{videoAlarm=v},getAlarm:async()=>videoAlarm};
 const voiceGuard=new Guard({storage:voiceStorage},{SALAD_ORG:'org',SALAD_PROJECT:'project',SALAD_GROUP:'gpu-voice-manual',SALAD_API_KEY:'secret'});
 const videoGuard=new Guard({storage:videoStorage},{SALAD_ORG:'org',SALAD_PROJECT:'project',SALAD_GROUP:'gpu-video-manual',SALAD_API_KEY:'secret'});
 // Both /arm within the same instant: nothing prevents this at the DO layer
 // (each has an empty lease history), so both succeed — exactly the race the
 // test is meant to cover.
 const [armVoice,armVideo]=await Promise.all([
  voiceGuard.fetch(new Request('https://test/arm',{method:'POST'})),
  videoGuard.fetch(new Request('https://test/arm',{method:'POST'})),
 ]);
 assert.equal(armVoice.status,200);assert.equal(armVideo.status,200);
 // Both Salad groups actually came up — this is the real-world state once
 // each studio's own start script has told Salad to start its container.
 const bothRunning=(name)=>({...group(1),name});
 const containersList={items:[bothRunning('gpu-voice-manual'),bothRunning('gpu-video-manual')]};
 let stopCalls=0;
 globalThis.fetch=async url=>{
  if(url.endsWith('/containers'))return Response.json(containersList);
  if(url.endsWith('/stop')){stopCalls++;return Response.json({});}
  return Response.json(group(1));
 };
 await voiceGuard.alarm();
 await videoGuard.alarm();
 assert.equal(voiceData.get('lease').stop_requested,true,'voice guard must self-stop when another group is running');
 assert.equal(videoData.get('lease').stop_requested,true,'video guard must self-stop when another group is running');
 assert.ok(stopCalls>=2,'each guard must have issued its own stop request');
 // The cross-group check is exactly the branch that made past stops on a
 // perfectly healthy session look "spontaneous" (#1803) - it must now say so.
 assert.equal(voiceData.get('last').stop_reason,'other_group_not_stopped');
 assert.equal(videoData.get('last').stop_reason,'other_group_not_stopped');
}

console.log('Worker simulations OK: 60 min, paid time, transitions, missing data, interruption, stop and rearm protections, Voice/Video mutual exclusion under a simultaneous arm race');
