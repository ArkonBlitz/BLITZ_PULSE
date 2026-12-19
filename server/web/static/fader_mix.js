/* The lower video stays opaque. Only the upper video needs an alpha,
   otherwise a 50/50 mix would leak black through both layers. */
function createFaderMix({ prepared, prepare, destroyEntry, sourceId, untilPlaying, report, slots = null, selectVisual = source => source }) {
  let state = null, received = null, standby = null, manual = false;
  let lastRight = 0, override = null, fadersSeen = false;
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
      if (!entry.wanted || entry.failed) return;
      if (entry.player) {
        entry.player.mute();
        entry.player.playVideo();
        await untilPlaying(entry);
      } else if (entry.kind !== "generated") {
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
    const decks = order.map(n => {
      const deck = state.decks?.[n];
      const source = selectVisual(deck?.preload_source, deck?.playing);
      return source?.kind === "generated" ? {...deck, ready:true, preload_source:source} : deck;
    });
    const pending = ["pending","conflict"].includes(state.side_lock);
    // A controller sends no initial position for untouched channels.
    // Once aligned, only give weight to the channels we actually heard.
    const aligned = ["manual","midi","screen"].includes(state.side_lock);
    const levels = received && (aligned || received.every(Number.isFinite))
      ? received.map(v => v ?? 0) : null;
    const ready = !pending && levels && state.link_connected && state.provider === "direct_memory";
    const playing = decks.map(d => !!(d?.playing && d.ready && d.preload_source));
    const down = levels && levels.every(v => v <= 1);
    // Once both channels have sent MIDI, the normal MASTER source may be
    // a cued song on the closed side. Never fall through to it on a dropout.
    const mix = !override && (fadersSeen || !!state.side_lock);
    const idle = manual || down || (mix && (!ready ||
      !playing.some((on, i) => on && levels[i] > 1)));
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
    const baseSource = override || selectVisual(state.source, decks.some(d => d?.playing));
    const base = !mix && baseSource && get(baseSource, true);
    const weights = pair.map((entry, i) =>
      mix && ready && playing[i] && entry?.running && !entry.failed && levels[i] > 1 ? levels[i] : 0);
    const total = weights[0] + weights[1];
    // The video already carries the transparent light layer. Keep the other
    // deck's opaque generator ready for when the video fader closes.
    const video = state.live_fx?.visual_mode === "overlay"
      ? decks.findIndex((deck, i) => decks[1-i]?.preload_source?.kind === "generated" &&
          ["local", "youtube", "niconico"].includes(deck?.preload_source?.kind))
      : -1;
    if (total) lastRight = weights[1] / total;
    const visible = new Set();
    if (mix && idle) {
      // Fade over the actual last picture. Rebuilding from the new order
      // here can briefly reveal the closed deck during the standby fade.
      for (const entry of pair) {
        if (entry?.running && Number(entry.container.style.opacity) > 0) visible.add(entry);
      }
    } else if (total && video >= 0) {
      const active = pair[weights[video] ? video : 1-video];
      visible.add(active);
      paint(active, 1, 1, 70);
    } else if (mix && total) {
      if (pair[0]?.running && (received[0] !== null || pair[0] === pair[1])) {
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
      const waiting = mix ? !total : !base?.running || base.failed;
      paint(backup, 3, idle || waiting ? 1 : 0, down ? 850 : 180);
    }
    for (const [key, entry] of prepared) {
      if (entry === backup || visible.has(entry)) continue;
      // Keep the outgoing picture until a slow embed has a moving frame.
      if (!mix && !visible.size && !idle && entry.container.style.opacity > 0) continue;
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
    else if (msg.type === "live_fx" && msg.live_fx && state) {
      state = {...state, live_fx:msg.live_fx};
    }
    else if (msg.type === "link-lost" && state) {
      state = {...state, link_connected:false};
      override = null;
    }
    else if (msg.type === "standby") {
      if (standby && sourceId(standby) !== sourceId(msg.source)) destroyEntry(idleKey);
      standby = msg.source;
    }
    else if (msg.type === "faders") {
      const next = msg.status === "connected" && Array.isArray(msg.levels)
        && msg.levels.length === 2 && msg.levels.some(Number.isFinite)
        && msg.levels.every(v => v === null || (Number.isFinite(v) && v >= 0 && v <= 127))
        ? msg.levels : null;
      if (received && next && next.some((v,i) => v !== received[i])) override = null;
      if (next?.every(Number.isFinite)) fadersSeen = true;
      received = next;
    } else if (msg.type === "play" || msg.type === "switch") {
      manual = !!msg.manual;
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
    } else if (msg.type !== "player-error" && msg.type !== "live_fx") return;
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
