/* The lower video stays opaque. Only the upper video needs an alpha,
   otherwise a 50/50 mix would leak black through both layers. */
function createFaderMix({ prepared, prepare, destroyEntry, sourceId, untilPlaying, report, slots = null }) {
  let state = null, levels = null, standby = null, manual = false;
  let lastRight = 0, override = null;
  const idleKey = "mix:idle";
  const keyFor = source => "mix:" + sourceId(source);

  function layer(key, source) {
    if (!prepared.has(key)) prepare(key, source);
    return prepared.get(key);
  }

  async function start(entry) {
    if (entry.running || entry.starting) return;
    entry.starting = true;
    try {
      await entry.readyPromise;
      if (!entry.wanted) return;
      if (entry.player) {
        entry.player.mute();
        entry.player.playVideo();
        await untilPlaying(entry);
      } else {
        if (entry.bgEl) entry.bgEl.play().catch(() => {});
        await entry.videoEl.play();
      }
      if (entry.wanted && !entry.failed) {
        entry.running = true;
        render();
      }
    } catch (e) {
      report("mix playback unavailable: " + e.message);
      entry.failed = true;
    } finally {
      entry.starting = false;
    }
  }

  function paint(entry, z, alpha, ms) {
    const style = entry.container.style;
    style.zIndex = String(z);
    style.transition = "opacity " + ms + "ms linear";
    style.opacity = String(alpha);
  }

  function render() {
    if (!state || state.status === "stopped") return;
    // Explicit URL pairs stay pinned. The plain FLX4 URL follows the live control.
    const order = slots || (state.flx4_swapped ? ["2","1"] : ["1","2"]);
    const decks = order.map(n => state.decks?.[n]);
    const ready = levels && state.link_connected && state.provider === "direct_memory";
    const playing = decks.map(d => !!(d?.playing && d.ready && d.preload_source));
    const down = levels && levels.every(v => v <= 1);
    const mix = !override && ready && playing.some(Boolean);
    const idle = manual || down || (mix && !playing.some((on, i) => on && levels[i] > 1));
    const keep = new Set();
    for (const entry of prepared.values()) entry.wanted = false;
    const get = (source, play, key = keyFor(source)) => {
      keep.add(key);
      const entry = layer(key, source);
      entry.wanted ||= play;
      if (play && !entry.failed) start(entry);
      return entry;
    };
    const pair = decks.map((d, i) => d?.ready && d.preload_source
      ? get(d.preload_source, playing[i] && !!ready) : null);
    const backup = standby && get(standby, true, idleKey);
    const baseSource = override || state.source;
    const base = !mix && baseSource && get(baseSource, true);
    const weights = pair.map((entry, i) =>
      mix && playing[i] && entry?.running && levels[i] > 1 ? levels[i] : 0);
    const total = weights[0] + weights[1];
    if (total) lastRight = weights[1] / total;
    const visible = new Set();
    if (mix && (total || idle)) {
      if (pair[0]?.running) {
        visible.add(pair[0]);
        paint(pair[0], 1, 1, 70);
      }
      if (pair[1]?.running && pair[1] !== pair[0]) {
        visible.add(pair[1]);
        paint(pair[1], 2, pair[0]?.running ? lastRight : 1, 70);
      }
    } else if (base?.running) {
      visible.add(base);
      paint(base, 1, 1, 150);
    }
    if (backup) {
      backup.container.style.background = "#000";
      const failed = mix
        ? !total && pair.some((entry, i) => playing[i] && entry?.failed && levels[i] > 1)
        : base?.failed;
      paint(backup, 3, idle || failed ? 1 : 0, idle ? 850 : 180);
    }
    for (const [key, entry] of prepared) {
      if (entry === backup || visible.has(entry)) continue;
      // Keep the outgoing picture until a slow embed has a moving frame.
      if (!visible.size && !idle && entry.container.style.opacity > 0) continue;
      paint(entry, 0, 0, 100);
      if (!keep.has(key)) {
        entry.wanted = false;
        destroyEntry(key);
      }
    }
  }

  return function handle(msg) {
    if (msg.type === "stop" || (msg.type === "state" && msg.status === "stopped")) {
      state = null;
      override = null;
      manual = false;
      for (const [key, entry] of prepared) {
        entry.wanted = false;
        destroyEntry(key);
      }
      return;
    }
    if (msg.type === "state") state = msg;
    else if (msg.type === "standby") {
      if (standby && sourceId(standby) !== sourceId(msg.source)) destroyEntry(idleKey);
      standby = msg.source;
    }
    else if (msg.type === "faders") {
      const next = msg.status === "connected" && msg.levels.every(Number.isFinite) ? msg.levels : null;
      if (levels && next && next.some((v,i) => v !== levels[i])) override = null;
      levels = next;
    } else if (msg.type === "play" && msg.manual) manual = true;
    else if (msg.type === "switch") {
      manual = false;
      override = msg.manual_output ? msg.source : null;
    }
    else if (msg.type === "enable") {
      manual = false;
      for (const [key, entry] of prepared) {
        if (entry.failed && entry.kind === "niconico") destroyEntry(key);
        else entry.failed = false;
      }
    } else if (msg.type === "restart" && msg.source) {
      const entry = prepared.get(keyFor(msg.source));
      if (entry?.running) {
        if (entry.player) entry.player.seekTo(0, true);
        if (entry.videoEl) entry.videoEl.currentTime = 0;
        if (entry.bgEl) entry.bgEl.currentTime = 0;
      }
    } else if (msg.type !== "player-error") return;
    render();
  };
}

function watchFaders(receive, output = false) {
  let closed = false, socket, timer;
  function connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    socket = new WebSocket(proto + "://" + location.host + "/ws/faders" + (output ? "?output=1" : ""));
    socket.onmessage = event => receive(JSON.parse(event.data));
    socket.onclose = () => {
      if (closed) return;
      receive({ type: "faders", status: "offline", levels: [null, null] });
      timer = setTimeout(connect, 2000);
    };
  }
  connect();
  return () => { closed = true; clearTimeout(timer); socket.close(); };
}
