// Each local track owns its overlay. The mixer retains sole control of layer opacity.
// Derive each pulse from an absolute beat, so dropped frames, seeks and
// browser-source reloads cannot accumulate a timer error.
function fxBeatFrame(config, sample, now) {
  const manual = config.sync === "manual";
  if (!manual && (!sample?.bpm || now - sample.at > 900 || sample.at > now + 100)) return null;
  const beat = manual ? (now - config.anchor) * config.bpm / 60000
    : sample.beat + (now - sample.at) * sample.bpm / 60000;
  if (beat < 0) return null;
  const step = Math.floor(beat / config.interval);
  const phase = beat - step * config.interval;
  // Use a repeatable sequence across all OBS clients. Alternate two groups
  // to avoid consecutive repeats even when the track loops.
  const index = (step % 2) * 2 + ((Math.imul(step ^ (step >>> 3), 2654435761) >>> 30) & 1);
  const effect = config.auto ? ["zoom", "vhs", "rgb", "glitch"][index] : config.effect;
  const envelope = Math.max(0, 1 - phase / .85);
  return {effect, amount:config.strength / 100 * envelope * envelope};
}

window.liveFX = (() => {
  const layers = new Set();
  const defs = document.createElement("div");
  defs.innerHTML = `
    <svg width="0" height="0" style="position:absolute" aria-hidden="true">
      <defs><filter id="fx-split" color-interpolation-filters="sRGB">
        <feColorMatrix in="SourceGraphic" values="1 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 1 0"/>
        <feOffset id="fx-red" result="red"/>
        <feColorMatrix in="SourceGraphic" values="0 0 0 0 0  0 1 0 0 0  0 0 0 0 0  0 0 0 1 0" result="green"/>
        <feColorMatrix in="SourceGraphic" values="0 0 0 0 0  0 0 0 0 0  0 0 1 0 0  0 0 0 1 0"/>
        <feOffset id="fx-blue"/>
        <feBlend in2="green" mode="screen"/>
        <feBlend in2="red" mode="screen"/>
      </filter></defs>
    </svg>
    <style>
      .layer .fx-asset { position:absolute; inset:0; width:100%; height:100%; object-fit:contain; z-index:3; pointer-events:none; }
      .fx-zoom .fx-target { animation:fx-pulse 1.6s ease-in-out infinite alternate; }
      @keyframes fx-pulse { from { transform:scale(1); } to { transform:scale(calc(1 + var(--amount) * .32)); } }
      .fx-rgb .fx-target { filter:url(#fx-split); }
      .fx-glitch .fx-target { animation:fx-cut 1.85s steps(1,end) infinite; }
      @keyframes fx-cut {
        0%, 14%, 53%, 69%, 100% { transform:none; filter:none; }
        8%, 62% { transform:translateX(calc(3% * var(--amount))) scale(1.07); filter:url(#fx-split); }
        11%, 49%, 65% { transform:translateX(calc(-2% * var(--amount))) skewX(calc(4deg * var(--amount))) scale(1.08); filter:url(#fx-split); }
      }
      .fx-vhs .fx-target { filter:saturate(calc(1 - .6 * var(--amount))) sepia(calc(.35 * var(--amount))) blur(calc(1px * var(--amount))); }
      .fx-vhs .generated-overlay.fx-target {
        mask-image:repeating-linear-gradient(#000 0 3px, rgba(0,0,0,.35) 3px 4px);
      }
      .fx-vhs .fx-base.fx-target::after, .fx-vhs .fg-wrap.fx-target::after { content:""; position:absolute; inset:0; z-index:2; opacity:var(--amount);
        background:repeating-linear-gradient(#0006 0 1px,transparent 1px 4px),
                   linear-gradient(transparent 40%,#fff3 48%,transparent 50%);
        background-size:100% 4px,100% 180%; animation:fx-track 4s linear infinite; }
      .fx-sync.fx-zoom .fx-target { animation:none; transform:scale(calc(1 + var(--amount) * .32)); }
      .fx-sync.fx-glitch .fx-target { animation:none; transform:translateX(calc(-3% * var(--amount))) skewX(calc(4deg * var(--amount))) scale(calc(1 + .1 * var(--amount))); filter:url(#fx-split); }
      @keyframes fx-track { to { background-position:0 4px,0 180%; } }
    </style>`;
  document.body.appendChild(defs);
  let config = {effect:"off", strength:0, overlay:"", opacity:0};

  let sample = null, frameId = null, previous = "";
  const synced = () => config.sync === "manual" || config.sync === "deck";

  function tick() {
    frameId = null;
    const frame = synced() ? fxBeatFrame(config, sample, Date.now())
      : {effect:config.effect, amount:config.strength / 100};
    const amount = Math.round((frame?.amount || 0) * 1000) / 1000;
    const effect = amount ? frame.effect : "off";
    const signature = effect + amount + synced();
    if (signature !== previous) {
      previous = signature;
      const x = Math.round(amount * 22);
      defs.querySelector("#fx-red").setAttribute("dx", x);
      defs.querySelector("#fx-blue").setAttribute("dx", -x);
      for (const item of layers) paint(item, effect, amount);
    }
    if (layers.size && synced() && frame && (config.auto || config.effect !== "off")) {
      frameId = requestAnimationFrame(tick);
    }
  }

  function refresh() {
    if (frameId !== null) cancelAnimationFrame(frameId);
    previous = "";
    tick();
  }

  function paint(item, effect, amount) {
    const {node} = item;
    if (synced()) node.classList.add("fx-sync");
    else node.classList.remove("fx-sync");
    if (item.effect !== effect) {
      if (item.effect) node.classList.remove("fx-" + item.effect);
      node.classList.add("fx-" + effect);
      item.effect = effect;
    }
    node.style.setProperty("--amount", amount);
  }

  function render(item) {
    const {node, generated} = item;
    const target = config.fx_target || "both";
    node.querySelector?.(".fx-base")?.classList.toggle("fx-target", target !== "video");
    node.querySelector?.(".fg-wrap")?.classList.toggle("fx-target",
      generated ? target !== "video" : target !== "generated");
    node.querySelector?.(".generated-overlay")?.classList.toggle("fx-target", target !== "video");
    if (item.name !== config.overlay) {
      clearAsset(item);
      item.name = config.overlay;
      if (item.name) {
        const webm = /\.webm$/i.test(item.name);
        const asset = document.createElement(webm ? "video" : "img");
        item.asset = asset;
        asset.className = "fx-asset";
        asset.onerror = () => { if (item.asset === asset) clearAsset(item); };
        if (webm) {
          asset.muted = true;
          asset.loop = asset.autoplay = asset.playsInline = true;
        } else asset.alt = "";
        asset.src = "/api/live-fx/assets/" + encodeURIComponent(item.name);
        node.appendChild(asset);
      }
    }
    if (item.asset) item.asset.style.opacity = config.opacity / 100;
  }

  function clearAsset(item) {
    const media = item.asset;
    if (!media) return;
    item.asset = null;
    media.onerror = null;
    media.remove();
    if (media.tagName === "VIDEO") {
      media.pause();
      media.removeAttribute("src");
      media.load();
    }
  }

  return {
    attach(node, generated = false) {
      const releaseVisual = generated ? null : window.visuals?.overlay(node);
      const item = {node, generated};
      layers.add(item);
      render(item);
      refresh();
      return () => { layers.delete(item); clearAsset(item); releaseVisual?.(); };
    },
    clock(message) {
      sample = message;
      if (config.sync === "deck" && frameId === null) refresh();
    },
    sync(next) {
      if (Object.keys(next).every(k => config[k] === next[k])) return;
      if (next.sync !== config.sync) sample = null;
      config = next;
      for (const item of layers) render(item);
      refresh();
    }
  };
})();
