(function () {
  const { $, all, api, boot, esc, fav, go, hideTip, nm, on, site, toast } = K;

  // links keep the chosen dates
  const links = [...document.querySelectorAll("a[data-keep]")].map((a) => [a, a.getAttribute("href")]);
  const root = `${boot.base}${site}/`;
  const keep = () => links.forEach(([a, h]) => (a.href = go(h.slice(root.length))));
  if (site) {
    keep();
    on(keep);
  }

  // phones: More opens the other pages
  const dock = $("dock"),
    rest = document.querySelector(".bn.more");
  const slide = (open) => {
    dock.classList.toggle("open", open);
    rest.setAttribute("aria-expanded", open);
    rest.lastElementChild.textContent = open ? "Close" : "More";
    if (open) K.opened(dock, () => slide(false));
  };
  if (rest) {
    rest.onclick = () => slide(!dock.classList.contains("open"));
    document.addEventListener("click", (e) => {
      if (dock.classList.contains("open") && !e.target.closest("#dock")) slide(false);
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && dock.classList.contains("open")) {
        slide(false);
        rest.focus();
      }
    });
    addEventListener("pagehide", () => dock.classList.remove("open"));
  }

  // unread alerts in both menus
  const unread = (n) => {
    boot.new = n;
    document.querySelectorAll(".unread").forEach((b) => {
      b.hidden = !n;
      b.firstElementChild.textContent = n > 99 ? "99+" : n;
    });
  };

  const root0 = document.documentElement;
  document.querySelectorAll("[data-side]").forEach((b) => {
    b.onclick = () => {
      const off = root0.classList.toggle("noside");
      try {
        localStorage.setItem("rbd-menu", off ? "off" : "on");
      } catch (e) {}
      hideTip();
      document.querySelector(`${off ? "#dock" : "#side"} [data-side]`).focus({ preventScroll: true });
      // charts measure their width
      dispatchEvent(new Event("resize"));
    };
  });

  // the back arrow returns where you were
  const mine = site ? "rbd-page" : "rbd-list",
    read = (k) => {
      try {
        const r = JSON.parse(sessionStorage.getItem(k));
        return r && r.site === (k === "rbd-page" ? site : "") && r.u.startsWith(boot.base) ? r : null;
      } catch (e) {
        return null;
      }
    };
  addEventListener("pagehide", () => {
    if (["keyword", "setup", "account"].includes(boot.page)) return;
    try {
      sessionStorage.setItem(mine, JSON.stringify({ u: location.pathname + location.search, l: boot.title, site }));
    } catch (e) {}
  });
  const up = $("goback"),
    list = up && "last" in up.dataset && read("rbd-list"),
    from = boot.page === "keyword" ? read("rbd-page") : null;
  if (list) {
    up.href = list.u;
    up.dataset.tip = `Back to ${list.l}`;
    up.setAttribute("aria-label", up.dataset.tip);
  }
  if (from) {
    $("bk").href = from.u;
    $("bk").lastChild.textContent = from.l;
  }
  const now = document.querySelector(".tabs [aria-current]");
  if (now) now.parentNode.scrollLeft = now.previousElementSibling ? now.offsetLeft - now.parentNode.offsetLeft - 60 : 0;
  const here = document.querySelector(".side nav [aria-current]");
  if (here) here.parentNode.scrollTop = here.offsetTop + here.offsetHeight + 40 - here.parentNode.clientHeight;

  if ($("bar") && !$("bar").children.length)
    $("bar").innerHTML = [132, 164, 88]
      .map((w) => `<span class="sk" style="width:${w}px;height:34px"></span>`)
      .join("");

  let asked;
  const sites = () => {
    asked = asked || api("sites/").then((r) => r.sites);
    asked.catch(() => (asked = null));
    return asked;
  };
  const pick = $("pick"),
    find = $("pq");
  const row = (s) =>
    `<a href="${esc(go(boot.path, s.domain))}"${s.domain === site ? ' aria-current="page"' : ""}>${fav(s.domain)}` +
    `<span class="t">${esc(nm(s.domain, s.name))}</span><span class="muted">${s.team ? esc(s.team) : s.has_data ? "" : "No data yet"}</span></a>`;
  async function paint() {
    const top = `<a href="${all("sites/")}"${site ? "" : ' aria-current="page"'}><span class="fav">${K.ico("sites")}</span><span class="t">Dashboard</span></a><hr>`;
    if (!asked) $("pl").innerHTML = top;
    try {
      const rows = await sites(),
        q = find.value.trim().toLowerCase(),
        hit = rows.filter((s) => s.domain.includes(q) || s.name.toLowerCase().includes(q));
      $("pl").innerHTML = top + (hit.slice(0, 200).map(row).join("") || '<div class="none">No sites</div>');
    } catch (e) {
      toast(e.message, 1);
    }
  }
  pick.addEventListener("pointerenter", () => sites().catch(() => {}), { once: true });
  pick.ontoggle = () => {
    if (!pick.open) return;
    hideTip();
    find.value = "";
    find.focus();
    paint();
  };
  find.oninput = paint;
  find.onkeydown = (e) => {
    const a = e.key === "Enter" && $("pl").querySelector("hr ~ a");
    if (a) a.click();
  };
  pick.addEventListener("keydown", (e) => {
    const L = [find, ...$("pl").querySelectorAll("a")],
      i = L.indexOf(document.activeElement);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      L[(i + (e.key === "ArrowDown" ? 1 : L.length - 1)) % L.length].focus();
    }
    if (e.key === "Escape") pick.querySelector("summary").focus();
  });

  // "Data to 22 Nov", new data comes by itself
  const LATE = { google: "Google's numbers come about 2 days late", bing: "Bing updates once a week", ga4: "Analytics can take 2 days" },
    ago = (t) => {
      const m = Math.max(1, Math.round((Date.now() - new Date(t)) / 6e4));
      return m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `on ${K.day(t.slice(0, 10))}`;
    },
    busy = () => document.querySelector("dialog[open], details.dd[open], .lst") || document.activeElement.matches("input, textarea, select");
  async function fresh(source) {
    const src = source || K.source;
    let box = $("fresh"),
      // percent of a first import
      first = null,
      host = document.querySelector(".ttl");
    if (!host) {
      host = document.createElement("div");
      host.className = "ttl";
      ($("bar") || $("crumb")).after(host);
    }
    if (!box) {
      box = document.createElement("div");
      box.id = "fresh";
      box.innerHTML = "&nbsp;";
      host.append(box);
    }
    const draw = (r) => {
      if (r.pct != null) first = r.pct;
      loading = r.pct == null ? null : { src, pct: r.pct };
      document.querySelectorAll("[data-load]").forEach((x) => (x.textContent = loading ? `${r.pct}%` : ""));
      const last =
        r.through && `Data to ${K.day(r.through, r.through.slice(0, 4) !== String(new Date().getFullYear()))}`;
      box.innerHTML = r.running
        ? `<span class="wait" role="status">${K.ico("refresh")}${r.pct == null ? "Getting new data" : `Getting data, ${r.pct}%`}</span>`
        : `<span${last && r.checked ? ` tabindex="0" data-tip="${esc(`Checked ${ago(r.checked)}|${LATE[src]}`)}"` : ""}>${last || "No data yet"}${r.failed ? ". The last sync did not finish" : ""}</span>${
            r.connected !== false && (r.failed || !last) ? `<button class="lk" type="button">${r.failed ? "Try again" : "Get data"}</button>` : ""
          }`;
      const b = box.querySelector("button");
      if (b) b.onclick = () => ((b.disabled = true), start(r).catch((e) => (toast(e.message, 1), (b.disabled = false))));
    };
    const get = () => K.sapi("fresh/", { source: src }, { state: false });
    const start = async (r) => {
      draw(await K.sapi("fresh/", {}, { body: { source: src }, state: false }));
      watch(r.through);
    };
    const watch = async (before) => {
      for (let i = 0; i < 240; i++) {
        await new Promise((ok) => setTimeout(ok, 3000));
        const r = await get().catch(() => null);
        if (!r) continue;
        // other sites of this import may still run
        const on = first == null ? r.running : r.pct != null;
        if (on) draw(r);
        if (on && (before || !r.through)) continue;
        if (!on) draw({ ...r, running: false });
        if (r.through === before && first == null) return;
        // never under someone's hands
        while (busy()) await new Promise((ok) => setTimeout(ok, 1000));
        if (r.through) toast(on ? `First data to ${K.day(r.through)}` : `New data to ${K.day(r.through)}`);
        K.set({});
        if (!on) return;
        before = r.through;
      }
    };
    try {
      const r = await get();
      draw(r);
      if (r.running) watch(r.through);
      else if (r.due) start(r).catch(() => {});
    } catch (e) {
      box.remove();
    }
  }

  // one page for "nothing here yet"
  const NAMES = { google: "Google", bing: "Bing", ga4: "Analytics" };
  let loading = null;
  K.connect = (src) => `<a class="pill" href="${esc(go("settings/data/"))}">Connect ${NAMES[src]}</a>`;
  function nodata(src, connected) {
    if (connected && loading && loading.src === src)
      return K.empty(`Getting ${NAMES[src]} data, <span data-load>${loading.pct}%</span>`, "<span>This page fills in by itself</span>");
    const other = src === "google" ? "bing" : "google";
    K.sapi("fresh/", { source: other }, { state: false })
      .then((r) => {
        const x = document.querySelector("[data-other]");
        if (x && r.through) x.innerHTML = `<a class="lk" href="${esc(go(`${other}/`))}">See ${NAMES[other]}</a>`;
      })
      .catch(() => {});
    return K.empty(
      connected ? `No ${NAMES[src]} data for this site yet` : `${NAMES[src]} is not connected for this site`,
      `${
        connected
          ? '<button class="pill" type="button" data-get>Get data</button>'
          : K.connect(src)
      }<span data-other></span>`,
    );
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-get]"),
      go1 = b && $("fresh") && $("fresh").querySelector("button");
    if (!b) return;
    if (go1) go1.click();
    b.outerHTML = '<span class="muted">Getting data. This page fills in by itself</span>';
  });

  // first import of every site, on top of the page
  const SRC = { gsc: "Google", bing: "Bing", ga4: "Analytics" },
    LOADS = /waiting|running/,
    meter = (pct, on, name) =>
      `<span class="pg${on ? " on" : ""}" role="progressbar" aria-label="${esc(name)}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}"><i style="width:${pct}%"></i></span>`,
    parts = (s) =>
      Object.keys(SRC)
        .flatMap((k) => s.sources.filter((x) => x.source === k))
        .map((x) => {
          const end = x.state === "done";
          return `<span class="lb${end ? " p" : ""}">${end ? K.ico("check") : ""}${SRC[x.source]}${end ? "" : ` ${x.pct}%`}</span>`;
        })
        .join("");
  let turn = 0;
  async function importing(each) {
    clearTimeout(turn);
    const el = $("imp"),
      r = el && (await K.api("setup/status/").catch(() => null));
    if (!r) return;
    const mine = r.sites.filter((s) => s.now),
      left = mine.filter((s) => LOADS.test(s.state)),
      ready = mine.filter((s) => s.through).length,
      done = mine.filter((s) => s.state === "done").length,
      now = `${ready}|${done}`,
      was = el.dataset.now;
    el.hidden = !left.length;
    el.dataset.now = left.length ? now : "";
    if (left.length) {
      el.innerHTML = `<div class="big"><strong>${r.pct}%</strong><span class="muted">Getting data, ${done} of ${mine.length} ${mine.length === 1 ? "site" : "sites"} done. You can close this page.</span></div>${meter(r.pct, 1, "Getting data").replace('"pg', '"pg w')}${left.slice(0, 10)
        .map(
          (s) =>
            `<div class="sy"><span class="cell">${fav(s.domain)}<span class="t">${esc(nm(s.domain, s.name))}</span></span><span class="so">${parts(s)}</span>${meter(s.pct, s.state === "running", s.domain)}<b class="n">${s.state === "waiting" && !s.pct ? "Next" : `${s.pct}%`}</b></div>`,
        )
        .join("")}${left.length > 10 ? `<p class="muted">${left.length - 10} more</p>` : ""}`;
      turn = setTimeout(() => importing(each), 4000);
    }
    // true when a site got numbers
    each(r, !!was && was !== now);
  }

  // low menus: scroll them into view
  document.addEventListener(
    "toggle",
    (e) => {
      const p = e.target.open && e.target.matches(".wrap .dd") && e.target.querySelector(":scope > .pop");
      if (!p || getComputedStyle(p).position !== "absolute") return;
      p.style.top = p.style.bottom = "";
      p.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
      const dock = $("dock") ? $("dock").offsetHeight : 0;
      // page ends here: open upwards
      if (p.getBoundingClientRect().bottom > innerHeight - dock + 1) Object.assign(p.style, { top: "auto", bottom: "calc(100% + 6px)" });
    },
    true,
  );

  const said = sessionStorage.getItem("rbd-say");
  sessionStorage.removeItem("rbd-say");
  if (said) boot.messages.unshift({ text: said });
  boot.messages.forEach((m, i) => setTimeout(() => toast(m.text, m.bad), i * 2700));

  Object.assign(K, { sites, fresh, from, nodata, unread, importing, parts });
})();
