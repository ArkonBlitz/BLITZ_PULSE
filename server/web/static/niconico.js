// Only the external player handles media. Keep each deck's messages isolated.
function createNicoPlayer(mount, id, events) {
  if (!/^nico:(sm|so|nm)\d{1,12}$/.test(id)) throw new Error("ニコニコの動画IDが不正です。");
  const origin = "https://embed.nicovideo.jp";
  const playerId = String(Math.floor(Math.random() * 1e9) + 1);
  const frame = document.createElement("iframe");
  frame.allow = "autoplay";
  frame.title = "ニコニコ動画";
  frame.style.cssText = "width:100%;height:100%;border:0;pointer-events:none";
  frame.src = origin + "/watch/" + id.slice(5) + "?jsapi=1&muted=1&playerId=" + playerId;
  let dead = false, loaded = false, requested = false, playing = false, moving = false;
  let firstTime = null, muted = false, commentsOff = false;
  let timer = setTimeout(fail, 10000);
  function send(eventName, data = {}) {
    if (loaded && !dead) frame.contentWindow.postMessage({
      sourceConnectorType: 1, playerId, eventName, data
    }, origin);
  }
  function mute() {
    send("mute", { mute: true });
    send("commentVisibilityChange", { commentVisibility: false });
  }
  function destroy() {
    dead = true;
    clearTimeout(timer);
    window.removeEventListener("message", receive);
    frame.remove();
  }
  function fail(reason) {
    if (dead) return;
    destroy();
    events.error(reason);
  }
  function playVideo() {
    requested = true;
    if (!loaded || dead || moving) return;
    clearTimeout(timer);
    timer = setTimeout(fail, 12000);
    mute();
    send("play");
  }
  function receive(e) {
    const m = e.data;
    if (dead || e.origin !== origin || e.source !== frame.contentWindow ||
        m?.sourceConnectorType !== 0 || String(m.playerId) !== playerId) return;
    const data = m.data || {};
    if (m.eventName === "error") return fail("player");
    if (m.eventName === "loadComplete" && !loaded) {
      const info = data.videoInfo;
      if (info?.videoId && info.videoId !== id.slice(5) && info.watchId !== id.slice(5)) return fail();
      loaded = true;
      clearTimeout(timer);
      mute();
      events.ready();
      if (requested) playVideo();
    }
    if (m.eventName === "playerStatusChange") {
      playing = data.playerStatus === 2;
      if (data.playerStatus === 4 && requested) {
        moving = false;
        firstTime = null;
        send("seek", { time: 0 });
        playVideo();
      }
    }
    if (m.eventName === "playerMetadataChange") {
      if (typeof data.muted === "boolean") muted = data.muted;
      if (typeof data.showComment === "boolean") commentsOff = !data.showComment;
      if (moving && (!muted || !commentsOff)) return fail();
      if (!requested || !playing || !muted || !commentsOff || moving ||
          !Number.isFinite(data.currentTime)) return;
      firstTime ??= data.currentTime;
      if (data.currentTime - firstTime >= 500) {
        moving = true;
        clearTimeout(timer);
        events.playing();
      }
    }
  }
  window.addEventListener("message", receive);
  mount.appendChild(frame);
  return {
    mute, playVideo, destroy,
    seekTo(seconds) { send("seek", { time: seconds * 1000 }); },
    stopVideo() { requested = moving = false; send("pause"); }
  };
}

function previewNico(mount, id, signal) {
  return new Promise((resolve, reject) => {
    let player;
    function finish(reason) {
      signal.removeEventListener("abort", cancel);
      player?.destroy();
      if (reason) reject(new Error(reason));
      else resolve();
    }
    const cancel = () => finish("確認を中止しました。");
    if (signal.aborted) return cancel();
    player = createNicoPlayer(mount, id, {
      ready() {},
      playing() { finish(); },
      error() { finish("ニコニコの外部プレーヤーで再生できません。別の候補を選ぶか再試行してください。"); }
    });
    signal.addEventListener("abort", cancel, { once: true });
    player.playVideo();
  });
}
