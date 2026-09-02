// Screen-only experiment. No bridge events or track identity are emitted here.
export const HOLD_MS = 600;
export const STALE_MS = 1500;
export const SAMPLE_COUNT = 6;

export function validRegions(regions) {
  if (!Array.isArray(regions) || regions.length !== 2) return false;
  if (!regions.every(r => r && [r.x, r.y, r.w, r.h].every(Number.isFinite)
      && r.x >= 0 && r.y >= 0 && r.w >= .008 && r.h >= .008
      && r.w <= .3 && r.h <= .2 && r.x + r.w <= 1.000001 && r.y + r.h <= 1.000001)) return false;
  const [a, b] = regions;
  return a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y;
}

function validPatch(a) {
  return a && a.length >= 12 && Array.from(a).every(v => Number.isFinite(v) && v >= 0 && v <= 1);
}

export function distance(a, b) {
  if (!a || !b || a.length !== b.length || !a.length) return Infinity;
  let sum = 0;
  for (let i = 0; i < a.length; i++) sum += (a[i] - b[i]) ** 2;
  return Math.sqrt(sum / a.length);
}

function mean(samples) {
  return Float32Array.from(samples[0], (_, i) => samples.reduce((sum, item) => sum + item[i], 0) / samples.length);
}

export function calibrate(state1, state2) {
  if (![state1, state2].every(group => Array.isArray(group) && group.length >= SAMPLE_COUNT
    && group.every(pair => Array.isArray(pair) && pair.length === 2 && pair.every(validPatch)))) {
    throw new Error('各状態で6枚以上の安定した画像が必要です。');
  }
  const length = state1[0][0].length;
  if (![...state1, ...state2].every(pair => pair.every(p => p.length === length))) {
    throw new Error('登録画像の大きさが変わりました。取り直してください。');
  }
  const templates = [0, 1].map(deck => {
    const groups = [state1.map(pair => pair[deck]), state2.map(pair => pair[deck])];
    const means = groups.map(mean);
    const separation = distance(...means);
    const noise = Math.max(...groups.flatMap((group, i) => group.map(p => distance(p, means[i]))));
    if (separation < .07) throw new Error(`Deck ${deck + 1}の点灯・消灯の差が不足しています。MASTERボタンだけを囲み直してください。`);
    if (noise > Math.min(.035, separation * .18)) throw new Error(`Deck ${deck + 1}の表示が安定していません。波形やカーソルを枠から外して取り直してください。`);
    return {means, separation, tolerance: Math.min(.10, separation * .30)};
  });
  return {templates};
}

export function classify(model, patches) {
  if (!model || !patches || patches.length !== 2 || !patches.every(validPatch)) {
    return {deck: null, reason: '未登録'};
  }
  const distances = model.templates.map((t, i) => t.means.map(m => distance(patches[i], m)));
  const candidates = [0, 1].filter(state => model.templates.every((t, i) => {
    const [near, far] = [distances[i][state], distances[i][1 - state]];
    return near <= t.tolerance && far - near >= t.separation * .35;
  }));
  return {deck: candidates.length === 1 ? candidates[0] + 1 : null,
    reason: candidates.length === 1 ? '見本と一致' : '点灯状態が一致しません', distances};
}

export class StabilityGate {
  constructor() { this.reset(); }
  reset() {
    this.deck = null; this.pending = null; this.since = null; this.count = 0;
    this.lastAt = null; this.lastId = null;
  }
  invalidate() { this.reset(); return null; }
  observe(deck, at, id) {
    if (!Number.isFinite(at) || id == null) return this.invalidate();
    if (this.lastAt !== null && (at < this.lastAt || at - this.lastAt > STALE_MS)) this.reset();
    // Repainting the same video frame cannot refresh freshness or confirm a change.
    if (id === this.lastId) return this.current(at);
    this.lastAt = at; this.lastId = id;
    if (deck !== 1 && deck !== 2) {
      this.deck = null; this.pending = null; this.since = null; this.count = 0;
      return null;
    }
    if (this.pending !== deck) {
      this.pending = deck; this.since = at; this.count = 1; this.deck = null;
    } else {
      this.count++;
    }
    if (this.count >= 3 && at - this.since >= HOLD_MS) this.deck = deck;
    return this.deck;
  }
  current(at) {
    if (this.lastAt === null || at < this.lastAt || at - this.lastAt > STALE_MS) return this.invalidate();
    return this.deck;
  }
}
