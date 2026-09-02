(function () {
  "use strict";

  const escapeHtml = (value) => String(value == null ? "" : value).replace(
    /[&<>"']/g,
    (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]
  );
  const ms = (value) => value == null ? "-" : `${Math.round(value * 10) / 10} ms`;

  function renderStatus(status) {
    const connection = document.getElementById("connection");
    connection.textContent = status.connection_state || "DISCONNECTED";
    connection.className = `value ${status.connection_state || "DISCONNECTED"}`;
    document.getElementById("provider").textContent = status.provider || "-";
    document.getElementById("version").textContent = status.rekordbox_version || "-";
    document.getElementById("latency").textContent = ms(status.latency_ms);
    document.getElementById("detection").textContent = ms(status.detection_latency_ms);
    document.getElementById("master-latency").textContent = ms(status.master_switch_latency_ms);
    document.getElementById("last-event").textContent = status.last_event ? JSON.stringify(status.last_event, null, 2) : "-";
    const compatibility = status.compatibility || {};
    const panel = document.getElementById("compat");
    panel.className = `compat ${compatibility.ready ? "ready" : "waiting"}`;
    document.getElementById("compat-message").textContent = compatibility.message || "互換性情報はありません。";
  }

  // A load whose deck could not be worked out. Its video is prepared anyway,
  // and pressing MASTER on a deck holding nothing is what claims it — so it is
  // worth seeing, rather than the track appearing to have gone nowhere.
  function renderDiscovering(payload) {
    const panel = document.getElementById("discovering");
    panel.hidden = !(payload.deck_link_expected && !payload.deck_link_ready);
  }

  function renderPrepared(payload) {
    const panel = document.getElementById("prepared");
    const prepared = payload.prepared_track;
    panel.hidden = !prepared;
    if (prepared) {
      document.getElementById("prepared-track").textContent =
        `${prepared.artist || "-"} - ${prepared.title || "-"}`;
    }
  }

  function renderDecks(payload) {
    const decks = payload.decks || {};
    document.getElementById("decks").innerHTML = Object.keys(decks).sort((a, b) => Number(a) - Number(b)).map((number) => {
      const deck = decks[number];
      const master = !!deck.tempo_master;
      return `<article class="deck ${master ? "master" : ""}">
        <h2>DECK ${escapeHtml(number)}</h2>
        <div class="artist">${escapeHtml(deck.artist || "-")}</div>
        <div class="title">${escapeHtml(deck.title || "-")}</div>
        <div class="flags">
          <span class="flag ${deck.playing ? "on" : ""}">${escapeHtml(deck.play_state || "UNKNOWN")}</span>
          ${master ? '<span class="flag master">TEMPO MASTER</span>' : ""}
          <span class="flag">${deck.position == null ? "-" : `${deck.position.toFixed(3)} s`}</span>
        </div>
      </article>`;
    }).join("");
  }

  async function refresh() {
    try {
      const [statusResponse, decksResponse] = await Promise.all([fetch("/api/status"), fetch("/api/decks")]);
      renderStatus(await statusResponse.json());
      const decks = await decksResponse.json();
      renderDiscovering(decks);
      renderPrepared(decks);
      renderDecks(decks);
    } catch (error) { /* reconnect loop will retry */ }
  }

  function connect() {
    const protocol = location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(`${protocol}://${location.host}/events`);
    socket.onmessage = () => refresh();
    socket.onclose = () => setTimeout(connect, 1000);
    socket.onerror = () => socket.close();
  }

  refresh();
  setInterval(refresh, 1000);
  connect();
})();
