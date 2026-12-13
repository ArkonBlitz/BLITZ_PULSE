// Run the test in the visible admin window. It must never change the live output.
let youtubeLoading;
function loadPreviewApi() {
  if (window.YT?.Player) return Promise.resolve(window.YT);
  if (youtubeLoading) return youtubeLoading;
  youtubeLoading = new Promise((resolve, reject) => {
    const script = document.createElement("script");
    const fail = () => {
      clearTimeout(timer);
      youtubeLoading = null;
      script.remove();
      reject(new Error("YouTubeプレーヤーを読み込めません。通信環境を確認してください。"));
    };
    const timer = setTimeout(fail, 10000);
    window.onYouTubeIframeAPIReady = () => {
      clearTimeout(timer);
      resolve(window.YT);
    };
    script.onerror = fail;
    script.src = "https://www.youtube.com/iframe_api";
    document.head.appendChild(script);
  });
  return youtubeLoading;
}

function previewPlayback(api, mount, id, signal) {
  return new Promise((resolve, reject) => {
    let player, settled = false, playingTimer;
    const timeout = setTimeout(() => end("再生開始を確認できませんでした。通信環境を確認して再試行してください。"), 15000);
    const cancel = () => end("確認を中止しました。");
    function end(reason) {
      if (settled) return;
      settled = true;
      clearTimeout(timeout);
      clearTimeout(playingTimer);
      signal.removeEventListener("abort", cancel);
      try { player?.destroy(); } catch {}
      mount.replaceChildren();
      if (reason) reject(new Error(reason));
      else resolve();
    }
    if (signal.aborted) return cancel();
    signal.addEventListener("abort", cancel, { once: true });
    const target = document.createElement("div");
    mount.replaceChildren(target);
    try {
      player = new api.Player(target, {
        width: "100%", height: "100%", videoId: id,
        playerVars: { autoplay: 0, mute: 1, controls: 0, disablekb: 1, playsinline: 1,
          rel: 0, loop: 1, playlist: id, fs: 0, iv_load_policy: 3, cc_load_policy: 0 },
        events: {
          onReady(e) {
            if (settled) return;
            e.target.mute();
            e.target.playVideo();
          },
          onStateChange(e) {
            clearTimeout(playingTimer);
            if (settled || e.data !== api.PlayerState.PLAYING) return;
            // CUED, a thumbnail or a transient PLAYING edge are insufficient.
            playingTimer = setTimeout(() => {
              if (settled) return;
              try {
                if (e.target.getPlayerState() === api.PlayerState.PLAYING &&
                    e.target.getVideoData().video_id === id) end();
              } catch { end("動画を確認できませんでした。再試行してください。"); }
            }, 800);
          },
          onAutoplayBlocked() { end("ブラウザが自動再生を制限しています。再生を許可して再試行してください。"); },
          onError(e) {
            const reason = {
              2: "動画IDが正しくありません。",
              5: "この環境で再生できません。別のブラウザでも確認してください。",
              100: "非公開、削除済み、または存在しない動画です。",
              101: "投稿者が外部プレーヤーでの再生を許可していません。",
              150: "投稿者が外部プレーヤーでの再生を許可していません。",
              153: "プレーヤーの参照元を確認できません。管理画面を通常のブラウザで開き直してください。"
            }[e.data] || "YouTubeで再生できませんでした。";
            end(reason + "（YouTube " + e.data + "）");
          }
        }
      });
    } catch { end("プレーヤーを起動できませんでした。"); }
  });
}

async function checkMappingPlayback(body) {
  if (body.type !== "youtube" && body.type !== "niconico") return true;
  const dialog = document.getElementById("yt-check");
  if (dialog.open) return false;
  const status = document.getElementById("yt-status");
  const mount = document.getElementById("yt-preview");
  const close = document.getElementById("yt-cancel");
  const retry = document.getElementById("yt-retry");
  const controller = new AbortController();
  const { signal } = controller;
  document.getElementById("yt-track").textContent = [body.artist, body.title].filter(Boolean).join(" — ");
  dialog.oncancel = () => controller.abort();
  close.onclick = () => { controller.abort(); dialog.close(); };
  dialog.showModal();
  while (!signal.aborted) {
    retry.hidden = true;
    close.textContent = "キャンセル";
    mount.hidden = true;
    status.textContent = "動画を確認しています…";
    try {
      const res = await fetch("/api/mapping/preview", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ video: body.video }), signal
      });
      const item = await res.json();
      if (!res.ok) throw new Error(item.detail || "動画IDを確認できません。");
      if (signal.aborted) return false;
      const nico = item.video_id.startsWith("nico:");
      const api = nico ? null : await loadPreviewApi();
      if (signal.aborted) return false;
      mount.hidden = false;
      status.textContent = "無音でテスト再生中です。再生できたら自動で登録します。";
      if (nico) await previewNico(mount, item.video_id, signal);
      else await previewPlayback(api, mount, item.video_id, signal);
      if (signal.aborted) return false;
      body.playback_checked_id = item.video_id;
      dialog.close();
      return true;
    } catch (error) {
      if (signal.aborted) return false;
      mount.hidden = true;
      status.textContent = "登録していません。 " + error.message;
      retry.hidden = false;
      close.textContent = "閉じる";
      await new Promise(resolve => {
        retry.onclick = resolve;
        signal.addEventListener("abort", resolve, {once:true});
      });
    }
  }
  return false;
}
