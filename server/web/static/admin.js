(function () {
  "use strict";

  let localFiles = null;
  let recentTracks = [];
  let lastState = null;
  const storedDeck1 = localStorage.getItem("blitzpulse.deckSlot1");
  const storedDeck2 = localStorage.getItem("blitzpulse.deckSlot2");
  const deckSlots = { "1": storedDeck1 || "1", "2": storedDeck2 || "2" };
  let deckSlotsAutoSelected = !!(storedDeck1 || storedDeck2);
  let recognitionDialogShown = false;
  // When the "finding the decks" banner first appeared, so it can count up.
  let deckSearchStartedAt = null;

  function showRecognitionCompleteOnce(state) {
    if (recognitionDialogShown || !state.deck_link_ready) return;
    recognitionDialogShown = true;
    const dialog = document.getElementById("recognition-complete");
    if (dialog && typeof dialog.showModal === "function") dialog.showModal();
  }

  async function callApi(path, body) {
    await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    }).catch((e) => console.error(e));
  }
  window.callApi = callApi;

  window.selectDeckSlot = (slot, internalDeck) => {
    deckSlots[String(slot)] = String(internalDeck);
    deckSlotsAutoSelected = true;
    localStorage.setItem(`blitzpulse.deckSlot${slot}`, String(internalDeck));
    if (lastState) render(lastState);
  };

  function updateDeckSelectors(state) {
    const detected = new Set(Object.keys(state.decks || {}));
    if (state.tempo_master_deck != null) detected.add(String(state.tempo_master_deck));

    // First visit: when the bridge visibly uses 1 and 3, show those two rather
    // than an empty hard-coded Deck 2. A manual choice always wins afterwards.
    if (!deckSlotsAutoSelected && detected.size >= 2) {
      const ordered = [...detected].sort((a, b) => Number(a) - Number(b));
      deckSlots["1"] = ordered[0];
      deckSlots["2"] = ordered[1];
      deckSlotsAutoSelected = true;
    }

    updateMixUrl();
    const choices = [...new Set(["1", "2", "3", "4", ...detected])]
      .sort((a, b) => Number(a) - Number(b));
    for (const slot of ["1", "2"]) {
      const select = document.getElementById(`deck${slot}-source`);
      if (!select) continue;
      select.innerHTML = choices.map((key) =>
        `<option value="${key}">内部 DECK ${key}${detected.has(key) ? " · 検出済み" : ""}</option>`
      ).join("");
      select.value = deckSlots[slot];
    }
  }

  window.pickRecent = (index) => {
    const track = recentTracks[index];
    if (!track) return;
    callApi("/api/force_track", { artist: track.artist, title: track.title });
    const slider = document.getElementById("xfader");
    if (slider) slider.value = 50;
    updateXfaderActive();
  };

  function updateXfaderActive() {
    const current = document.getElementById("artist").textContent + "|" + document.getElementById("title").textContent;
    const leftMatch = recentTracks[1] && (recentTracks[1].artist + "|" + recentTracks[1].title) === current;
    const rightMatch = recentTracks[0] && (recentTracks[0].artist + "|" + recentTracks[0].title) === current;
    document.getElementById("xfader-label-left").classList.toggle("active", !!leftMatch);
    document.getElementById("xfader-label-right").classList.toggle("active", !!rightMatch);
  }

  function initXfader() {
    const slider = document.getElementById("xfader");
    if (!slider) return;
    slider.addEventListener("change", () => {
      const v = Number(slider.value);
      if (v < 45) window.pickRecent(1);
      else if (v > 55) window.pickRecent(0);
      else slider.value = 50;
    });
  }

  function initCollapsibles() {
    for (const details of document.querySelectorAll("details[data-collapse-key]")) {
      const storageKey = `blitzpulse.admin.open.${details.dataset.collapseKey}`;
      try {
        const saved = localStorage.getItem(storageKey);
        if (saved !== null) details.open = saved === "1";
      } catch (e) { /* private browsing/storage denial: native details still works */ }
      details.addEventListener("toggle", () => {
        try { localStorage.setItem(storageKey, details.open ? "1" : "0"); }
        catch (e) { /* ignore */ }
      });
    }
  }

  function initAdminMenu() {
    const button = document.getElementById("admin-menu-button");
    const menu = document.getElementById("admin-menu");
    if (!button || !menu) return;

    const close = () => {
      menu.hidden = true;
      button.setAttribute("aria-expanded", "false");
    };
    const open = () => {
      menu.hidden = false;
      button.setAttribute("aria-expanded", "true");
    };

    button.addEventListener("click", (event) => {
      event.stopPropagation();
      if (menu.hidden) open(); else close();
    });
    for (const link of menu.querySelectorAll("[data-jump-target]")) {
      link.addEventListener("click", (event) => {
        event.preventDefault();
        const target = document.getElementById(link.dataset.jumpTarget);
        if (!target) return;
        // A destination can be a folded <details>, or sit inside one. Open the
        // full ancestor chain before scrolling so the browser lands on content
        // the user can actually see.
        let node = target;
        while (node) {
          if (node.tagName === "DETAILS") node.open = true;
          node = node.parentElement;
        }
        close();
        requestAnimationFrame(() => target.scrollIntoView({ behavior: "smooth", block: "start" }));
      });
    }
    document.addEventListener("click", (event) => {
      if (!menu.hidden && !menu.contains(event.target) && event.target !== button) close();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") close();
    });
  }

  async function loadLocalFiles() {
    try {
      const res = await fetch("/api/local_videos");
      const nextFiles = await res.json();
      if (localFiles !== null && JSON.stringify(nextFiles) === JSON.stringify(localFiles)) return;
      localFiles = nextFiles;
      const list = document.getElementById("local-video-options");
      if (list) {
        list.innerHTML = localFiles
          .map((file) => `<option value="${escapeAttr(file)}"></option>`)
          .join("");
      }
      const count = document.getElementById("local-video-count");
      if (count) count.textContent = `${localFiles.length}本の動画を認識済み · 追加した動画は自動で反映されます`;
      for (const id of ["premap-local", "deck1-local", "deck2-local"]) {
        const input = document.getElementById(id);
        if (input) input.placeholder = `動画名を検索（${localFiles.length}本）`;
      }
    } catch (e) { /* ignore */ }
  }

  async function loadMappings() {
    try {
      const res = await fetch("/api/mappings");
      const items = await res.json();
      document.getElementById("mapping-count").textContent = items.length;
      if (applePanel.open && collection.length) {
        const mapped = new Set(items.map(m => m.key));
        for (const track of collection) {
          if (track.key) track.mapped = mapped.has(track.key);
        }
        filterCollection();
      }
      const list = document.getElementById("mappings");
      list.innerHTML = "";
      for (const m of items) {
        const li = document.createElement("li");
        const name = (m.artist || m.title) ? `${m.artist} - ${m.title}` : m.key;
        const target = m.type === "local" ? (m.path || "") : m.type === "niconico" ? `https://www.nicovideo.jp/watch/${m.video_id.slice(5)}` : `https://youtu.be/${m.video_id}`;
        const info = document.createElement("div");
        info.className = "cand-info";
        info.innerHTML = `
          <div class="title">${escapeHtml(name)} <span class="badge ${escapeAttr(m.type)}">${escapeHtml(m.type)}</span></div>
          <div class="meta">${escapeHtml(target)}</div>`;
        const btn = document.createElement("button");
        btn.className = "danger";
        btn.textContent = "削除";
        btn.onclick = () => window.deleteMapping(m.key);
        const btnWrap = document.createElement("div");
        btnWrap.className = "btn-row";
        btnWrap.appendChild(btn);
        li.appendChild(info);
        li.appendChild(btnWrap);
        list.appendChild(li);
      }
    } catch (e) { /* ignore */ }
  }

  window.addMapping = async (type) => {
    const artist = document.getElementById("premap-artist").value.trim();
    const title = document.getElementById("premap-title").value.trim();
    if (!artist && !title) { alert("ArtistかTitleを入力してください"); return; }
    const body = { artist, title, type };
    if (type === "local") {
      body.path = document.getElementById("premap-local").value;
      if (!body.path) { alert("ローカル動画を選択してください"); return; }
    } else {
      body.video = document.getElementById("premap-youtube").value.trim();
      if (!body.video) { alert("YouTube・ニコニコのURLか動画IDを入力してください"); return; }
    }
    if (!await checkMappingPlayback(body)) return;
    const res = await fetch("/api/mapping", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).catch(() => null);
    if (!res || !res.ok) {
      const detail = res ? (await res.json().catch(() => ({}))).detail : null;
      alert(detail || "登録に失敗しました");
      return;
    }
    document.getElementById("premap-artist").value = "";
    document.getElementById("premap-title").value = "";
    document.getElementById("premap-youtube").value = "";
    document.getElementById("premap-query").value = "";
    loadMappings();
  };

  let searchVersion = 0;
  window.searchMappingCandidates = async () => {
    const version = ++searchVersion;
    const artist = document.getElementById("premap-artist").value.trim();
    const title = document.getElementById("premap-title").value.trim();
    const query = document.getElementById("premap-query").value.trim();
    if (!artist && !title && !query) { alert("検索語かArtist/Titleを入力してください"); return; }
    const list = document.getElementById("premap-candidates");
    list.innerHTML = `<li style="color:var(--text-muted);">検索中…</li>`;
    const res = await fetch("/api/mapping/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ artist, title, query, provider: document.getElementById("search-provider").value }),
    }).catch(() => null);
    if (version !== searchVersion) return;
    if (!res || !res.ok) {
      const detail = res ? (await res.json().catch(() => ({}))).detail : null;
      if (version !== searchVersion) return;
      list.innerHTML = `<li style="color:var(--red);">${escapeHtml(detail || "検索に失敗しました")}</li>`;
      return;
    }
    const items = await res.json();
    if (version !== searchVersion) return;
    // What the server searched for, computed the same way it does, so the
    // "nothing found" message can name it without the reply having to carry it.
    const asked = query || [artist, title].filter(Boolean).join(" ");
    list.innerHTML = "";
    if (!Array.isArray(items) || !items.length) {
      list.innerHTML = `<li style="color:var(--text-muted);">「${escapeHtml(asked)}」の候補が見つかりませんでした</li>`;
      return;
    }
    // Registering needs an artist and a title to key the mapping by. When the
    // DJ searched by free text alone there is nothing to key it to, so the
    // buttons say so rather than failing after the click.
    const canRegister = Boolean(artist || title);
    items.forEach((c, index) => list.appendChild(renderCandidate(c, index + 1, artist, title, canRegister)));
    if (!canRegister) {
      const note = document.createElement("li");
      note.style.color = "var(--text-muted)";
      note.textContent = "登録するにはアーティストと曲名を入力してください。";
      list.insertBefore(note, list.firstChild);
    }
  };

  function renderCandidate(c, rank, artist, title, canRegister) {
    const li = document.createElement("li");
    li.className = "cand";

    const rankEl = document.createElement("div");
    rankEl.className = "cand-rank";
    rankEl.textContent = rank;

    const thumb = document.createElement("img");
    thumb.className = "cand-thumb";
    thumb.loading = "lazy";
    thumb.alt = "";
    const nico = c.video_id.startsWith("nico:");
    if (nico && !c.thumbnail) thumb.hidden = true;
    else thumb.src = c.thumbnail || `https://i.ytimg.com/vi/${encodeURIComponent(c.video_id)}/mqdefault.jpg`;

    const main = document.createElement("div");
    main.className = "cand-main";
    const heading = document.createElement("div");
    heading.className = "title";
    heading.textContent = c.title;
    const meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent = [c.channel, c.views].filter(Boolean).join(" ・ ");
    const badges = document.createElement("div");
    badges.className = "cand-badges";
    const addBadge = (text, kind) => {
      const badge = document.createElement("span");
      badge.className = "cand-badge" + (kind ? ` ${kind}` : "");
      badge.textContent = text;
      badges.appendChild(badge);
    };
    addBadge(nico ? "ニコニコ" : "YouTube");
    if (c.duration) addBadge(c.duration);
    if (c.live) addBadge("ライブ配信", "warn");
    if (c.embeddable === false) addBadge("埋め込み不可", "bad");
    if (c.embeddable == null) addBadge("再生未確認", "warn");
    main.appendChild(heading);
    main.appendChild(meta);
    if (badges.childElementCount) main.appendChild(badges);

    const actions = document.createElement("div");
    actions.className = "cand-actions";
    const pick = document.createElement("button");
    pick.className = "primary";
    pick.textContent = "これで登録";
    pick.disabled = !canRegister || c.embeddable === false;
    if (c.embeddable === false) pick.textContent = "登録不可";
    pick.onclick = () => window.registerMappingCandidate(artist, title, c.video_id);
    const open = document.createElement("a");
    open.href = nico ? "https://www.nicovideo.jp/watch/" + c.video_id.slice(5) : `https://www.youtube.com/watch?v=${encodeURIComponent(c.video_id)}`;
    open.target = "_blank";
    open.rel = "noopener";
    open.textContent = nico ? "ニコニコで見る" : "YouTubeで見る";
    actions.appendChild(pick);
    actions.appendChild(open);

    li.appendChild(rankEl);
    li.appendChild(thumb);
    li.appendChild(main);
    li.appendChild(actions);
    return li;
  }

  window.registerMappingCandidate = async (artist, title, videoId) => {
    const body = { artist, title, type: "youtube", video: videoId };
    if (!await checkMappingPlayback(body)) return;
    const res = await fetch("/api/mapping", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).catch(() => null);
    if (!res || !res.ok) {
      const detail = res ? (await res.json().catch(() => ({}))).detail : null;
      alert(detail || "登録に失敗しました");
      return;
    }
    document.getElementById("premap-candidates").innerHTML = "";
    document.getElementById("premap-artist").value = "";
    document.getElementById("premap-title").value = "";
    document.getElementById("premap-youtube").value = "";
    document.getElementById("premap-query").value = "";
    loadMappings();
  };

  function fillPremap(artist, title) {
    ++searchVersion;
    document.getElementById("premap-candidates").replaceChildren();
    document.getElementById("premap-artist").value = artist || "";
    document.getElementById("premap-title").value = title || "";
    // A leftover free-text query would silently win over the track just sent
    // here, and search for the previous song instead.
    document.getElementById("premap-query").value = "";
  }

  const applePanel = document.getElementById("apple-collection");
  const appleTracks = document.getElementById("apple-tracks");
  const appleFilter = document.getElementById("apple-filter");
  const appleStatus = document.getElementById("apple-status");
  const appleRefresh = document.getElementById("apple-refresh");
  const appleUse = document.getElementById("apple-use");
  const appleSearch = document.getElementById("apple-search");
  const appleSlots = document.querySelectorAll("[data-apple-slot]");
  let collection = [];
  async function placeNamed(track, slot, fromCollection = false) {
    if (!track) return;
    try {
      const res = await fetch(`/api/decks/place_named/${deckSlots[slot]}`, {
        method: "POST", headers: {"Content-Type":"application/json"},
        body: JSON.stringify({key:track.key, collection:fromCollection})
      });
      if (!res.ok) throw new Error((await res.json()).detail);
      if (fromCollection) document.getElementById("apple-placement").textContent =
        `Deck ${slot} に「${track.title}」を割り当てました`;
    } catch (error) {
      alert(error.message || "Deckへの割り当てに失敗しました");
    }
  }
  appleSlots.forEach(button => {
    button.onclick = () => placeNamed(collection[appleTracks.value], button.dataset.appleSlot, true);
  });
  let hintSignature = "";
  function renderUnassigned(state) {
    const root = document.getElementById("detected-tracks");
    const hints = state.unassigned_tracks || [];
    const signature = JSON.stringify(hints);
    if (signature === hintSignature) return;
    hintSignature = signature;
    root.hidden = !hints.length;
    const expanded = new Set([...root.querySelectorAll("details[open]")].map(d => d.dataset.key));
    root.replaceChildren();
    hints.forEach(track => {
      const card = document.createElement("div");
      card.className = "deck";
      const name = document.createElement("div");
      name.className = "deck-track";
      name.textContent = [track.artist, track.title].filter(Boolean).join(" — ");
      const status = document.createElement("div");
      status.className = "hint";
      const origin = {apple_import:"Apple Music 追加", apple_access:"Apple Music 解析ファイル"}[track.source] || "曲を検出";
      status.textContent = origin + " · Deck未確定 · " +
        (track.ready ? track.label || "映像未選択" : "映像を準備中");
      const row = document.createElement("div");
      row.className = "btn-row";
      for (const slot of ["1","2"]) {
        const button = document.createElement("button");
        button.textContent = `Deck ${slot}に割り当て`;
        button.onclick = () => placeNamed(track, slot);
        row.append(button);
      }
      const search = document.createElement("button");
      search.textContent = "映像を検索";
      search.onclick = () => showPremapSearch(track.artist, track.title);
      row.append(search);
      card.append(name, status, row);
      if (track.candidates.length) {
        const details = document.createElement("details");
        details.dataset.key = track.key;
        details.open = expanded.has(track.key);
        const summary = document.createElement("summary");
        summary.textContent = `映像候補（${track.candidates.length}件）`;
        const list = document.createElement("ul");
        track.candidates.forEach((c, i) => list.append(renderCandidate(c, i+1, track.artist, track.title, true)));
        details.append(summary, list);
        card.append(details);
      }
      root.append(card);
    });
  }
  function filterCollection() {
    const fold = s => s.normalize("NFKC").toLowerCase();
    const terms = fold(appleFilter.value).trim().split(/\s+/);
    const selection = appleTracks.value;
    appleTracks.replaceChildren();
    collection.forEach((track, i) => {
      const name = [track.artist, track.title].filter(Boolean).join(" — ");
      if (terms.every(term => fold(name).includes(term))) {
        appleTracks.add(new Option((track.mapped ? "登録済み · " : "") + name, String(i)));
      }
    });
    if (selection && [...appleTracks.options].some(o => o.value === selection)) appleTracks.value = selection;
    appleUse.disabled = appleSearch.disabled = !appleTracks.options.length;
    appleSlots.forEach(b => b.disabled = appleUse.disabled);
    appleStatus.textContent = collection.length ? appleTracks.options.length + " / " + collection.length + " 曲"
      : "Apple Music 曲がありません。rekordboxのコレクションに追加後、再読み込みしてください。";
  }
  async function loadCollection() {
    if (appleRefresh.disabled) return;
    appleRefresh.disabled = appleUse.disabled = appleSearch.disabled = true;
    appleFilter.disabled = true;
    appleSlots.forEach(b => b.disabled = true);
    collection = [];
    appleTracks.replaceChildren();
    appleStatus.textContent = "コレクションを読み込み中…";
    try {
      const result = await fetch("/api/collection/apple-music", {cache:"no-store"});
      const data = await result.json();
      if (!result.ok || !Array.isArray(data)) throw new Error(data.detail);
      collection = data;
      filterCollection();
    } catch {
      appleStatus.textContent = "コレクションを読み込めません。rekordboxの設定を確認して再試行してください。";
    } finally {
      appleRefresh.disabled = appleFilter.disabled = false;
    }
  }
  applePanel.ontoggle = () => { if (applePanel.open) loadCollection(); };
  appleRefresh.onclick = loadCollection;
  appleFilter.oninput = filterCollection;
  function useAppleTrack(search) {
    const track = collection[appleTracks.value];
    if (!track) return;
    fillPremap(track.artist, track.title);
    document.getElementById("premap-local").value = "";
    document.getElementById("premap-youtube").value = "";
    if (search) window.searchMappingCandidates();
  }
  appleUse.onclick = () => useAppleTrack(false);
  appleSearch.onclick = () => useAppleTrack(true);

  window.fillFromMaster = () => {
    if (!lastState || !lastState.track) { alert("マスターの曲がまだ検出されていません"); return; }
    fillPremap(lastState.track.artist, lastState.track.title);
  };

  window.calibrateMasterDeck = async (deck) => {
    const res = await fetch(`/api/decks/calibrate/${deck}`, { method: "POST" }).catch(() => null);
    if (!res || !res.ok) {
      const detail = res ? await res.json().catch(() => ({})) : {};
      alert(detail.detail || "現在のMASTERを登録できませんでした");
      return;
    }
    alert(`現在のMASTERをDECK ${deck}として登録しました`);
  };

  window.clearDeckDisplay = async (deckKey) => {
    const internalKey = deckSlots[String(deckKey)] || String(deckKey);
    const d = lastState && lastState.decks ? lastState.decks[internalKey] : null;
    if (!d || (!d.artist && !d.title)) { alert("このDeckに曲表示はありません"); return; }
    if (d.tempo_master || d.playing) { alert("MASTERまたは再生中のDeckは消去できません"); return; }
    if (!confirm(`${d.artist || ""} - ${d.title || ""}\n\nこのDeckの古い曲表示を消しますか？`)) return;
    const res = await fetch(`/api/decks/clear/${encodeURIComponent(internalKey)}`, {
      method: "POST",
    }).catch(() => null);
    if (!res || !res.ok) {
      const detail = res ? await res.json().catch(() => ({})) : {};
      alert(detail.detail || "曲表示を消去できませんでした");
    }
  };

  // Search results for whatever is on a deck, offered as soon as it is loaded.
  // Picking one here assigns it to that deck and preloads it, so the choice is
  // made while the track is still cueing rather than after the automatic pick
  // has already gone out on air.
  window.pickDeckCandidate = async (deckKey, videoId) => {
    const input = document.getElementById(`deck${deckKey}-youtube`);
    if (input) input.value = videoId;
    await window.assignToDeck(deckKey, "youtube");
  };

  function renderDeckCandidates(deckKey, deck) {
    const box = document.getElementById(`deck${deckKey}-candidates`);
    if (!box) return;
    const candidates = (deck && deck.candidates) || [];
    if (!candidates.length) {
      box.innerHTML = "";
      return;
    }
    const current = deck.preload_source?.video_id;
    const signature = JSON.stringify([current, candidates]);
    if (box.dataset.results === signature && box.childElementCount) return;
    box.dataset.results = signature;
    box.scrollTop = 0;
    box.innerHTML = candidates.map((c, i) => {
      const chosen = current === c.video_id ? " is-current" : "";
      return `<button class="deck-cand${chosen}" ${c.embeddable === false ? "disabled" : ""} onclick="pickDeckCandidate('${escapeHtml(deckKey)}','${escapeHtml(c.video_id)}')">
        <span class="hint">${i + 1}</span>
        ${c.thumbnail ? `<img loading="lazy" width="64" height="36" alt="" src="${escapeHtml(c.thumbnail)}">` : ""}
        <span class="cand-title">${escapeHtml(c.title)}${c.embeddable == null ? " · 再生未確認" : ""}</span>
        <span class="cand-meta">${c.video_id.startsWith("nico:") ? "ニコニコ" : "YouTube"} · ${escapeHtml(c.channel)} · ${escapeHtml(String(c.score))}</span>
      </button>`;
    }).join("");
  }

  window.fillFromDeck = (deckKey) => {
    const internalKey = deckSlots[String(deckKey)] || String(deckKey);
    const d = lastState && lastState.decks ? lastState.decks[internalKey] : null;
    if (!d || (!d.artist && !d.title)) { alert("そのデッキに曲がロードされていません"); return; }
    fillPremap(d.artist, d.title);
  };

  function showPremapSearch(artist, title) {
    fillPremap(artist, title);
    const card = document.getElementById("premap-card");
    if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
    window.searchMappingCandidates();
  }

  // Search while the next track is still waiting on a deck. Selection is
  // saved through the existing mapping endpoint, which immediately refreshes
  // that loaded deck's preload without touching MASTER/deck detection.
  window.searchForDeck = (deckKey) => {
    const internalKey = deckSlots[String(deckKey)] || String(deckKey);
    const d = lastState && lastState.decks ? lastState.decks[internalKey] : null;
    if (!d || (!d.artist && !d.title)) { alert("そのデッキに曲がロードされていません"); return; }
    showPremapSearch(d.artist, d.title);
  };

  // Tell the bridge which deck the waiting track is actually on. The deck
  // numbering here is the same displayed-slot mapping the rest of the page
  // uses, so "Deck 1" means the card labelled Deck 1.
  window.placeWaitingTrack = async (deckKey) => {
    const internalKey = deckSlots[String(deckKey)] || String(deckKey);
    const res = await fetch(`/api/decks/place_waiting/${internalKey}`, { method: "POST" })
      .catch(() => null);
    if (!res || !res.ok) {
      const detail = res ? (await res.json().catch(() => ({}))).detail : null;
      alert(detail || "Deckへの割り当てに失敗しました");
    }
  };

  window.searchPreparedTrack = () => {
    const track = lastState && lastState.prepared_track;
    if (!track || (!track.artist && !track.title)) { alert("待機中の曲はありません"); return; }
    showPremapSearch(track.artist, track.title);
  };

  window.searchCurrentTrack = () => {
    const track = lastState && lastState.track;
    if (!track || (!track.artist && !track.title)) { alert("現在曲がまだ検出されていません"); return; }
    showPremapSearch(track.artist, track.title);
  };

  // Assign a video directly to whatever track is currently loaded on a deck. Same backend as
  // the pre-mapping form (/api/mapping saves + reresolves the loaded deck), so the preload
  // updates on the spot and the mapping persists for next time.
  window.assignToDeck = async (deckKey, type) => {
    const internalKey = deckSlots[String(deckKey)] || String(deckKey);
    const d = lastState && lastState.decks ? lastState.decks[internalKey] : null;
    if (!d || (!d.artist && !d.title)) { alert("そのデッキに曲がロードされていません"); return; }
    const n = deckKey;
    const body = { artist: d.artist, title: d.title, type };
    if (type === "local") {
      body.path = document.getElementById(`deck${n}-local`).value;
      if (!body.path) { alert("ローカル動画を選択してください"); return; }
    } else {
      body.video = document.getElementById(`deck${n}-youtube`).value.trim();
      if (!body.video) { alert("YouTube・ニコニコのURLか動画IDを入力してください"); return; }
    }
    if (!await checkMappingPlayback(body)) return;
    const res = await fetch("/api/mapping", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).catch(() => null);
    if (!res || !res.ok) {
      const detail = res ? (await res.json().catch(() => ({}))).detail : null;
      alert(detail || "割り当てに失敗しました");
      return;
    }
    document.getElementById(`deck${n}-youtube`).value = "";
    loadMappings();
  };

  async function loadLocalDir() {
    try {
      const res = await fetch("/api/local_dir");
      const info = await res.json();
      document.getElementById("local-dir").value = info.resolved || info.directory || "";
    } catch (e) { /* ignore */ }
  }

  window.chooseLocalDir = async () => {
    const res = await fetch("/api/local_dir/browse", { method: "POST" }).catch(() => null);
    if (!res || !res.ok) {
      const detail = res ? (await res.json().catch(() => ({}))).detail : null;
      alert(detail || "フォルダ選択画面を開けませんでした");
      return;
    }
    const result = await res.json();
    if (result.cancelled) return;
    await loadLocalDir();
    localFiles = null;
    await loadLocalFiles();
  };

  window.rescanLocal = async () => {
    await fetch("/api/local_rescan", { method: "POST" }).catch(() => null);
    localFiles = null;
    await loadLocalFiles();
  };

  async function loadDataRoot() {
    const card = document.getElementById("data-root-card");
    if (!card) return;
    try {
      const res = await fetch("/api/data_root");
      const info = await res.json();
      document.getElementById("data-root").value = info.path || "";
      document.getElementById("data-root-note").textContent = info.note || "";
      // Where the fallback video goes. It has no other home in the UI, and a
      // missing file is a black screen with nothing to explain it.
      document.getElementById("fallback-path").value = info.fallback_video || "";
      document.getElementById("fallback-note").textContent = info.fallback_exists
        ? "代替映像あり。曲に映像が割り当てられていないときに再生します。"
        : "代替映像がありません。上のパスに動画ファイルを置くと、割り当てのない曲で再生します（無い場合は黒画面になります）。";
      // Only the portable build can move the folder; the path itself is worth
      // showing either way.
      document.getElementById("data-root-card").querySelector("button").hidden = !info.changeable;
    } catch (e) { /* ignore */ }
  }

  window.chooseDataRoot = async () => {
    const res = await fetch("/api/data_root/browse", { method: "POST" }).catch(() => null);
    if (!res || !res.ok) {
      const detail = res ? (await res.json().catch(() => ({}))).detail : null;
      alert(detail || "フォルダ選択画面を開けませんでした");
      return;
    }
    const result = await res.json();
    if (result.cancelled) return;
    await loadDataRoot();
    // The running process still reads the old folder; only a restart picks up
    // the new one. Saying so is the whole point of the message.
    alert(
      `データ保存先を次のフォルダに変更しました。\n${result.path}\n\n` +
      `${result.copied}件のファイルをコピーしました。\n` +
      `BLITZ PULSE を再起動すると新しいフォルダを使い始めます。`
    );
  };

  window.onCrossfadeInput = () => {
    const v = document.getElementById("crossfade").value;
    document.getElementById("crossfade-val").textContent = `${v}ms`;
  };

  window.setCrossfade = async () => {
    const ms = Number(document.getElementById("crossfade").value);
    await fetch("/api/crossfade", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ms }),
    }).catch(() => null);
  };

  async function loadCrossfade() {
    try {
      const res = await fetch("/api/config");
      const cfg = await res.json();
      const auto = document.getElementById("yt-auto");
      const note = document.getElementById("yt-auto-note");
      const nico = document.getElementById("nico-auto");
      nico.checked = cfg.niconico_enabled;
      nico.disabled = false;
      nico.onchange = async () => {
        nico.disabled = true;
        try {
          const res = await fetch("/api/niconico/auto", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ enabled: nico.checked })
          });
          if (!res.ok) throw new Error();
          if (!(await res.json()).persisted) alert("設定は今回の起動中のみ有効です。");
        } catch { nico.checked = !nico.checked; alert("設定の変更に失敗しました。"); }
        finally { nico.disabled = false; }
      };
      auto.checked = cfg.auto_search_enabled;
      const update = () => {
        auto.disabled = !cfg.auto_search_available && !auto.checked;
        note.textContent = !cfg.auto_search_available ? "APIキー未設定またはYouTube連携が無効です。"
          : auto.checked ? "オン · 未登録曲の候補を最大20件表示" : "YouTube自動検索オフ";
      };
      update();
      auto.onchange = async () => {
        const enabled = auto.checked;
        auto.disabled = true;
        try {
          const response = await fetch("/api/youtube/auto", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ enabled })
          });
          const data = await response.json();
          if (!response.ok) throw new Error(data.detail);
          update();
          if (!data.persisted) note.textContent += "（今回の起動中のみ）";
        } catch (error) {
          auto.checked = !enabled;
          update();
          note.textContent = error.message || "設定を変更できませんでした。";
        }
      };
      if (typeof cfg.crossfade_ms === "number") {
        document.getElementById("crossfade").value = cfg.crossfade_ms;
        document.getElementById("crossfade-val").textContent = `${cfg.crossfade_ms}ms`;
      }
    } catch (e) { /* ignore */ }
  }

  window.deleteMapping = async (key) => {
    await fetch("/api/mapping/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key }),
    }).catch(() => null);
    loadMappings();
  };

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }
  function escapeAttr(s) { return escapeHtml(s); }

  function render(state) {
    lastState = state;
    showRecognitionCompleteOnce(state);
    document.getElementById("artist").textContent = state.track ? state.track.artist : "-";
    document.getElementById("title").textContent = state.track ? state.track.title : "-";

    const kindEl = document.getElementById("source-kind");
    const labelEl = document.getElementById("current-label");
    if (state.source) {
      kindEl.innerHTML = `<span class="badge ${state.source.kind}">${state.source.kind}</span>`;
      labelEl.textContent = state.source.label + (state.source.channel_name ? ` (${state.source.channel_name})` : "");
    } else {
      kindEl.textContent = "-";
      labelEl.textContent = "-";
    }

    document.getElementById("api-status").innerHTML = state.youtube_api_configured
      ? (state.last_youtube_error ? `<span class="badge err">ERROR</span> ${escapeHtml(state.last_youtube_error)}` : `<span class="badge ok">OK</span>`)
      : `<span class="badge err">未設定</span>`;

    document.getElementById("cache-status").textContent = state.last_cache_result || "-";

    const linkEl = document.getElementById("link-status");
    if (state.link_connected) {
      const age = state.link_last_packet_ms != null ? ` (${Math.round(state.link_last_packet_ms)}ms ago)` : "";
      const connection = state.connection_state || "CONNECTED";
      const provider = state.provider ? ` · ${escapeHtml(state.provider)}` : "";
      const badge = connection === "DEGRADED" ? "err" : "ok";
      linkEl.innerHTML = `<span class="badge ${badge}">${escapeHtml(connection)}</span>${provider}${age}`;
    } else {
      linkEl.innerHTML = `<span class="badge err">DISCONNECTED</span> fallback検出で動作中`;
    }
    document.getElementById("switch-latency").textContent =
      state.last_switch_latency_ms != null ? `${state.last_switch_latency_ms}ms` : "-";

    // A loaded track that has no deck yet. Its video is already being prepared,
    // and MASTER on a deck holding nothing is what claims it — worth showing,
    // rather than the track looking like it went nowhere.
    const preparedPanel = document.getElementById("prepared");
    if (preparedPanel) {
      const prepared = state.prepared_track;
      preparedPanel.hidden = !prepared || (state.unassigned_tracks || []).some(
        t => t.artist === prepared.artist && t.title === prepared.title);
      if (prepared) {
        document.getElementById("prepared-track").textContent =
          `${prepared.artist || "-"} - ${prepared.title || "-"}`;
        // Nothing is going to claim this one on its own: the decks are visible
        // and none of them moved for it, which is also what previewing a track
        // in the browser looks like. Ask instead of guessing — one click beats
        // loading the track a second time to produce a position jump.
        const placeable = prepared.claimable === false;
        document.getElementById("prepared-place").hidden = false;
        document.getElementById("prepared-note").textContent = placeable
          ? "ロードは検出済みですが、どのDeckか判定できませんでした。Deckを選ぶかもう一度ロードしてください。"
          : "ロードは検出済みです。MASTERになったDeckへ紐づきます。";
      }
    }

    // Deck link takes about half a minute to find the decks. Saying so beats
    // showing empty decks and controls that quietly do nothing, and it clears
    // itself the moment discovery finishes — no refresh.
    const discovering = !!state.deck_link_expected && !state.deck_link_ready;
    const banner = document.getElementById("deck-discovering");
    if (banner) {
      banner.hidden = !discovering;
      if (discovering) {
        if (deckSearchStartedAt === null) deckSearchStartedAt = Date.now();
        const seconds = Math.round((Date.now() - deckSearchStartedAt) / 1000);
        document.getElementById("deck-discovering-elapsed").textContent = `(${seconds}秒)`;
        const title = document.getElementById("deck-discovering-title");
        const help = document.getElementById("deck-discovering-help");
        const required = Number(state.deck_link_required_count || 2);
        const detected = Math.min(Number(state.deck_link_detected_count || 0), required);
        if (state.provider === "direct_memory") {
          if (title) title.textContent = `Deckを初期認識しています（${detected}/${required}）`;
          if (help) help.textContent = "rekordboxでDeck 1とDeck 2を順番にMASTERへ切り替えてください。認識されないDeckは短くPLAYしてください。";
        } else {
          if (title) title.textContent = "rekordboxのDeckを確認しています";
          if (help) help.textContent = "最初の探索には30秒ほどかかる場合があります。";
        }
      } else {
        deckSearchStartedAt = null;
      }
    }
    renderUnassigned(state);
    const decks = state.decks || {};
    updateDeckSelectors(state);
    for (const n of ["1", "2"]) {
      const key = deckSlots[n];
      const d = decks[key];
      const trackEl = document.getElementById(`deck${n}-track`);
      const videoEl = document.getElementById(`deck${n}-video`);
      if (d && (d.artist || d.title)) {
        const flags = `${d.playing ? " · PLAYING" : ""}${d.tempo_master ? " · MASTER" : ""}`;
        trackEl.textContent = `${d.artist} - ${d.title}${flags}`;
        if (d.ready) {
          videoEl.className = "deck-video is-ready";
          videoEl.textContent = `準備完了 · ${d.source_kind} · ${d.source_label || ""}`;
        } else {
          videoEl.className = "deck-video is-loading";
          videoEl.textContent = "映像準備中…";
        }
      } else {
        trackEl.textContent = d && d.tempo_master ? "- · MASTER（曲名待ち）" : "-";
        videoEl.className = "deck-video";
        videoEl.textContent = d && d.tempo_master
          ? "MASTERは認識済み・曲名の検出待ち"
          : "曲がロードされていません";
      }
      const show = document.getElementById(`deck${n}-show`);
      show.disabled = !d?.ready || !d.source_kind || d.source_kind === "fallback";
      show.onclick = async () => {
        const res = await fetch(`/api/decks/show/${key}`, {
          method: "POST", headers: {"Content-Type":"application/json"},
          body: JSON.stringify({artist:d.artist, title:d.title})
        }).catch(() => null);
        if (!res?.ok) alert("出力できません。曲名と映像の準備状態を確認してください。");
      };
      if (d?.ready && d.source_kind === "fallback") videoEl.textContent = "映像未設定 · 待機映像";
      renderDeckCandidates(n, d);
    }

    recentTracks = state.recent_tracks || [];
    document.getElementById("xfader-text-left").textContent = recentTracks[1]
      ? `${recentTracks[1].artist} - ${recentTracks[1].title}` : "-";
    document.getElementById("xfader-text-right").textContent = recentTracks[0]
      ? `${recentTracks[0].artist} - ${recentTracks[0].title}` : "-";
    updateXfaderActive();

  }

  function connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.onmessage = (evt) => {
      const msg = JSON.parse(evt.data);
      if (msg.type === "state") render(msg);
    };
    ws.onclose = () => setTimeout(connect, 2000);
    ws.onerror = () => ws.close();
  }

  function updateMixUrl() {
    const pair = deckSlots["1"] + "," + deckSlots["2"];
    const url = document.getElementById("mix-url");
    const swapped = !!lastState?.flx4_swapped;
    const order = swapped ? ["2","1"] : ["1","2"];
    document.getElementById("flx4-order").textContent =
      `通常URL · 左＝内部Deck ${order[0]} / 右＝内部Deck ${order[1]}`;
    const fixed = pair !== "1,2";
    const next = location.origin + "/output?mix=flx4" + (fixed ? "&decks=" + pair : "");
    if (url.value !== next) url.value = next;
    document.querySelector('label[for="flx4-left"]').textContent = "左 · Deck " + (fixed ? deckSlots["1"] : order[0]);
    document.querySelector('label[for="flx4-right"]').textContent = "右 · Deck " + (fixed ? deckSlots["2"] : order[1]);
  }

  function initFaders() {
    document.getElementById("flx4-swap").onclick = async () => {
      if (!lastState) return;
      const response = await fetch("/api/flx4/order", {
        method: "POST", headers: {"Content-Type":"application/json"},
        body: JSON.stringify({swapped: !lastState.flx4_swapped})
      }).catch(() => null);
      if (!response?.ok) alert("FLX4の左右を変更できませんでした。");
    };
    const url = document.getElementById("mix-url");
    updateMixUrl();
    const copy = document.getElementById("mix-copy");
    copy.onclick = async () => {
      url.select();
      try {
        await navigator.clipboard.writeText(url.value);
        copy.textContent = "コピー済み";
      } catch { copy.textContent = "Ctrl+C"; }
      setTimeout(() => { copy.textContent = "コピー"; }, 2000);
    };
    let disconnect;
    const monitor = document.getElementById("flx4-monitor");
    monitor.addEventListener("toggle", () => {
      if (disconnect) disconnect();
      disconnect = null;
      if (!monitor.open) return;
      disconnect = watchFaders(msg => {
        document.getElementById("flx4-status").textContent = msg.status === "busy"
          ? "MIDI入力を開けません。再接続中です。" : msg.status !== "connected"
          ? "DDJ-FLX4を接続してください。" : msg.levels.includes(null)
          ? "左右の縦フェーダーを一度ずつ動かしてください。" : "MIDI入力を受信中";
        ["left", "right"].forEach((side, i) => {
          const id = "flx4-" + side;
          const value = msg.levels[i];
          document.getElementById(id).value = value ?? 0;
          document.getElementById(id + "-val").textContent = value == null ? "—" : Math.round(value * 100 / 127) + "%";
        });
      });
    });
  }

  async function init() {
    initFaders();
    initCollapsibles();
    initAdminMenu();
    initXfader();
    await loadLocalFiles();
    loadMappings();
    loadLocalDir();
    loadDataRoot();
    loadCrossfade();
    try {
      const res = await fetch("/api/state");
      render(await res.json());
    } catch (e) { /* ignore */ }
    connect();
    // Keep the searchable local-video list current. The matching index also
    // refreshes itself when a track is resolved, so this is UI synchronisation,
    // not the only discovery path.
    setInterval(loadLocalFiles, 5000);
    // Only the elapsed seconds on the discovery banner. A full re-render every
    // second would rebuild the candidate lists under the pointer.
    setInterval(() => {
      if (deckSearchStartedAt === null) return;
      const el = document.getElementById("deck-discovering-elapsed");
      if (el) el.textContent = `(${Math.round((Date.now() - deckSearchStartedAt) / 1000)}秒)`;
    }, 1000);
  }

  init();
})();
