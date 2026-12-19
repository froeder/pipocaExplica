(function () {
  async function refreshPartial(el) {
    const url = el.getAttribute("data-partial-url");
    if (!url) return;
    try {
      const resp = await fetch(url, { credentials: "same-origin" });
      if (resp.ok) {
        el.innerHTML = await resp.text();
      }
    } catch (_err) {
      // Silencioso para não poluir o console em redes móveis
    }
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("[data-partial-url]").forEach(function (el) {
      refreshPartial(el);
      const interval = parseInt(el.getAttribute("data-poll-ms") || "30000", 10);
      if (interval > 0) {
        window.setInterval(function () {
          refreshPartial(el);
        }, interval);
      }
    });
  });
})();
