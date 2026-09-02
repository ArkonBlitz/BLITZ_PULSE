import test from 'node:test';
import assert from 'node:assert/strict';
import {calibrate, classify, validRegions, StabilityGate, STALE_MS} from '../server/web/static/screen-master-core.mjs';

const patch = value => new Float32Array(96).fill(value);
const pair = (a, b) => [patch(a), patch(b)];
const samples = (a, b) => Array.from({length: 6}, () => pair(a, b));
const model = () => calibrate(samples(.8, .2), samples(.2, .8));

test('both labelled on/off states identify their deck', () => {
  assert.equal(classify(model(), pair(.8, .2)).deck, 1);
  assert.equal(classify(model(), pair(.2, .8)).deck, 2);
});
test('small display noise is tolerated', () => assert.equal(classify(model(), pair(.79, .22)).deck, 1));
test('both on, both off, black and unrelated screens are unknown', () => {
  for (const [a, b] of [[.8,.8],[.2,.2],[0,0],[1,1],[.5,.5]]) assert.equal(classify(model(), pair(a,b)).deck, null);
});
test('only one matching deck does not suffice', () => assert.equal(classify(model(), pair(.8, .45)).deck, null));
test('matching words with no light change cannot be calibrated', () => assert.throws(() => calibrate(samples(.3,.3),samples(.3,.3))));
test('tiny changes such as noise cannot stand in for on/off contrast', () => assert.throws(() => calibrate(samples(.4,.4),samples(.41,.39))));
test('a moving waveform inside a selected area fails calibration', () => {
  const first = samples(.8,.2); first[2] = pair(.6,.5);
  assert.throws(() => calibrate(first, samples(.2,.8)));
});
test('one changed button is insufficient even if the other is constant', () => assert.throws(() => calibrate(samples(.8,.2),samples(.2,.2))));
test('insufficient samples and inconsistent patch sizes are rejected', () => {
  assert.throws(() => calibrate(samples(.8,.2).slice(0,2), samples(.2,.8)));
  const second = samples(.2,.8); second[1][0] = new Float32Array(12);
  assert.throws(() => calibrate(samples(.8,.2),second));
});
test('NaN, infinity and invalid pixel ranges are rejected', () => {
  for (const value of [NaN, Infinity, -1, 2]) {
    const first = samples(.8,.2); first[0][0][1] = value;
    assert.throws(() => calibrate(first,samples(.2,.8)));
    assert.equal(classify(model(), pair(value,.2)).deck, null);
  }
});
test('regions must be distinct, finite and inside the window', () => {
  const a = {x:.1,y:.2,w:.12,h:.04}, b = {x:.6,y:.2,w:.12,h:.04};
  assert.ok(validRegions([a,b]));
  for (const other of [a, {...b,x:1}, {...b,w:NaN}, {...b,h:0}, {...b,w:.5}]) assert.equal(validRegions([a,other]),false);
});
function confirmed(deck = 1) {
  const gate = new StabilityGate();
  gate.observe(deck,0,1); gate.observe(deck,300,2); gate.observe(deck,600,3);
  return gate;
}
test('three frames across the hold interval confirm a deck', () => {
  const gate = new StabilityGate();
  assert.equal(gate.observe(1,0,1),null);
  assert.equal(gate.observe(1,100,2),null);
  assert.equal(gate.observe(1,200,3),null);
  assert.equal(gate.observe(1,600,4),1);
});
test('transient switches clear the old result and need fresh confirmation', () => {
  const gate = confirmed();
  assert.equal(gate.observe(2,800,4),null);
  assert.equal(gate.observe(1,1000,5),null);
  assert.equal(gate.observe(1,1300,6),null);
  assert.equal(gate.observe(1,1600,7),1);
});
test('unknown, explicit capture loss and stale capture clear immediately', () => {
  assert.equal(confirmed().observe(null,700,4),null);
  assert.equal(confirmed().invalidate(),null);
  const gate = confirmed();
  assert.equal(gate.current(600 + STALE_MS + 1),null);
  assert.equal(gate.deck,null);
});
test('repainting a cached frame cannot refresh a confirmed result', () => {
  const gate = confirmed();
  assert.equal(gate.observe(1,1500,3),1);
  assert.equal(gate.current(2101),null);
});
test('a gap in incoming frames requires re-confirmation', () => assert.equal(confirmed().observe(1,4000,4),null));
test('clock reversal and invalid timestamps never confirm', () => {
  assert.equal(confirmed().observe(1,100,4),null);
  assert.equal(confirmed().observe(1,NaN,4),null);
});
test('rapid frames alone cannot satisfy elapsed hold time', () => {
  const gate = new StabilityGate();
  for(let i=0;i<50;i++) assert.equal(gate.observe(1,i,i),null);
});
