(function () {
  "use strict";

  // Preload/switch player pool (see ARCHITECTURE.md 1.8):
  //  - "preload" message → create a hidden layer for that track and cue/buffer it. No visual change.
  //  - "switch" message → fade the prepared layer in. If it was preloaded, the only work here is
  //    playVideo()/play() + a CSS opacity transition, keeping switch latency minimal.
  //  - "play" (legacy fallback path: history/Shazam detectors, admin buttons) → preload+switch in one go.
  // Each prepared layer is created directly at its final DOM position: reparenting an <iframe>
  // reloads it, which would throw away the cued YouTube player.

  const stage = document.getElementById("stage");
  const prepared = new Map(); // key -> {container, kind, player?, videoEl?, bgEl?, ready, readyPromise}
  let activeKey = null;
  let faderMix = null;
  let activationVersion = 0;
  let retiredCount = 0;
  // Keys a switch is currently building or waiting on. Nothing here may be
  // evicted to make room for a preload.
  const activating = new Set();
  let fitClass = "fit-contain";
  let showBg = true;
  let defaultFadeMs = 250;

  // How the incoming layer's opacity travels from 0 to 1. "soft" leaves the
  // origin steeply and then crawls: the new video is faintly present from the
  // moment MASTER moves and takes over gradually, which is what reads as a
  // dissolve rather than a wipe. Asked for 2026-09-02 — "曲のつなぎ等で映像
  // ディゾルブされるのが理想".
  const CURVES = {
    soft: "cubic-bezier(0.05, 0.30, 0.60, 0.85)",
    linear: "linear",
  };
  let dissolveCurve = CURVES.soft;

  // What is left of the outgoing video while its deck is still playing, and how
  // long that may last. The music is a blend of two songs for as long as both
  // decks run, so the picture is too. The server says when the deck stops; the
  // cap is here because a DJ who lets the outgoing track run out never stops it
  // at all (measured: the outgoing deck ran a median of 28s past the switch).
  let ghostOpacity = 0.15;
  let ghostMaxMs = 45000;
  let ghostKey = null;
  let requestedGhost;
  let ghostTimer = null;

  // YouTube's title/branding overlays cannot be removed — no player parameter
  // does it, `modestbranding` was deprecated in 2023, and the branding on a
  // cued or paused video is required by their terms. This scales the embed so
  // they fall outside the frame; 1 leaves the picture untouched.
  let overscan = 1;

  // How long a switch waits for a YouTube layer to actually be playing before
  // fading it in regardless. The layer is already cued and buffered by then, so
  // this is normally tens of milliseconds; the cap is there because a broken
  // embed that never plays must still not hold the picture on the previous
  // song. Showing a play button beats showing the wrong video.
  const PLAY_START_TIMEOUT_MS = 1200;

  // And how long after that before the layer may be shown. PLAYING fires as
  // playback begins, but YouTube is still drawing its start-of-play overlay for
  // a moment after — reported 2026-09-02 as the UI still appearing on a switch
  // even once the cued poster was dealt with. Cheap next to a crossfade that is
  // now measured in seconds, and it is spent behind the outgoing video.
  const PLAY_SETTLE_MS = 220;

  let ytLoaded = !!window.YT?.Player;
  const ytWaiters = new Set();
  window.onYouTubeIframeAPIReady = () => {
    ytLoaded = true;
    for (const finish of ytWaiters) finish();
  };

  function waitForYouTube(entry) {
    return new Promise(resolve => {
      const finish = () => {
        clearTimeout(timer);
        ytWaiters.delete(finish);
        entry.release = null;
        resolve();
      };
      const timer = setTimeout(finish, 6000);
      entry.release = finish;
      ytWaiters.add(finish);
    });
  }

  function disableCaptions(player) {
    // Official IFrame Player API module controls (loadModule/unloadModule/setOption are part of
    // the documented API). cc_load_policy:0 only sets the *default*; a stored viewer preference
    // ("always show captions") overrides it, so unload the caption modules outright.
    try {
      player.unloadModule("captions"); // html5 player module name
      player.unloadModule("cc");       // legacy flash-era name, kept for safety
      player.setOption("captions", "track", {});
    } catch (e) { /* module not present — fine */ }
  }

  function keyOf(msg) {
    if (msg.key) return msg.key;
    const s = msg.source || {};
    return s.video_id || s.play_url || "unknown";
  }

  function destroyEntry(key) {
    const entry = prepared.get(key);
    if (!entry) return;
    try {
      entry.release?.();
      if (entry.player) { entry.player.stopVideo(); entry.player.destroy(); }
      if (entry.videoEl) { entry.videoEl.pause(); entry.videoEl.removeAttribute("src"); entry.videoEl.load(); }
      if (entry.bgEl && entry.bgEl.pause) { entry.bgEl.pause(); }
    } catch (e) { /* noop */ }
    entry.container.remove();
    prepared.delete(key);
  }

  function pruneStale(keepKeys) {
    for (const key of [...prepared.keys()]) {
      if (key !== activeKey && !keepKeys.includes(key)) destroyEntry(key);
    }
  }

  // Which video a layer is actually showing. A layer is identified by its track
  // key, but the video behind that key changes the moment the DJ registers a
  // mapping for a song that is already loaded — same key, different film.
  function sourceId(source) {
    return [source.kind || "", source.video_id || "", source.play_url || ""].join("|");
  }

  // Move the visible layer aside under a private key so a fresh one can be
  // built under the real key and faded in. Tearing the visible layer down first
  // would black the screen for as long as the rebuild takes, which on a YouTube
  // embed is seconds.
  function retireActive() {
    const entry = activeKey ? prepared.get(activeKey) : null;
    if (!entry) return;
    const retiredKey = `${activeKey}\u0000retired${++retiredCount}`;
    prepared.delete(activeKey);
    prepared.set(retiredKey, entry);
    activeKey = retiredKey;
  }

  async function prepare(key, source) {
    const existing = prepared.get(key);
    if (existing) {
      if (existing.srcId === sourceId(source) && !existing.failed) return existing;
      // Same track, different video. A hidden layer can simply be rebuilt; the
      // visible one is left alone here and swapped by activate(), which has a
      // replacement to fade to.
      if (key === activeKey) return existing;
      destroyEntry(key);
    }

    // Keep at most: 1 active + 2 pending (one per deck). Evict oldest pending
    // beyond that — but never a layer a switch is currently waiting on, or the
    // switch loses its target and the old video stays on screen.
    const pending = [...prepared.keys()].filter(
      (k) => k !== activeKey && !activating.has(k)
    );
    while (!faderMix && pending.length >= 2) destroyEntry(pending.shift());

    const container = document.createElement("div");
    container.className = `layer ${fitClass}`;
    const fgWrap = document.createElement("div");
    fgWrap.className = "fg-wrap";
    container.appendChild(fgWrap);
    stage.appendChild(container);

    if (source.kind === "youtube" && overscan !== 1) {
      container.style.setProperty("--overscan", String(overscan));
    }

    const entry = { container, kind: source.kind, srcId: sourceId(source), ready: false };
    prepared.set(key, entry);
    console.log(`[blitzpulse] preload start: ${key} (${source.kind})`, Date.now());

    if (source.kind === "generated") {
      const dispose = window.visuals.attach(fgWrap);
      const releaseFX = window.liveFX.attach(container, true);
      entry.release = () => { dispose(); releaseFX(); };
      entry.ready = true;
      entry.readyPromise = Promise.resolve();
    } else if (source.kind === "niconico") {
      let ready, started;
      entry.readyPromise = new Promise(resolve => { ready = resolve; });
      entry.started = new Promise(resolve => { started = resolve; });
      entry.release = () => { ready(); started(); };
      const error = () => {
        entry.failed = true;
        entry.running = false;
        container.style.visibility = "hidden";
        entry.release();
        report("nico-error " + source.video_id);
        if (faderMix) faderMix({ type: "player-error" });
      };
      try {
        entry.player = createNicoPlayer(fgWrap, source.video_id, {
          ready() { entry.ready = true; ready(); },
          playing() { entry.isPlaying = true; started(); },
          error
        });
      } catch { error(); }
    } else if (source.kind === "youtube") {
      entry.readyPromise = (async () => {
        if (!ytLoaded) await waitForYouTube(entry);
        if (prepared.get(key) !== entry) return;
        if (!ytLoaded) {
          entry.failed = true;
          report("YouTube API load timed out");
          if (!activating.has(key)) destroyEntry(key);
          return;
        }
        const div = document.createElement("div");
        div.id = `yt_${Math.random().toString(36).slice(2)}`;
        fgWrap.appendChild(div);
        await new Promise((resolve) => {
          let resolved = false;
          const finish = () => { if (!resolved) { resolved = true; resolve(); } };
          // Track the layer itself: registering a mapping can rename its pool key.
          let released = false;
          const onAir = () => !released && !entry.failed &&
            (entry.wanted || prepared.get(activeKey) === entry || prepared.get(ghostKey) === entry);
          let rewinding = false, lastDuration = 0, stableTicks = 0;
          const timer = setInterval(() => {
            if (!entry.isPlaying || !onAir()) return;
            const player = entry.player;
            if (player.getPlayerState() !== YT.PlayerState.PLAYING) return;
            const duration = player.getDuration();
            const time = player.getCurrentTime();
            if (!Number.isFinite(duration) || duration < 3 || !Number.isFinite(time)) return;
            // Live streams count elapsed time as duration. Do not seek a live edge.
            stableTicks = duration === lastDuration ? stableTicks + 1 : 0;
            lastDuration = duration;
            if (stableTicks < 4 || player.getVideoData?.()?.isLive || time >= duration) return;
            const lead = Math.min(1.5, duration * 0.1);
            if (time < duration - lead) {
              rewinding = false;
            } else if (!rewinding) {
              rewinding = true;
              player.seekTo(0, true);
            }
          }, 250);
          entry.release = () => { released = true; clearInterval(timer); finish(); };
          entry.player = new YT.Player(div.id, {
            videoId: source.video_id,
            playerVars: {
              // A deck preload must never play a non-MASTER video, even while hidden.
              // Cue a single-item playlist without starting playback.
              autoplay: 0, mute: 1, controls: 0, disablekb: 1, playsinline: 1,
              modestbranding: 1, rel: 0, loop: 1, playlist: source.video_id,
              iv_load_policy: 3, cc_load_policy: 0, fs: 0, annotations: 3,
            },
            events: {
              onReady: (e) => {
                e.target.mute();
                disableCaptions(e.target);
                e.target.cuePlaylist([source.video_id], 0, 0);
                e.target.setLoop(true);
              },
              onStateChange: (e) => {
                // YT.PlayerState.CUED === 5.  The player is ready but has never played;
                // MASTER switching is the sole action that starts it.
                if (e.data === 5 && !entry.cued) {
                  entry.cued = true;
                  disableCaptions(e.target);
                  finish();
                }
                // A cued player draws the poster frame and YouTube's big play
                // button, and no player parameter removes it — controls:0 only
                // takes away the control bar. It is a real frame of the layer,
                // so fading in before playback starts put that button on screen
                // for as long as it took to start. activate() waits for this.
                if (e.data === YT.PlayerState.PLAYING) {
                  entry.isPlaying = true;
                  const waiting = entry.onPlaying;
                  entry.onPlaying = null;
                  if (waiting) waiting();
                }
                if (e.data === YT.PlayerState.PAUSED || e.data === 5) {
                  entry.isPlaying = false;
                }
                // Background browser timers can miss the pre-end seek.
                if (e.data === YT.PlayerState.ENDED && onAir()) {
                  entry.isPlaying = false;
                  rewinding = false;
                  e.target.seekTo(0, true);
                  e.target.playVideo();
                }
              },
              // The captions module can (re)load lazily after playback starts — the official
              // onApiChange event fires exactly then, so unload it again at that point.
              onApiChange: (e) => disableCaptions(e.target),
              onError: (e) => {
                entry.failed = true;
                entry.running = false;
                entry.container.style.visibility = "hidden";
                report(`yt-error ${source.video_id} ${e.data}`);
                if (faderMix) faderMix({ type: "player-error" });
                finish();
              },
            },
          });
          setTimeout(finish, 6000); // safety: don't wedge the pipeline on a broken embed
        });
        entry.ready = true;
        console.log(`[blitzpulse] preload ready: ${key}`, Date.now());
      })();
    } else {
      entry.readyPromise = (async () => {
        if (showBg) {
          const bg = document.createElement("video");
          bg.className = "bg";
          bg.src = source.play_url;
          bg.muted = true; bg.loop = true; bg.preload = "auto";
          container.insertBefore(bg, fgWrap);
          entry.bgEl = bg;
        }
        const video = document.createElement("video");
        video.src = source.play_url;
        video.muted = true; video.loop = true; video.playsInline = true; video.preload = "auto";
        // ``loop`` is the normal path. The explicit handler covers browser
        // sources/codecs that still emit ended without honouring the property.
        video.addEventListener("ended", () => {
          if (activeKey !== key && !entry.wanted) return;
          video.currentTime = 0;
          video.play().catch(() => {});
          if (entry.bgEl) {
            entry.bgEl.currentTime = 0;
            entry.bgEl.play().catch(() => {});
          }
        });
        fgWrap.appendChild(video);
        entry.videoEl = video;
        if (source.kind === "local") entry.release = window.liveFX.attach(container);
        await new Promise((resolve) => {
          video.addEventListener("canplaythrough", () => resolve(), { once: true });
          setTimeout(resolve, 5000);
        });
        entry.ready = true;
        console.log(`[blitzpulse] preload ready: ${key}`, Date.now());
      })();
    }
    return entry;
  }

  // Resolves once this layer is really playing, or once the wait is spent.
  // Local <video> has nothing to hide — it draws no controls of its own — so it
  // is not made to wait.
  function untilPlaying(entry) {
    if (entry.started) return entry.started;
    if (!entry.player) return Promise.resolve();
    if (entry.isPlaying) return sleep(PLAY_SETTLE_MS);
    return new Promise((resolve) => {
      let done = false;
      const finish = () => { if (!done) { done = true; setTimeout(resolve, PLAY_SETTLE_MS); } };
      entry.onPlaying = finish;
      setTimeout(finish, PLAY_START_TIMEOUT_MS);
    });
  }

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  async function activate(key, source, fadeMs) {
    const version = ++activationVersion;
    const t0 = performance.now();
    const showing = activeKey ? prepared.get(activeKey) : null;
    // Already showing this exact video. Compared by what is on screen, not by
    // the key it arrived under: the same film reaches this function under two
    // different keys, and rebuilding the layer restarts it from zero.
    //
    // Reported 2026-09-02 as "a YouTube video that has played once jumps back
    // to the start a few seconds in". Measured at 22:25:01 and 22:25:16 — the
    // MASTER switch keyed it by artist|title, then the identity pipeline sent
    // the same video fifteen seconds later with no key at all, which falls back
    // to the video id. Different key, identical film, so the old test missed it
    // and the picture restarted mid-song. Two tracks mapped to one video would
    // do the same on every switch between them.
    if (showing && showing.srcId === sourceId(source)) {
      if (key !== activeKey) {
        // Adopt the new name for the layer already running, so the next switch
        // away from it still finds it. Anything preloaded under that name is
        // now redundant — this is the same video, already on screen.
        if (prepared.has(key)) destroyEntry(key);
        prepared.delete(activeKey);
        prepared.set(key, showing);
        activeKey = key;
      }
      report(`already showing "${source.label || key}"; nothing to switch`);
      return;
    }
    if (key === activeKey) {
      // Same track, different video. Registering a mapping for the song that is
      // on screen used to land here and return, so the picture only changed
      // when the browser source was reloaded by hand — and if the old layer was
      // the fallback, "did not change" looked like a black screen.
      retireActive();
    }

    // Claim the key before the first await. A YouTube layer takes a second or
    // two to cue, and every preload arriving in that window ran the eviction
    // loop below — which counted this layer as spare and could destroy the very
    // thing being switched to. The switch then hit the "evicted while waiting"
    // return and the screen kept the video it already had, which is what left a
    // mapping registered mid-song showing the fallback (2026-09-02). File-access
    // load notifications repeat for a playing track, so those preloads arrive in
    // bursts and make this likely rather than theoretical.
    activating.add(key);
    let entry;
    try {
      entry = await prepare(key, source);
      await entry.readyPromise;
      if (version !== activationVersion) return;
      if (!prepared.has(key)) {
        // Destroyed anyway (a stop, or a source change for this same key).
        // Rebuild rather than returning: leaving the screen on the old video is
        // the failure this whole path exists to prevent.
        report(`layer for "${source.label || key}" was dropped while loading; rebuilding`);
        entry = await prepare(key, source);
        await entry.readyPromise;
        if (version !== activationVersion) return;
        if (!prepared.has(key)) {
          report(`gave up switching to "${source.label || key}"`);
          return;
        }
      }
      const fade = fadeMs == null ? defaultFadeMs : fadeMs;
      entry.container.style.transitionDuration = `${fade}ms`;

      // Normal MASTER changes resume the prepared layer. Only an explicit
      // restart message (a PLAY edge at the track beginning) seeks to zero.
      try {
        if (entry.player) { entry.player.mute(); entry.player.playVideo(); }
        if (entry.videoEl) entry.videoEl.play().catch(() => {});
        if (entry.bgEl && entry.bgEl.play) entry.bgEl.play().catch(() => {});
      } catch (e) { /* noop */ }

      // Fade in a moving picture, never a cued one. A YouTube layer that has
      // not started yet is showing the poster frame and the big play button,
      // and nothing in the player API takes that away — so the only way it
      // stays off screen is to keep the layer transparent until playback is
      // under way. The outgoing video keeps playing meanwhile, which is what a
      // crossfade wants. The key stays in `activating` across this wait, or a
      // preload arriving during it could evict the layer about to be shown.
      await untilPlaying(entry);
      if (version !== activationVersion) return;
      if (prepared.get(key) !== entry) {
        report(`layer for "${source.label || key}" went away before it could be shown`);
        return;
      }

      if (entry.failed) {
        destroyEntry(key);
        return;
      }
      fadeIn(key, entry, fade, t0, source);
    } finally {
      activating.delete(key);
    }
  }

  function fadeIn(key, entry, fade, t0, source) {
    const oldKey = activeKey;
    // Only one trace at a time. A previous one still hanging around belongs to
    // a blend that is two songs old.
    if (ghostKey && ghostKey !== oldKey) dropGhost();
    activeKey = key;
    entry.container.style.transitionTimingFunction = dissolveCurve;
    // A layer that has been a ghost carries an inline opacity, which would win
    // over the class.
    entry.container.style.opacity = "";
    entry.container.classList.add("active");
    if (oldKey && prepared.has(oldKey)) {
      const old = prepared.get(oldKey);
      old.container.style.transitionDuration = `${fade}ms`;
      old.container.style.transitionTimingFunction = "linear";
      old.container.classList.remove("active");
      if (ghostOpacity > 0 && key !== "__idle__" && old.kind !== "generated" && entry.kind !== "generated"
          && (requestedGhost === undefined || requestedGhost === oldKey)) {
        // Leave a trace of the outgoing video. Its deck is still playing, so
        // the audience is hearing both songs; the picture says so too. Released
        // when the server reports that deck stopping, or when the cap expires.
        old.container.style.opacity = String(ghostOpacity);
        ghostKey = oldKey;
        clearTimeout(ghostTimer);
        ghostTimer = setTimeout(() => dropGhost(), ghostMaxMs);
      } else {
        setTimeout(() => {
          if (oldKey !== activeKey && prepared.get(oldKey) === old) destroyEntry(oldKey);
        }, fade + 300);
      }
    }
    const took = Math.round(performance.now() - t0);
    console.log(`[blitzpulse] switch: ${oldKey} -> ${key}, activate->fade ${took}ms`);
    report(`switched to ${entry.kind} "${source.label || key}" in ${took}ms`);
  }

  // Fade the outgoing trace away and take the layer down with it. Called when
  // the server says its deck stopped, when the cap runs out, and when a newer
  // blend supersedes it.
  function dropGhost() {
    clearTimeout(ghostTimer);
    ghostTimer = null;
    const key = ghostKey;
    ghostKey = null;
    if (!key) return;
    const entry = prepared.get(key);
    if (!entry) return;
    entry.container.style.opacity = "0";
    const fade = defaultFadeMs;
    setTimeout(() => {
      // Unless it has been brought back on screen in the meantime.
      if (key !== activeKey) destroyEntry(key);
    }, fade + 300);
  }

  function stopAll() {
    ++activationVersion;
    clearTimeout(ghostTimer);
    ghostTimer = null;
    ghostKey = null;
    for (const key of [...prepared.keys()]) destroyEntry(key);
    activeKey = null;
  }

  function retryPlayback() {
    const entry = prepared.get(activeKey);
    if (!entry) return;
    try {
      if (entry.player) { entry.player.mute(); entry.player.playVideo(); }
      if (entry.videoEl) entry.videoEl.play().catch(() => {});
      if (entry.bgEl && entry.bgEl.play) entry.bgEl.play().catch(() => {});
    } catch (e) { /* noop */ }
  }

  async function restartFromBeginning(key, source) {
    const showing = activeKey ? prepared.get(activeKey) : null;
    const entry = showing && source && showing.srcId === sourceId(source)
      ? showing : prepared.get(key);
    if (!entry) return; // A not-yet-created preload already starts at zero.
    await entry.readyPromise;
    if (![...prepared.values()].includes(entry)) return;
    try {
      if (entry.player) entry.player.seekTo(0, true);
      if (entry.videoEl) entry.videoEl.currentTime = 0;
      if (entry.bgEl) entry.bgEl.currentTime = 0;
      if (prepared.get(activeKey) === entry) retryPlayback();
      report(`restarted video from beginning: ${key}`);
    } catch (e) { report(`could not restart video: ${key}`); }
  }

  let lastSource = null, music = false, generated = false, stopped = false;
  function syncFX(value) {
    window.visuals.sync(value);
    window.liveFX.sync(value);
  }
  function choose(msg, fade) {
    lastSource = msg;
    requestedGhost = msg.ghost_key;
    const selected = window.visuals.select(msg.source,
      music && !stopped && !msg.manual && !msg.manual_output);
    generated = selected?.kind === "generated";
    if (selected) return activate(generated ? "__visual__" : keyOf(msg), selected, fade);
    stopAll();
  }
  function handleMessage(msg) {
    if (msg.type === "fx_clock") {
      window.visuals.clock(msg);
      return window.liveFX.clock(msg);
    }
    if (msg.live_fx) syncFX(msg.live_fx);
    if (faderMix) return faderMix(msg);
    // A reconnected output may have missed the original stop command.
    if (msg.type === "stop" || (msg.type === "state" && msg.status === "stopped")) {
      stopped = true; generated = false; lastSource = null;
      stopAll();
      return;
    }
    if (msg.type === "state" || msg.type === "live_fx") {
      if (msg.type === "state") {
        stopped = false;
        music = Object.values(msg.decks || {}).some(d => d.playing)
          || (!msg.deck_link_expected && !!msg.track && msg.status === "ready");
        if (!lastSource) lastSource = msg;
      }
      if (!stopped && lastSource) {
        // Hold the generated picture during the normal stop grace period.
        // Do not briefly expose the hidden video while waiting for idle fallback.
        const hold = generated && !music && lastSource.source && lastSource.source.kind !== "fallback";
        const next = window.visuals.select(lastSource.source,
          (music || hold) && !lastSource.manual && !lastSource.manual_output);
        if ((next?.kind === "generated") !== generated) choose(lastSource, 200);
      }
      return;
    }
    if (msg.type === "preload" && msg.source) {
      prepare(keyOf(msg), msg.source);
    } else if ((msg.type === "switch" || msg.type === "play") && msg.source) {
      if (msg.key === "__idle__") music = false;
      choose(msg, msg.crossfade_ms);
    } else if (msg.type === "restart") {
      restartFromBeginning(msg.key, msg.source);
    } else if (msg.type === "release") {
      // That deck has stopped: the two songs are no longer both playing, so
      // the trace of the outgoing video goes with it.
      // The outgoing deck may stop while the new player is buffering.
      if (!msg.key || msg.key === requestedGhost) requestedGhost = null;
      if (!msg.key || msg.key === ghostKey) dropGhost();
    } else if (msg.type === "enable") {
      stopped = false;
      retryPlayback();
    } else if (msg.type === "config") {
      if (typeof msg.crossfade_ms === "number") defaultFadeMs = msg.crossfade_ms;
    }
  }

  // An OBS browser source has no console anyone can open mid-set, so what this
  // page decided goes back to the server log next to the event that caused it.
  let socket = null;
  function report(text) {
    try {
      if (socket && socket.readyState === 1) socket.send(`video:${text}`);
    } catch (e) { /* the log is never worth breaking playback for */ }
  }

  function connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws`);
    socket = ws;
    ws.onmessage = (evt) => handleMessage(JSON.parse(evt.data));
    ws.onclose = () => {
      if (socket !== ws) return;
      socket = null;
      if (faderMix) faderMix({type: "link-lost"});
      setTimeout(connect, 2000);
    };
    ws.onerror = () => ws.close();
  }

  async function init() {
    try {
      const res = await fetch("/api/config");
      const cfg = await res.json();
      fitClass = { fit: "fit-contain", fill: "fit-fill", crop: "fit-crop" }[cfg.scaling_mode] || "fit-contain";
      showBg = cfg.background === "blur";
      defaultFadeMs = cfg.crossfade_ms == null ? 250 : cfg.crossfade_ms;
      dissolveCurve = CURVES[cfg.dissolve_curve] || CURVES.soft;
      if (typeof cfg.ghost_opacity === "number") {
        ghostOpacity = Math.max(0, Math.min(0.6, cfg.ghost_opacity));
      }
      if (typeof cfg.ghost_max_seconds === "number") {
        ghostMaxMs = Math.max(0, cfg.ghost_max_seconds) * 1000;
      }
      if (typeof cfg.youtube_overscan === "number") {
        overscan = 1 + Math.max(0, Math.min(25, cfg.youtube_overscan)) / 100;
      }
    } catch (e) { /* defaults */ }

    if (new URLSearchParams(location.search).get("mix") === "flx4") {
      const pair = new URLSearchParams(location.search).get("decks");
      const slots = /^[1-4],[1-4]$/.test(pair) && pair[0] !== pair[2] ? pair.split(",") : null;
      faderMix = createFaderMix({ prepared, prepare, destroyEntry, sourceId, untilPlaying, report, slots, selectVisual:window.visuals.select });
      watchFaders(faderMix, true);
      connect();
      document.addEventListener("click", () => faderMix({ type: "enable" }));
      return;
    }

    try {
      const res = await fetch("/api/state");
      const st = await res.json();
      if (st.live_fx) syncFX(st.live_fx);
      music = Object.values(st.decks || {}).some(d => d.playing)
        || (!st.deck_link_expected && !!st.track && st.status === "ready");
      stopped = st.status === "stopped";
      // Restore current video instantly after an OBS browser-source reload (シーン切替等).
      // A stalled player must never hold up the control socket below.
      if (!stopped) choose(st, 0)?.catch(e => report("restore failed: " + e.message));
      // Re-warm pending deck preloads too.
      for (const deck of Object.values(st.decks || {})) {
        if (deck && deck.ready && deck.source_kind && deck.preload_source) {
          prepare(keyOf({ source: deck.preload_source }), deck.preload_source);
        }
      }
    } catch (e) { /* nothing playing yet */ }

    connect();
    document.addEventListener("click", retryPlayback, { once: true });
  }

  init();
})();
