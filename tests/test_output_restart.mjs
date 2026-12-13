import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

const script = fs.readFileSync(new URL('../server/web/static/output.js', import.meta.url), 'utf8');
const body = script.slice(script.indexOf('async function restartFromBeginning('), script.indexOf('function handleMessage('));
function harness(entry, activeKey = 'song') {
  const ctx = { prepared: new Map([['song', entry]]), activeKey,
    sourceId: s => s.id, report: () => {}, retryPlayback: () => { ctx.playCalls++; }, playCalls: 0 };
  return { ctx, restart: vm.runInNewContext(`${body}; restartFromBeginning`, ctx) };
}
test('local foreground and background seek together and resume', async () => {
  const entry = { readyPromise: Promise.resolve(), videoEl: { currentTime: 50 }, bgEl: { currentTime: 50 } };
  const { restart, ctx } = harness(entry);
  await restart('song');
  assert.equal(entry.videoEl.currentTime, 0);
  assert.equal(entry.bgEl.currentTime, 0);
  assert.equal(ctx.playCalls, 1);
});
test('YouTube seeks even if the visible layer has a different key after reconnect', async () => {
  const seeks = [];
  const entry = { readyPromise: Promise.resolve(), srcId: 'yt-id', player: { seekTo: (...args) => seeks.push(args) } };
  const { restart, ctx } = harness(entry);
  await restart('renamed-song', { id: 'yt-id' });
  assert.deepEqual(seeks, [[0, true]]);
  assert.equal(ctx.playCalls, 1);
});
test('hidden preload seeks without starting playback', async () => {
  const entry = { readyPromise: Promise.resolve(), videoEl: { currentTime: 80 } };
  const { restart, ctx } = harness(entry, 'fallback');
  await restart('song');
  assert.equal(entry.videoEl.currentTime, 0);
  assert.equal(ctx.playCalls, 0);
});
test('an evicted pending player is not touched', async () => {
  let ready;
  const entry = { readyPromise: new Promise(resolve => { ready = resolve; }), videoEl: { currentTime: 80 } };
  const { restart, ctx } = harness(entry);
  const pending = restart('song');
  ctx.prepared.clear();
  ready();
  await pending;
  assert.equal(entry.videoEl.currentTime, 80);
  assert.equal(ctx.playCalls, 0);
});

test('a song still loading cannot replace a newer fallback request', async () => {
  let ready;
  const song = { readyPromise: new Promise(resolve => { ready = resolve; }), container: { style: {} } };
  const idle = { readyPromise: Promise.resolve(), container: { style: {} } };
  const fades = [];
  const ctx = { activeKey: null, activationVersion: 0, performance,
    prepared: new Map(), activating: new Set(), defaultFadeMs: 0,
    sourceId: s => s.id, report: () => {}, untilPlaying: async () => {},
    fadeIn: key => fades.push(key),
    prepare: async key => { const entry = key === '__idle__' ? idle : song; ctx.prepared.set(key, entry); return entry; } };
  const activateBody = script.slice(script.indexOf('async function activate('), script.indexOf('function fadeIn('));
  const activate = vm.runInNewContext(`${activateBody}; activate`, ctx);
  const old = activate('song', { id: 'song' }, 0);
  await activate('__idle__', { id: 'idle' }, 0);
  ready();
  await old;
  assert.deepEqual(fades, ['__idle__']);
});
