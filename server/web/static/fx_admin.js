window.fxAdmin = (() => {
  const el = name => document.getElementById("fx-" + name);
  const assist = document.getElementById("live-fx")?.dataset?.assist==="1";
  const bank = el("bank").querySelectorAll("button");
  const select = el("overlay");
  const controls = document.querySelectorAll("#live-fx button, #live-fx select, #live-fx input");
  controls.forEach(c => c.disabled = true);
  let current, sending = false, pending = false, timer;
  let clock, taps = [];
  function status() {
    if (!current) return;
    const ready = clock?.bpm && Date.now() - clock.at < 900;
    el("tempo").textContent = current.sync === "off" ? "自動FXをオンにすると、指定した拍数ごとに効果が変わります。"
      : current.sync === "manual" ? "手動同期中 · TAPでテンポと拍の頭を合わせられます。"
      : ready && clock.estimated ? "受信音から推定 · "+clock.bpm.toFixed(1)+" BPM"
      : ready ? "内部Deck " + clock.deck + " · " + clock.bpm.toFixed(1) + " BPM · " +
        (clock.grid ? "ビートグリッド" : "曲頭から推定")
      : "同期信号待ち · BPMが取れない場合はTAPで手動同期できます。";
  }
  setInterval(status, 500);
  function draw(value) {
    if (current && Object.keys(value).every(k => current[k] === value[k])) return;
    current = value;
    controls.forEach(c => c.disabled = false);
    for (const b of bank) {
      const on = !value.auto && b.dataset.effect === value.effect;
      b.classList.toggle("primary", on);
      b.setAttribute("aria-pressed", String(on));
    }
    for (const key of ["opacity", "strength"]) {
      el(key).value = value[key];
      el(key + "-val").textContent = value[key] + "%";
    }
    el("target").value = value.fx_target;
    el("visual").value = value.visual;
    const picked = Array.from(el("visual").options).find(o => o.value === value.resolved_visual);
    el("picked").textContent = value.visual === "random" && picked ? "選択中 · " + picked.textContent : "";
    if (assist) {
      const active = Array.from(bank).find(b=>b.dataset.effect===value.effect);
      const effect = value.auto ? "自動" : value.effect!=="off" && active?.textContent.trim();
      const visual = value.visual!=="off" && (picked || el("visual").selectedOptions[0])?.textContent;
      const parts = [effect && effect+" "+value.strength+"%", value.sync!=="off" && value.interval+"拍",
        visual && visual+({overlay:" 重ね",always:" 常時",missing:" 待機"})[value.visual_mode], value.overlay];
      const summary = document.getElementById("fxSummary");
      summary.textContent = summary.title = parts.filter(Boolean).join("  /  ") || "OFF";
    }
    el("visual-mode").value = value.visual_mode;
    el("visual-options").hidden = value.visual_mode !== "overlay";
    el("visual-opacity").value = value.visual_opacity;
    el("visual-opacity-val").textContent = value.visual_opacity + "%";
    el("sync").value = value.sync;
    el("interval").value = value.interval;
    el("bpm").value = value.bpm;
    el("auto").classList.toggle("primary", value.auto);
    el("auto").setAttribute("aria-pressed", String(value.auto));
    status();
    select.value = value.overlay;
  }
  async function refresh() {
    try {
      const response = await fetch("/api/live-fx/assets");
      if (!response.ok) throw Error();
      const {files, folder} = await response.json();
      el("path").textContent = folder;
      select.replaceChildren(new Option("なし", ""), ...files.map(f => new Option(f, f)));
      select.value = current?.overlay || "";
      if (current?.overlay && !files.includes(current.overlay)) {
        select.add(new Option("見つかりません · " + current.overlay, current.overlay, true, true));
      }
    } catch { el("path").textContent = "素材フォルダを読み込めません。"; }
  }
  async function send() {
    if (sending || !pending) return;
    sending = true;
    pending = false;
    try {
      const response = await fetch("/api/live-fx", {
        method:"POST", headers:{"Content-Type":"application/json",...(assist?{"X-Assist":"1"}:{})}, body:JSON.stringify(current)
      });
      if (!response.ok) throw Error();
      const applied = await response.json();
      if (!pending) draw(applied);
      el("error").textContent = "";
    } catch {
      el("error").textContent = "反映できませんでした。接続と素材を確認してください。";
      const state = await fetch(assist?"/status":"/api/state").then(r => r.json()).catch(() => null);
      if (!pending && state?.live_fx) draw(state.live_fx);
    } finally {
      sending = false;
      if (pending) send();
    }
  }
  function change(patch, slider = false) {
    draw({...current, ...patch});
    pending = true;
    if (!slider) { clearTimeout(timer); timer = null; send(); }
    else if (!timer) timer = setTimeout(() => { timer = null; send(); }, 50);
  }
  for (const b of bank) b.onclick = () => change({effect:b.dataset.effect, auto:false});
  el("target").onchange = () => change({fx_target:el("target").value});
  el("visual").onchange = () => {
    const visual = el("visual").value;
    change({visual, sync:!assist && visual !== "off" && current.sync === "off" ? "deck" : current.sync});
  };
  el("visual-opacity").oninput = () => change({visual_opacity:Number(el("visual-opacity").value)}, true);
  el("visual-mode").onchange = () => change({visual_mode:el("visual-mode").value});
  el("sync").onchange = () => {
    const sync = el("sync").value;
    change({sync, auto:sync !== "off" && current.auto, anchor:Date.now()});
  };
  el("interval").onchange = () => change({interval:Number(el("interval").value)});
  el("auto").onclick = () => change({auto:!current.auto,
    sync:current.sync === "off" ? "deck" : current.sync, effect:"off"});
  function manual(bpm, anchor) {
    change({sync:"manual", bpm:Math.round(bpm * 100) / 100, anchor});
  }
  el("bpm").onchange = () => {
    const bpm = Number(el("bpm").value);
    if (bpm >= 40 && bpm <= 300) manual(bpm, Date.now());
    else el("bpm").value = current.bpm;
  };
  el("tap").onclick = () => {
    const now = Date.now(), gap = now - taps.at(-1);
    if (gap > 1500 || gap < 200) taps = [];
    taps.push(now);
    if (taps.length > 8) taps.shift();
    manual(taps.length > 1 ? 60000 * (taps.length - 1) / (now - taps[0]) : current.bpm, now);
  };
  for (const key of ["opacity", "strength"]) {
    el(key).oninput = () => change({[key]:Number(el(key).value)}, true);
  }
  select.onchange = () => change({overlay:select.value});
  el("clear").onclick = () => change({effect:"off", overlay:"", auto:false, sync:"off", visual:"off"});
  el("refresh").onclick = refresh;
  refresh();
  return {clock(msg) { clock = msg; status(); }, sync(value) { if (value && !pending && !sending) draw(value); }};
})();
