import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const source = fs.readFileSync(new URL('../server/web/static/output.js', import.meta.url), 'utf8');
async function setup() {
  let timer, events;
  const calls = [];
  const el = () => ({style:{}, appendChild(){}, remove(){}});
  class Player {
    constructor(id, opts) { events = opts.events; }
    mute(){}
    cuePlaylist(ids) { calls.push('cue:' + ids.join(',')); }
    setLoop(on) { calls.push('loop:' + on); }
    getPlayerState() { return 1; }
    getDuration() { return this.duration ?? 100; }
    getCurrentTime() { return this.time ?? 1; }
    seekTo(t) { calls.push('seek:' + t); }
    playVideo() { calls.push('play'); }
    stopVideo(){}
    destroy(){}
  }
  const ctx = {
    window:{}, document:{getElementById:el, createElement:el}, console:{log(){}},
    YT:{Player, PlayerState:{PLAYING:1,ENDED:0,PAUSED:2}},
    setTimeout(){}, setInterval(fn){timer=fn; return 1;}, clearInterval(){timer=null;}
  };
  vm.runInNewContext(source.replace('  init();', `
    window.api = {prepare, destroyEntry, show(){activeKey='song';}};
  `),ctx);
  ctx.window.onYouTubeIframeAPIReady();
  const api = ctx.window.api;
  const entry = await api.prepare('song',{kind:'youtube',video_id:'clip'});
  const target = entry.player;
  events.onReady({target});
  const state = data => events.onStateChange({target,data});
  state(5);
  await entry.readyPromise;
  return {calls, api, entry, target, state, tick:()=>timer(), cleared:()=>!timer};
}
for (const mix of [false,true]) {
  test('single clip loops before recommendations, mix=' + mix, async () => {
    const {calls,api,entry,target,state,tick,cleared}=await setup();
    assert.deepEqual(calls,['cue:clip','loop:true']);
    if (mix) entry.wanted=true;
    else api.show();
    state(1);
    for(let i=0;i<8;i++) tick();
    target.time=98.4; tick();
    assert.equal(calls.length,2);
    target.time=98.6; tick(); tick();
    assert.deepEqual(calls.slice(2),['seek:0']);
    target.time=1; tick();
    target.time=99; tick();
    assert.equal(calls.length,4);
    state(0);
    assert.deepEqual(calls.slice(4),['seek:0','play']);
    api.destroyEntry('song');
    assert.ok(cleared());
    state(0);
    assert.equal(calls.length,6);
  });
}
test('inactive and growing live layers are not rewound',async()=>{
  const {calls,api,target,state,tick}=await setup();
  target.time=99; state(1);
  for(let i=0;i<10;i++) tick();
  state(0);
  api.show();
  for(let i=1;i<=10;i++) {
    target.duration=100+i;
    target.time=target.duration-0.5;
    tick();
  }
  assert.equal(calls.length,2);
});
