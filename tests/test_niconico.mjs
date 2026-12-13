import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const js=fs.readFileSync(new URL('../server/web/static/niconico.js',import.meta.url),'utf8');
function setup(){
  const sent=[], frame={style:{},remove(){this.removed=true;},contentWindow:{postMessage(m,o){sent.push(m);}}};
  let receive, success=0, errors=0;
  const window={addEventListener(k,f){receive=f;},removeEventListener(){receive=null;}};
  const create=vm.runInNewContext(js+'\ncreateNicoPlayer',{window,document:{createElement:()=>frame},setTimeout,clearTimeout});
  const player=create({appendChild(){}},'nico:sm9',{ready(){},playing(){success++;},error(){errors++;}});
  const playerId=new URL(frame.src).searchParams.get('playerId');
  function emit(eventName,data={},extra={}){
    receive({origin:'https://embed.nicovideo.jp',source:frame.contentWindow,
      data:{eventName,data,playerId,sourceConnectorType:0},...extra});
  }
  return {player,emit,sent,frame,success:()=>success,errors:()=>errors};
}
test('isolates decks and accepts only muted, advancing video with comments hidden',()=>{
  const p=setup();
  try{
    p.emit('error',{},{source:{}});
    p.emit('error',{},{origin:'https://example.org'});
    p.emit('loadComplete');
    assert.ok(!p.sent.some(m=>m.eventName==='play'));
    p.player.playVideo();
    assert.equal(p.sent.at(-1).eventName,'play');
    assert.equal(p.sent.at(-2).data.commentVisibility,false);
    p.emit('playerStatusChange',{playerStatus:2});
    p.emit('playerMetadataChange',{muted:true,showComment:true,currentTime:1000});
    p.emit('playerMetadataChange',{showComment:false,currentTime:2000});
    assert.equal(p.success(),0);
    p.emit('playerMetadataChange',{currentTime:2600});
    assert.equal(p.success(),1);
    p.emit('playerStatusChange',{playerStatus:4});
    assert.equal(p.sent.find(m=>m.eventName==='seek').data.time,0);
  }finally{p.player.destroy();}
});
test('external player errors remove the iframe and never confirm playback',()=>{
  const p=setup();
  p.player.playVideo();
  p.emit('loadComplete');
  p.emit('error');
  assert.equal(p.success(),0);
  assert.equal(p.errors(),1);
  assert.ok(p.frame.removed);
});
