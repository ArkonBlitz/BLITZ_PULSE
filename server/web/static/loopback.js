// Chromium tests: Niconico's external player loads but fails to start on
// 127.0.0.1. Use the local hostname consistently for both preview and Output.
(() => {
  const url = new URL(location.href);
  if (url.protocol !== "http:" && url.protocol !== "https:") return;
  const isAdmin = url.pathname === "/admin";
  if (url.hostname === "127.0.0.1") {
    url.hostname = "localhost";
    // Browser storage is per origin. Transfer only the two deck preferences.
    if (isAdmin && !url.hash) {
      try {
        const slots = [1, 2].map(i => localStorage.getItem("blitzpulse.deckSlot" + i) || "0").join("");
        if (/^[0-4]{2}$/.test(slots) && slots !== "00") url.hash = "deckSlots=" + slots;
      } catch {}
    }
    location.replace(url.href);
    return;
  }
  if (url.hostname !== "localhost" || !isAdmin) return;
  const slots = url.hash.match(/^#deckSlots=([0-4])([0-4])$/);
  if (!slots) return;
  try {
    for (const i of [1, 2]) {
      const key = "blitzpulse.deckSlot" + i;
      if (slots[i] !== "0" && !localStorage.getItem(key)) localStorage.setItem(key, slots[i]);
    }
  } catch {}
  url.hash = "";
  history.replaceState(null, "", url.href);
})();
