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

  function isEditingForm() {
    const el = document.activeElement;
    if (!el) return false;
    const tag = (el.tagName || "").toUpperCase();
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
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

    const autoReloadEl = document.querySelector("[data-auto-reload]");
    if (autoReloadEl) {
      const ms = parseInt(autoReloadEl.getAttribute("data-auto-reload") || "5000", 10);
      if (ms > 0) {
        window.setInterval(function () {
          if (!document.hidden && !isEditingForm()) {
            window.location.reload();
          }
        }, ms);
      }
    }

    document.querySelectorAll("[data-fill-target]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const target = document.querySelector(btn.getAttribute("data-fill-target"));
        if (target) {
          target.value = btn.getAttribute("data-fill-value") || btn.textContent.trim();
          target.focus();
        }
      });
    });

    document.querySelectorAll("[data-copy-from]").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const src = document.querySelector(btn.getAttribute("data-copy-from"));
        if (!src) return;
        try {
          await navigator.clipboard.writeText(src.value);
          const original = btn.textContent;
          btn.textContent = "Copiado!";
          window.setTimeout(function () { btn.textContent = original; }, 2000);
        } catch (_err) {
          // Fallback silencioso
        }
      });
    });

    document.querySelectorAll("[data-copy-pub]").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const title = (document.querySelector("[name='titulo_publicacao']") || {}).value || "";
        const desc = (document.querySelector("[name='descricao_publicacao']") || {}).value || "";
        const tags = (document.querySelector("[name='hashtags_publicacao']") || {}).value || "";
        const texto = [title.trim(), desc.trim(), tags.trim()].filter(Boolean).join("\n\n");
        try {
          await navigator.clipboard.writeText(texto);
          const original = btn.textContent;
          btn.textContent = "Copiado!";
          window.setTimeout(function () {
            btn.textContent = original;
          }, 2000);
        } catch (_err) {
          // Fallback silencioso
        }
      });
    });
  });
})();
