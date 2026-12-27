(function () {
  const { $, api, boot, day, esc, fav, go, all, ico, num, site, toast } = K,
    el = $("pa"),
    BASE = site ? `s/${encodeURIComponent(site)}/alerts/new/` : "alerts/new/",
    TAG = { critical: ["Critical", "crit"], important: ["Important", "p"], links: ["Broken link", "o"], minor: ["Minor", "o"] },
    line = (v, id) =>
      `<a class="nl"${id ? ` data-id="${id}"` : ""} href="${esc(v.href)}" title="${esc([v.text, v.note].filter(Boolean).join(", "))}"><span><span class="lb ${
        TAG[v.tag][1]
      }">${TAG[v.tag][0]}</span></span><span class="tx"><span class="t">${esc(v.text)}</span>${
        v.note ? `<span class="muted t">${esc(v.note)}</span>` : ""
      }</span></a>`;
  if (!el || !boot.new) return;
  let R = null;

  const mark = (body) => api(BASE, { body });
  function draw(r) {
    R = r;
    K.unread(r.total);
    el.hidden = !r.total;
    if (!r.total) return;
    el.innerHTML = `<div class="ch"><h3>Page changes</h3><span class="muted">${num(r.total)} new</span><span class="sp"></span><button class="lk" type="button" id="paa">Mark all as read</button><a class="lk" href="${
      site ? go("alerts/") : all("alerts/")
    }">See all</a></div>${r.items
      .map((e) => {
        const open = go(`alerts/?alert=${e.id}`, e.domain),
          top = e.top.length ? e.top : [{ tag: e.counts.critical ? "critical" : "important", text: e.title, note: "", href: open }],
          // the others stay to read
          only = top.length === 1 && !e.more;
        return `<div class="na${site ? "" : " s"}">${
          site ? "" : `<span class="do">${fav(e.domain)}<span class="t">${esc(K.nm(e.domain))}</span></span>`
        }<div class="nls">${top.map((v) => line(v, only && e.id)).join("")}${
          e.more ? `<a class="nl mr" href="${esc(open)}"><span></span><span class="tx">+${num(e.more)} more</span></a>` : ""
        }</div><span class="w">${day(e.at.slice(0, 10))}</span><button class="ib" type="button" data-x="${e.id}" aria-label="Mark as read: ${esc(
          top[0].text,
        )}" data-tip="Mark as read">${ico("close")}</button></div>`;
      })
      .join("")}`;
    const press = (b, body) =>
      (b.onclick = async () => {
        b.disabled = true;
        K.hideTip();
        try {
          draw(await mark(body));
          const next = el.querySelector("[data-x]");
          if (next) next.focus({ preventScroll: true });
        } catch (x) {
          b.disabled = false;
          toast(x.message, 1);
        }
      });
    press($("paa"), { upto: r.last });
    el.querySelectorAll("[data-x]").forEach((b) => press(b, { id: +b.dataset.x }));
    el.querySelectorAll("[data-id]").forEach(
      (a) =>
        (a.onclick = (ev) => {
          const read = mark({ id: +a.dataset.id }).catch(() => null);
          if (ev.metaKey || ev.ctrlKey || ev.shiftKey) return read.then((x) => x && draw(x));
          // saved before leaving
          ev.preventDefault();
          read.then(() => (location.href = a.href));
        }),
    );
  }
  const load = () =>
    api(BASE)
      .then(draw)
      .catch(() => (el.hidden = !R));
  K.hold(["pa"], Math.min(boot.new, 3));
  load();
  // back from the change
  addEventListener("pageshow", (e) => e.persisted && load());
})();
