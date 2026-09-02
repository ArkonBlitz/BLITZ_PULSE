import {calibrate, classify, validRegions, StabilityGate, SAMPLE_COUNT, STALE_MS} from './screen-master-core.mjs?v=20260903-1';

const $ = id => document.getElementById(id);
const canvas = $('frame'), overlay = $('selection'), video = $('video');
const ctx = canvas.getContext('2d', {willReadFrequently: true});
const ink = overlay.getContext('2d');
const tile = document.createElement('canvas');
tile.width = 32; tile.height = 16;
const tileCtx = tile.getContext('2d', {willReadFrequently: true});
const gate = new StabilityGate();
let stream = null, reader = null, generation = 0, source = 'none', geometry = '';
let regions = [null, null], choosing = null, anchor = null, dragging = null, regionError = '';
let examples = [null, null], model = null, collecting = null, lastFrameAt = null, lastFrameId = null;
let patches = null, resultDeck = null, lastLogKey = '', demoTimer = null, demoState = 1, demoPaused = false;
let selecting = false;
const started = performance.now();
const records = [];

function record(kind, fields = {}) {
  records.push({at_ms: Math.round(performance.now() - started), source, kind, ...fields});
  if (records.length > 500) records.shift();
}

function showResult(deck, reason) {
  resultDeck = deck;
  $('result').textContent = deck ? `MASTER: Deck ${deck}` : '不明';
  $('result').dataset.deck = deck || 'unknown';
  $('result-reason').textContent = reason;
  const key = `${source}:${deck}:${reason}`;
  if (key !== lastLogKey) {
    lastLogKey = key;
    record('result', {deck, reason});
    const item = document.createElement('li');
    item.textContent = `${new Date().toLocaleTimeString()}  ${deck ? `Deck ${deck}` : '不明'} — ${reason}`;
    $('history').prepend(item);
    while ($('history').children.length > 14) $('history').lastElementChild.remove();
  }
}

function resetExamples(message = '点灯状態を登録し直してください。', clearRegions = false) {
  examples = [null, null]; model = null; collecting = null; gate.reset();
  if (clearRegions) { regions = [null, null]; choosing = null; anchor = null; dragging = null; regionError = ''; }
  $('cal-status').textContent = message;
  $('cal-status').classList.remove('error');
  $('sample1').textContent = 'Deck 1をMASTERにして登録';
  $('sample2').textContent = 'Deck 2をMASTERにして登録';
  showResult(null, '見本を登録してください。');
  updateControls(); drawRegions();
}

function isFresh() {
  return lastFrameAt !== null && performance.now() - lastFrameAt <= STALE_MS
    && (source === 'demo' || (stream?.getVideoTracks()[0]?.readyState === 'live' && !stream.getVideoTracks()[0].muted));
}

function updateControls() {
  const ready = isFresh();
  $('region1').disabled = !ready; $('region2').disabled = !ready;
  $('sample1').disabled = !ready || !validRegions(regions) || !!collecting;
  $('sample2').disabled = $('sample1').disabled;
  $('stop').disabled = source === 'none';
  $('share').disabled = selecting;
  $('region1').setAttribute('aria-pressed', choosing === 0);
  $('region2').setAttribute('aria-pressed', choosing === 1);
  $('region-status').textContent = regionError || (choosing !== null
    ? `プレビューのDeck ${choosing + 1}のMASTERボタンをドラッグで囲んでください。`
    : regions.every(Boolean)
      ? 'Deck 1・Deck 2の範囲を指定しました。配置を変えたら指定し直してください。'
      : `範囲: Deck 1 ${regions[0] ? '指定済み' : '未指定'} / Deck 2 ${regions[1] ? '指定済み' : '未指定'}`);
}

function stopCapture(message = '取得を停止しました。') {
  generation++;
  if (reader) { reader.cancel().catch(() => {}); reader = null; }
  if (stream) stream.getTracks().forEach(t => t.stop());
  stream = null; video.srcObject = null;
  if (demoTimer) clearInterval(demoTimer);
  demoTimer = null; source = 'none'; geometry = ''; lastFrameId = null; lastFrameAt = null; patches = null;
  $('demo-controls').hidden = true; $('placeholder').hidden = false;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  resetExamples('新しくウィンドウを選んで登録してください。', true);
  $('capture-status').textContent = message;
  showResult(null, message);
  updateControls();
}

function drawRegions() {
  ink.clearRect(0, 0, overlay.width, overlay.height);
  regions.forEach((region, deck) => {
    if (!region) return;
    ink.strokeStyle = deck === 0 ? '#69baff' : '#f8c969'; ink.lineWidth = 3;
    ink.strokeRect(region.x * overlay.width, region.y * overlay.height, region.w * overlay.width, region.h * overlay.height);
    ink.fillStyle = ink.strokeStyle; ink.font = 'bold 16px sans-serif';
    ink.fillText(`Deck ${deck + 1}`, region.x * overlay.width, Math.max(18, region.y * overlay.height - 7));
  });
  if (dragging) {
    ink.strokeStyle = '#ffffff'; ink.lineWidth = 2;
    ink.strokeRect(dragging.x * overlay.width, dragging.y * overlay.height, dragging.w * overlay.width, dragging.h * overlay.height);
  }
}

function extractPatches() {
  if (!validRegions(regions)) return null;
  return regions.map(r => {
    tileCtx.drawImage(canvas, r.x * canvas.width, r.y * canvas.height, r.w * canvas.width, r.h * canvas.height, 0, 0, 32, 16);
    const rgba = tileCtx.getImageData(0, 0, 32, 16).data;
    const rgb = new Float32Array(32 * 16 * 3);
    for (let i = 0; i < 32 * 16; i++) for (let c = 0; c < 3; c++) rgb[i * 3 + c] = rgba[i * 4 + c] / 255;
    return rgb;
  });
}

function receiveFrame(image, width, height, frameId) {
  const now = performance.now();
  if (source === 'window' && (!stream || stream.getVideoTracks()[0].muted || stream.getVideoTracks()[0].readyState !== 'live')) {
    gate.reset(); return;
  }
  if (frameId === lastFrameId) return;
  if (!width || !height || width > 16384 || height > 16384) return;
  if (lastFrameAt !== null && now - lastFrameAt > STALE_MS) {
    gate.reset(); collecting = null;
    $('cal-status').textContent = model ? '取得が再開しました。判定を確認してください。' : '取得に間隔が空きました。登録をやり直してください。';
  }
  const nextGeometry = `${width}x${height}`;
  if (geometry && nextGeometry !== geometry) resetExamples('ウィンドウの大きさが変わりました。範囲から登録し直してください。', true);
  geometry = nextGeometry;
  lastFrameAt = now; lastFrameId = frameId;
  const scaledWidth = Math.min(1600, width), scaledHeight = Math.round(height * scaledWidth / width);
  if (canvas.width !== scaledWidth || canvas.height !== scaledHeight) {
    canvas.width = overlay.width = scaledWidth; canvas.height = overlay.height = scaledHeight;
  }
  ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
  $('placeholder').hidden = true;
  drawRegions();
  patches = extractPatches();
  if (collecting && patches) {
    collecting.frames.push(patches);
    $('cal-status').textContent = `Deck ${collecting.state + 1}がMASTERの見本を取得中… ${collecting.frames.length}/${SAMPLE_COUNT}`;
    if (collecting.frames.length >= SAMPLE_COUNT) {
      const state = collecting.state;
      examples[state] = collecting.frames;
      collecting = null;
      $(`sample${state + 1}`).textContent = `Deck ${state + 1}の見本を登録済み（取り直し）`;
      $('cal-status').textContent = 'もう一方のデッキをMASTERに切り替えて登録してください。';
      if (examples.every(Boolean)) {
        try {
          model = calibrate(...examples); gate.reset();
          $('cal-status').textContent = '登録完了。MASTERを1 → 2 → 1と切り替え、下の判定を確認してください。';
          $('cal-status').classList.remove('error');
          record('calibrated', {geometry, separations: model.templates.map(t => +t.separation.toFixed(3))});
        } catch (error) {
          model = null; gate.reset();
          $('cal-status').textContent = error.message; $('cal-status').classList.add('error');
          showResult(null, '見本を判別できません。登録し直してください。');
        }
      }
    }
  }
  if (model && patches) {
    const reading = classify(model, patches);
    const deck = gate.observe(reading.deck, now, frameId);
    showResult(deck, reading.deck && !deck ? '切り替えを確認中…' : reading.reason);
  }
  updateControls();
}

async function consumeFrames(id) {
  // Read capture frames independently of preview painting when Chromium exposes
  // TrackProcessor on Window. The fallback is conservative if rendering pauses.
  if (typeof MediaStreamTrackProcessor !== 'undefined') {
    const localReader = new MediaStreamTrackProcessor({track: stream.getVideoTracks()[0], maxBufferSize: 1}).readable.getReader();
    reader = localReader;
    try {
      while (id === generation) {
        const {value: frame, done} = await localReader.read();
        if (done) break;
        try {
          if (id === generation) receiveFrame(frame, frame.displayWidth, frame.displayHeight, frame.timestamp);
        } finally { frame.close(); }
      }
      if (id === generation) stopCapture('画面の取得が終了しました。');
    } catch {
      if (id === generation) stopCapture('画面を取得できなくなりました。ウィンドウを選び直してください。');
    }
  } else if (video.requestVideoFrameCallback) {
    const next = (_, metadata) => {
      if (id !== generation) return;
      if (stream.getVideoTracks()[0].muted) { gate.reset(); showResult(null, '取得が一時停止しています。'); }
      else receiveFrame(video, video.videoWidth, video.videoHeight, metadata.presentedFrames);
      video.requestVideoFrameCallback(next);
    };
    video.requestVideoFrameCallback(next);
  } else {
    stopCapture('このブラウザには対応していません。MacのChromeで開いてください。');
  }
}

$('share').onclick = async () => {
  if (!navigator.mediaDevices?.getDisplayMedia) {
    $('capture-status').textContent = '画面取得を利用できません。MacのChromeでlocalhostのこのページを開いてください。';
    return;
  }
  stopCapture(); selecting = true; updateControls();
  const id = generation;
  try {
    const selected = await navigator.mediaDevices.getDisplayMedia({
      video: {displaySurface: 'window', frameRate: {ideal: 6, max: 10}}, audio: false,
      selfBrowserSurface: 'exclude', monitorTypeSurfaces: 'exclude', surfaceSwitching: 'exclude', systemAudio: 'exclude',
    });
    if (id !== generation) { selected.getTracks().forEach(t => t.stop()); return; }
    const track = selected.getVideoTracks()[0];
    if (track.getSettings().displaySurface !== 'window') {
      selected.getTracks().forEach(t => t.stop());
      throw new Error('画面全体やタブではなく、「ウィンドウ」からrekordboxを選んでください。');
    }
    stream = selected; source = 'window'; video.srcObject = stream;
    track.onended = () => { if (id === generation) stopCapture('共有が終了しました。'); };
    track.onmute = () => {
      if (id !== generation) return;
      gate.reset(); collecting = null; lastFrameAt = null;
      showResult(null, 'ウィンドウの取得が一時停止しています。最小化を解除してください。');
      updateControls();
    };
    await video.play();
    if (id !== generation) return;
    $('capture-status').textContent = 'ウィンドウを取得中。プレビューがrekordboxであることを確認してください。';
    showResult(null, 'MASTERボタンの範囲と見本を登録してください。');
    record('capture_started');
    consumeFrames(id);
  } catch (error) {
    if (id === generation) stopCapture(error.name === 'NotAllowedError'
      ? '共有が許可されませんでした。macOSの画面収録設定とChromeの許可を確認してください。'
      : error.message || 'ウィンドウを取得できませんでした。');
  } finally { selecting = false; updateControls(); }
};

$('stop').onclick = () => stopCapture();
$('reset').onclick = () => resetExamples('範囲と見本を登録し直してください。', true);
for (let deck = 0; deck < 2; deck++) {
  $(`region${deck + 1}`).onclick = () => {
    choosing = deck; regionError = ''; updateControls();
  };
  $(`sample${deck + 1}`).onclick = () => {
    if (!isFresh() || !patches || !validRegions(regions)) return;
    model = null; gate.reset(); examples[deck] = null;
    collecting = {state: deck, frames: []};
    $('cal-status').classList.remove('error');
    showResult(null, '見本を登録中です。'); updateControls();
  };
}

function point(event) {
  const bounds = overlay.getBoundingClientRect();
  return {x: Math.min(1, Math.max(0, (event.clientX - bounds.left) / bounds.width)), y: Math.min(1, Math.max(0, (event.clientY - bounds.top) / bounds.height))};
}
overlay.onpointerdown = event => {
  if (choosing === null || !isFresh()) return;
  regionError = ''; updateControls();
  anchor = point(event); overlay.setPointerCapture(event.pointerId);
};
overlay.onpointermove = event => {
  if (!anchor) return;
  const end = point(event);
  dragging = {x: Math.min(anchor.x, end.x), y: Math.min(anchor.y, end.y), w: Math.abs(anchor.x - end.x), h: Math.abs(anchor.y - end.y)};
  drawRegions();
};
overlay.onpointerup = event => {
  if (!anchor || choosing === null) return;
  const end = point(event), candidate = {x: Math.min(anchor.x, end.x), y: Math.min(anchor.y, end.y), w: Math.abs(anchor.x - end.x), h: Math.abs(anchor.y - end.y)};
  anchor = null; dragging = null;
  const next = [...regions]; next[choosing] = candidate;
  const other = 1 - choosing;
  // Validate an individual region with a non-overlapping placeholder as needed.
  const probe = [...next];
  if (!probe[other]) probe[other] = {x: candidate.x > .5 ? 0 : .99, y: 0, w: .008, h: .008};
  if (!validRegions(probe)) {
    regionError = '範囲が大きすぎるか、小さすぎるか、重なっています。MASTERボタンだけを囲んでください。';
    updateControls();
  } else {
    regions = next; choosing = null; regionError = ''; resetExamples(); patches = extractPatches();
  }
  drawRegions();
};
overlay.onpointercancel = () => { anchor = null; dragging = null; drawRegions(); };

const demoImage = document.createElement('canvas'); demoImage.width = 1000; demoImage.height = 420;
function demoFrame() {
  if (demoPaused) return;
  const paint = demoImage.getContext('2d');
  paint.fillStyle = '#141921'; paint.fillRect(0, 0, 1000, 420);
  paint.fillStyle = '#c1cad6'; paint.font = '24px sans-serif';
  paint.fillText('操作練習用のサンプル — 実際のrekordboxではありません', 25, 45);
  [0, 1].forEach(deck => {
    const x = 90 + deck * 500;
    paint.fillStyle = '#e5eaf0'; paint.font = '28px sans-serif'; paint.fillText(`Deck ${deck + 1}`, x, 145);
    paint.fillStyle = demoState === deck + 1 ? '#e9ad28' : '#3e444c'; paint.fillRect(x, 200, 160, 48);
    paint.fillStyle = demoState === deck + 1 ? '#171b22' : '#b4bbc5'; paint.font = 'bold 22px sans-serif'; paint.fillText('MASTER', x + 28, 231);
  });
  receiveFrame(demoImage, 1000, 420, performance.now());
}
$('demo').onclick = () => {
  stopCapture(); source = 'demo'; demoPaused = false; demoState = 1;
  $('demo-controls').hidden = false; $('demo-pause').textContent = 'サンプル: 取得を止める';
  regions = [{x: .09, y: 200 / 420, w: .16, h: 48 / 420}, {x: .59, y: 200 / 420, w: .16, h: 48 / 420}];
  resetExamples('サンプルでは範囲を指定済みです。まずDeck 1の見本を登録してください。');
  $('capture-status').textContent = 'サンプルで操作を確認中です。実機の検出成功を示すものではありません。';
  demoFrame(); demoTimer = setInterval(demoFrame, 200); updateControls();
};
document.querySelectorAll('[data-demo]').forEach(button => button.onclick = () => { demoState = Number(button.dataset.demo); });
$('demo-pause').onclick = () => {
  demoPaused = !demoPaused;
  $('demo-pause').textContent = demoPaused ? 'サンプル: 取得を再開' : 'サンプル: 取得を止める';
};

document.querySelectorAll('[data-truth]').forEach(button => button.onclick = () => {
  const truth = Number(button.dataset.truth) || null;
  const actual = gate.current(performance.now());
  record('manual_check', {expected: truth, detected: actual, matches: truth === actual, calibrated: !!model});
  $('check-status').textContent = `${source === 'demo' ? 'サンプルの' : ''}確認を記録しました: ${truth === actual ? '一致' : '不一致'}`;
});
$('export').onclick = () => {
  const payload = {format: 'blitzpulse-screen-master-test-v1', created_at: new Date().toISOString(), hardware_validated: false,
    note: '手動の正解記録はクリック時点の比較です。切替遅延の実測値ではありません。直近500件を保存します。', records};
  const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], {type: 'application/json'}));
  const link = document.createElement('a'); link.href = url; link.download = `master-screen-check-${Date.now()}.json`; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
setInterval(() => {
  if (!isFresh() && source !== 'none') {
    gate.reset(); collecting = null;
    showResult(null, '新しい画像が届いていません。最小化・共有停止を確認してください。');
  } else if (model) {
    const current = gate.current(performance.now());
    if (resultDeck && !current) showResult(null, '取得状態を確認中です。');
  }
  updateControls();
}, 250);
window.addEventListener('pagehide', () => stopCapture());
updateControls();
