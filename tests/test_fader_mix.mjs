import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
const js = fs.readFileSync(new URL('../server/web/static/fader_mix.js', import.meta.url), 'utf8');
const create = vm.runInNewContext(js + '\ncreateFaderMix');
const tick = () => new Promise(resolve => setImmediate(resolve));
const left = {kind:'local',play_url:'left'}, right = {kind:'youtube',play_url:'right'};
const deck = source => ({playing:true, ready:true, preload_source:source});
function setup(slots) {
  const prepared = new Map();
  const handle = create({
    prepared, slots, sourceId: s => s.play_url, destroyEntry:k => prepared.delete(k),
    prepare(key, source) {
      const entry = {container:{style:{}}, readyPromise:Promise.resolve(), plays:0};
      const play = () => entry.plays++;
      if (source.kind === 'youtube') entry.player = {mute(){},playVideo:play};
      else entry.videoEl = {play};
      prepared.set(key,entry);
    },
    untilPlaying:tick, report:assert.fail
  });
  const state = {type:'state',provider:'direct_memory',link_connected:true,source:left,decks:{1:deck(left),2:deck(right)}};
  handle({type:'standby',source:{play_url:'standby'}});
  handle(state);
  const cc = (l,r) => handle({type:'faders',status:'connected',levels:[l,r]});
  const style = name => prepared.get('mix:'+name).container.style;
  return {handle,cc,state,style,prepared};
}
test('long blend is continuous and ignores MASTER without restarting either layer', async () => {
  const {handle,cc,state,style,prepared}=setup();
  cc(127,0); await tick(); await tick();
  assert.equal(style('right').opacity,'0');
  cc(127,127);
  assert.equal(style('left').opacity,'1');
  assert.equal(style('right').opacity,'0.5');
  handle({type:'switch',source:right});
  handle({...state,source:right,tempo_master_deck:2});
  assert.equal(style('right').opacity,'0.5');
  cc(30,90);
  assert.equal(style('right').opacity,'0.75');
  cc(0,127);
  assert.equal(style('right').opacity,'1');
  cc(127,0);
  assert.equal(style('right').opacity,'0');
  for (const entry of prepared.values()) assert.equal(entry.plays,1);
});
test('both closed fade to standby, reopening restores mix, stop stays black', async () => {
  const {handle,cc,style,prepared}=setup();
  cc(90,90); await tick(); await tick();
  cc(0,0);
  assert.equal(style('idle').opacity,'1');
  assert.match(style('idle').transition,/850ms/);
  assert.equal(style('right').opacity,'0.5');
  cc(0,100);
  assert.equal(style('idle').opacity,'0');
  assert.equal(style('right').opacity,'1');
  handle({type:'stop'}); cc(127,127);
  assert.equal(prepared.size,0);
});
test('missing MIDI uses regular video and a stopped deck cannot steal the blend', async () => {
  const {handle,cc,style,state}=setup();
  cc(null,127); await tick(); await tick();
  assert.equal(style('left').opacity,'1');
  assert.equal(style('right').opacity,'0');
  cc(50,127); await tick(); await tick();
  handle({...state,decks:{1:deck(left),2:{...deck(right),playing:false}}});
  assert.equal(style('right').opacity,'0');
  handle({type:'faders',status:'offline',levels:[null,null]});
  assert.equal(style('left').opacity,'1');
});

test('live inversion fixes a closed playing channel, fixed URLs stay pinned', async () => {
  for (const slots of [undefined, ['1','2']]) {
    const {handle,cc,state,style}=setup(slots);
    state.decks[2].playing=false;
    handle(state);
    cc(0,127); await tick(); await tick();
    assert.equal(style('idle').opacity,'1');
    handle({...state,flx4_swapped:true});
    assert.equal(style('idle').opacity, slots ? '1' : '0');
    assert.equal(style('left').opacity,'1');
    cc(0,0);
    assert.equal(style('idle').opacity,'1');
  }
});
test('manual output survives heartbeat, movement restores the faders', async () => {
  const {handle,cc,state,style}=setup();
  state.decks[2].playing=false;
  handle(state);
  cc(0,127); await tick(); await tick();
  handle({type:'switch',manual_output:true,source:left});
  cc(0,127);
  assert.equal(style('idle').opacity,'0');
  assert.equal(style('left').opacity,'1');
  cc(0,120);
  assert.equal(style('idle').opacity,'1');
  cc(0,0);
  handle({type:'switch',manual_output:true,source:left});
  assert.equal(style('idle').opacity,'1');
});
