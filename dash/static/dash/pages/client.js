// pages a client opens
(function () {
  // offline words without our name
  const ask = window.fetch;
  window.fetch = (...a) =>
    ask(...a).catch((e) => {
      if (e.name === "AbortError") throw e;
      return new Response('{"ok":false,"error":{"message":"Could not load this. Check your connection."}}', { status: 503 });
    });
  const DATES = ["range", "start", "end", "cmp", "cstart", "cend"];
  // files hold what is on screen
  K.files = () =>
    document.querySelectorAll("[data-file]").forEach((a) => {
      const q = new URLSearchParams(location.search);
      q.delete("embed");
      const s = q.toString();
      a.href = a.pathname + (s ? `?${s}` : "");
    });
  K.keepDates = (a) => {
    if (!a) return;
    const q = new URLSearchParams();
    DATES.forEach((k) => K.qs.get(k) && q.set(k, K.qs.get(k)));
    if (K.boot.embed) q.set("embed", 1);
    const s = q.toString();
    a.href = a.pathname + (s ? `?${s}` : "");
  };
})();
