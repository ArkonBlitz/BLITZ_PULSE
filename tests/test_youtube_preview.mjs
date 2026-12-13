import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const script = fs.readFileSync(new URL('../server/web/static/youtube_preview.js',import.meta.url),'utf8');
function preview() {
  let events, muted=false, destroyed=false;
  const controller = new AbortController();
  const context = {document:{createElement:()=>({})}, setTimeout, clearTimeout};
  const start = vm.runInNewContext(script+'\npreviewPlayback',context);
  const api = {PlayerState:{PLAYING:1},Player:class {
    constructor(el,options){events=options.events;}
    destroy(){destroyed=true;}
  }};
  const result = start(api,{replaceChildren(){}},'abcdefghijk',controller.signal);
  const target={mute(){muted=true;},playVideo(){assert.ok(muted);},
    getVideoData:()=>({video_id:'abcdefghijk'}),getPlayerState:()=>1};
  events.onReady({target});
  return {result,events,target,controller,destroyed:()=>destroyed};
}
test('only sustained playback in the muted preview succeeds',async()=>{
  const p=preview();
  p.events.onStateChange({data:1,target:p.target});
  await p.result;
  assert.ok(p.destroyed());
});
for(const data of [2,5,100,101,150,153]){
  test('player error '+data+' after cue rejects saving',async()=>{
    const p=preview();
    p.events.onStateChange({data:5,target:p.target});
    p.events.onError({data});
    await assert.rejects(p.result,new RegExp(String(data)));
    assert.ok(p.destroyed());
  });
}
test('cancel and autoplay rejection never confirm',async()=>{
  const p=preview(); p.controller.abort();
  await assert.rejects(p.result);
  const q=preview(); q.events.onAutoplayBlocked();
  await assert.rejects(q.result);
});
