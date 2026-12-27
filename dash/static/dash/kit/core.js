(function () {
  const boot = JSON.parse(document.getElementById("boot").textContent),
    I = window.ICONS,
    $ = (i) => document.getElementById(i),
    MON = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
  const esc = (s) =>
    String(s == null ? "" : s).replace(
      /[&<>"']/g,
      (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
    );
  const num = (n) => (n == null ? "-" : Math.round(n).toLocaleString("en-GB")),
    cut = (v, d) => v.toFixed(d);
  const short = (n) =>
    n == null
      ? "-"
      : n >= 1e6
        ? `${cut(n / 1e6, n >= 1e7 ? 1 : 2)}M`
        : n >= 1e5
          ? `${cut(n / 1e3, 0)}K`
          : n >= 1e4
            ? `${cut(n / 1e3, 1)}K`
            : num(n);
  const day = (s, y) => (s ? `${+s.slice(8, 10)} ${MON[+s.slice(5, 7) - 1]}${y ? ` ${s.slice(0, 4)}` : ""}` : "-");
  const path = (u) => {
    try {
      const p = new URL(u);
      return decodeURI(p.pathname) + p.search;
    } catch (e) {
      return u;
    }
  };
  // wide: middle cut, phones: last part
  const mid = (s) => {
    s = s === "/" ? "Home page" : String(s == null ? "" : s);
    if (!/^(\/.|https?:)/.test(s)) return `<span class="t">${esc(s)}</span>`;
    const [p, q] = s.split(/(?=\?)/, 2),
      last = `${
        p
          .replace(/^https?:\/\//, "")
          .split("/")
          .filter(Boolean)
          .pop() || "/"
      }${q || ""}`,
      // whole words at the end
      n = s.length > 24 ? (/[-/_?=][^/]{8,22}\/?$/.exec(s) || [s.slice(-16)])[0].length : 0;
    return `<span class="mid"><span class="t">${esc(s.slice(0, s.length - n))}</span><span>${esc(
      s.slice(s.length - n),
    )}</span></span><span class="t last">${esc(last)}</span>`;
  };
  // whole letters before the dots
  const fit = (boxes) => {
    const pen = document.createElement("canvas").getContext("2d"),
      heads = boxes.flatMap((b) => [...b.querySelectorAll(".mid > .t")]),
      cuts = [];
    heads.forEach((h) => (h.textContent = h._s = h._s || h.textContent));
    heads.forEach((h) => {
      if (!h.clientWidth || h.scrollWidth <= h.clientWidth) return;
      pen.font = getComputedStyle(h).font;
      const r = document.createRange(),
        room = h.getBoundingClientRect().width - pen.measureText("…").width - 1;
      let lo = 0,
        hi = h._s.length;
      while (lo < hi) {
        const k = (lo + hi + 1) >> 1;
        r.setStart(h.firstChild, 0);
        r.setEnd(h.firstChild, k);
        if (r.getBoundingClientRect().width <= room) lo = k;
        else hi = k - 1;
      }
      cuts.push([h, lo]);
    });
    cuts.forEach(([h, k]) => (h.textContent = `${h._s.slice(0, k).replace(/[-/_]+$/, "")}…`));
  };
  const sized = new ResizeObserver((all) => fit(all.map((e) => e.target)));
  new MutationObserver((all) =>
    all.forEach((m) =>
      m.addedNodes.forEach(
        (n) => n.querySelectorAll && n.querySelectorAll(".mid").forEach((x) => sized.observe(x.parentNode)),
      ),
    ),
  ).observe(document.body, { childList: true, subtree: true });
  const ico = (n) => `<span class="i" data-ico="${esc(n)}" aria-hidden="true">${I[n] || ""}</span>`;
  const fav = (d, rival) =>
    `<span class="fav" data-f="${esc((d || "?")[0])}"><img src="${boot.base}${
      rival ? `${esc(boot.site)}/competitors/${+rival}` : esc(d)
    }/favicon/" alt="" loading="lazy"></span>`;
  // profiles show their name
  const P = boot.profiles || {},
    nm = (d, name) => (P[d] ? P[d].name : name && isSocial(d) ? name : d),
    isSocial = (d) => /-profile$/.test(d || ""),
    plat = (p) => `<span class="fav">${ico(I[p] && /^(tiktok|instagram|x|youtube)$/.test(p) ? p : "profile")}</span>`;
  const flag = (r) =>
    `<span class="fl" aria-hidden="true">${
      /^[a-z]{2}$/i.test(r.iso2 || "") ? `<img src="${boot.flags}${r.iso2.toLowerCase()}.svg" alt="">` : ""
    }</span>`;
  const info = (t) =>
    `<span class="q" tabindex="0" role="img" aria-label="${esc(t)}" data-tip="${esc(t)}">${ico("info")}</span>`;
  const pc = (v) => (v == null ? "-" : `${(100 * v).toFixed(100 * v < 10 ? 2 : 1)}%`),
    money = (v) => (v == null ? "-" : v.toLocaleString("en-GB", { maximumFractionDigits: 0 }));
  const M = {
    clicks: { l: "Clicks", i: "clicks", c: "var(--p)", f: num, s: (v) => (v < 1e5 ? num(v) : short(v)), k: "pct" },
    impressions: { l: "Impressions", i: "impressions", c: "var(--ic-violet)", f: num, s: short, k: "pct" },
    ctr: { l: "CTR", i: "ctr", c: "var(--ic-teal)", f: pc, s: pc, k: "pp" },
    position: {
      l: "Position",
      i: "position",
      c: "var(--ic-orange)",
      f: (v) => (v == null ? "-" : v.toFixed(1)),
      s: (v) => (v == null ? "-" : v.toFixed(1)),
      k: "pos",
      flip: true,
    },
    sessions: { l: "Sessions", i: "analytics", c: "var(--p)", f: num, s: short, k: "pct" },
    users: { l: "Users", i: "users", c: "var(--ic-violet)", f: num, s: short, k: "pct" },
    engaged: { l: "Engaged", i: "check", c: "var(--ic-orange)", f: num, s: short, k: "pct" },
    eng_rate: { l: "Engagement", i: "ctr", c: "var(--ic-amber)", f: pc, s: pc, k: "pp" },
    key_events: { l: "Key events", i: "target", c: "var(--ic-iris)", f: num, s: short, k: "pct" },
    revenue: { l: "Revenue", i: "analytics", c: "var(--ic-gold)", f: money, s: money, k: "pct" },
    event_count: { l: "Events", i: "target", c: "var(--p)", f: num, s: short, k: "pct" },
  };
  // purple up, black down, grey same
  function delta(a, b, k) {
    k = (M[k] || {}).k || k || "pct";
    const w = (c, t) => `<span class="dl ${c}">${t}</span>`;
    if (b == null && a == null) return "";
    if (b == null) return w("flat", "new");
    if (a == null) return w("flat", "gone");
    if (k === "pct" && b < 5) return w("flat", b ? `was ${num(b)}` : a ? "new" : "");
    const v = k === "pct" ? (100 * (a - b)) / b : k === "pos" ? b - a : k === "pp" ? 100 * (a - b) : a - b,
      z = Math.abs(v),
      s = v > 0 ? (k === "pct" && z > 999 ? ">" : "+") : "−";
    if (z < (k === "pp" ? 0.005 : 0.05)) return w("flat", k === "pct" ? "0%" : "0");
    return w(
      v > 0 ? "up" : "down",
      k === "pos"
        ? (v > 0 ? "↑ " : "↓ ") + z.toFixed(1)
        : s +
            (k === "pct"
              ? z > 999
                ? "999%"
                : `${z < 10 ? z.toFixed(1) : Math.round(z)}%`
              : k === "pp"
                ? `${z.toFixed(z < 1 ? 2 : 1)} pp`
                : num(z)),
    );
  }

  // state lives in the address bar
  const qs = new URLSearchParams(location.search),
    site = boot.site,
    KEYS = ["range", "start", "end", "g", "cmp", "cstart", "cend", "m", "type", "f"],
    DATES = ["range", "start", "end", "cmp", "cstart", "cend"],
    // Back undoes these changes
    STEPS = [...DATES, "f", "f1", "f2", "type", "page", "p", "tp", "op", "hp", "lp", "group", "only", "dim", "list", "where", "status", "date", "severity", "triage", "q",
      "sort", "dir", "kind", "m", "src", "view"],
    hooks = [],
    panels = [];
  let left = history.state,
    at = location.pathname + location.search,
    popped = null,
    always = () => {};
  const spent = (s) => !!(s && s.panel),
    shown = () => panels.filter((x) => x.el.open || x.el.classList.contains("open"));
  function address(u, push) {
    // a closed panel leaves one entry
    if (push && (shown().length || !spent(history.state))) history.pushState((left = null), "", u);
    else history.replaceState((left = push ? null : history.state), "", u);
    at = location.pathname + location.search;
  }
  // Back closes this first
  function hold(el, close) {
    const i = panels.findIndex((x) => x.el === el);
    if (i >= 0) panels.splice(i, 1);
    panels.push({ el, close });
    if (!spent(history.state)) history.pushState((left = { panel: 1 }), "");
  }
  addEventListener("popstate", (e) => {
    const was = left,
      top = shown().pop(),
      now = location.pathname + location.search;
    left = e.state;
    if (top) top.close();
    if (shown().length && !spent(e.state)) history.pushState((left = { panel: 1 }), "");
    if (at === now) {
      if (!top && spent(was)) history.back();
      return;
    }
    at = now;
    if (popped) return popped();
    const old = new URLSearchParams(qs),
      ch = {};
    [...old.keys()].forEach((k) => qs.delete(k));
    new URLSearchParams(location.search).forEach((v, k) => qs.append(k, v));
    always();
    new Set([...old.keys(), ...qs.keys()]).forEach((k) => {
      if (String(old.getAll(k)) !== String(qs.getAll(k))) ch[k] = qs.getAll(k);
    });
    hooks.forEach((h) => h(ch));
  });
  const state = () => {
    const o = new URLSearchParams();
    KEYS.forEach((k) => qs.getAll(k).forEach((v) => o.append(k, v)));
    return o;
  };
  function set(ch) {
    const was = STEPS.map((k) => qs.getAll(k)).join("|");
    Object.entries(ch).forEach(([k, v]) => {
      qs.delete(k);
      [].concat(v == null ? [] : v).forEach((x) => qs.append(k, x));
    });
    const q = qs.toString();
    address(location.pathname + (q ? `?${q}` : ""), was !== STEPS.map((k) => qs.getAll(k)).join("|"));
    return Promise.all(hooks.map((h) => h(ch)));
  }
  const url = (p, extra, st) => {
    const o = st === false ? new URLSearchParams() : state();
    Object.entries(extra || {}).forEach(([k, v]) => {
      if (k !== "f") o.delete(k);
      [].concat(v == null ? [] : v).forEach((x) => o.append(k, x));
    });
    const s = o.toString();
    return p + (s ? (p.includes("?") ? "&" : "?") + s : "");
  };
  // five requests at once
  let busy = 0;
  const queue = [];
  const turn = () => (busy < 5 ? Promise.resolve(busy++) : new Promise((ok) => queue.push(ok)));
  const done = () => (queue.length ? queue.shift()() : busy--);
  const policy = (cls) =>
    boot.privacy ? ` <a${cls ? ` class="${cls}"` : ""} href="${esc(boot.privacy)}" target="_blank" rel="noopener">Privacy policy</a>` : "";
  const leave = () => (location.href = `${boot.login}?ended=1&next=${encodeURIComponent(location.pathname + location.search)}`);
  const headers = (o) => (o.body === undefined ? {} : { "Content-Type": "application/json" });
  async function api(p, o) {
    o = o || {};
    const method = o.method || (o.body === undefined ? "GET" : "POST");
    await turn();
    let r, j;
    try {
      r = await fetch(`${boot.base}api/${p}`, {
        method,
        signal: o.signal,
        headers: {
          Accept: "application/json",
          ...headers(o),
          ...(method === "GET" ? {} : { "X-CSRFToken": boot.csrf }),
        },
        body: o.body === undefined ? undefined : JSON.stringify(o.body),
      });
      j = await r.json().catch(() => ({ ok: r.ok }));
    } catch (e) {
      if (e.name === "AbortError") throw e;
      throw new Error("Could not reach Rank by Data");
    } finally {
      done();
    }
    if (r.status === 401) leave();
    if (!r.ok || j.ok === false) {
      const e = j.error || {};
      throw Object.assign(new Error(e.message || (typeof e === "string" && e) || (o && (o.body || o.method) ? "Could not save this" : "Could not load this")), {
        code: e.code,
        status: r.status,
        side: e.side,
        filter: e.filter,
      });
    }
    return j;
  }
  const sapi = (p, extra, o) => api(url(`s/${site}/${p}`, extra, o && o.state), o);
  // site page address, dates kept
  const go = (h, domain) => {
    const [p, q] = h.split("?"),
      o = new URLSearchParams(q || "");
    DATES.forEach((k) => qs.get(k) && !o.has(k) && o.set(k, qs.get(k)));
    const s = o.toString();
    return `${boot.base}${domain || site}/${p}${s ? `?${s}` : ""}`;
  };
  // page that is not about one site
  const all = (h) => boot.base + (h || "");

  const tip = document.createElement("div");
  tip.className = "tip";
  const hairline = document.createElement("div");
  hairline.className = "tip-l";
  const hideTip = () => {
    tip.classList.remove("on");
    hairline.classList.remove("on");
  };
  // call after showTip
  function hair(r, x) {
    if (!hairline.parentNode) document.body.append(hairline);
    hairline.style.height = `${r.height}px`;
    hairline.style.transform = `translate(${Math.round(x)}px, ${r.top}px)`;
    hairline.classList.add("on");
  }
  // beside above 1: half bar width
  function showTip(h, x, y, beside, tall) {
    const home = document.querySelector("dialog[open]") || document.body,
      slide = beside && tip.parentNode === home && tip.classList.contains("on");
    if (tip.parentNode !== home) home.append(tip);
    hairline.classList.remove("on");
    tip.innerHTML = h;
    tip.classList.toggle("tip-t", !tip.querySelector(".tip-h"));
    tip.classList.toggle("tip-m", !!slide);
    tip.classList.add("on");
    const w = tip.offsetWidth,
      k = tip.offsetHeight,
      gap = 14 + (beside > 1 ? beside : 0),
      side = beside && innerWidth >= 640,
      left = !side ? x - w / 2 : x + gap + w > innerWidth - 8 ? x - w - gap : x + gap,
      top = side ? Math.min(y, innerHeight - k - 8) : beside || y - k - 10 >= 8 ? y - k - 10 : y + (tall || 10) + 8;
    tip.style.transform = `translate(${Math.round(Math.max(8, Math.min(innerWidth - w - 8, left)))}px, ${Math.round(Math.max(8, top))}px)`;
  }
  const DOW = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
    // Sun 13 Dec
    when = (b, plain) =>
      !b || !b.start
        ? ""
        : !b.end || b.end === b.start
          ? `${plain ? "" : `${DOW[new Date(b.start.slice(0, 10)).getUTCDay()]} `}${day(b.start)}`
          : `${b.start.slice(0, 7) === b.end.slice(0, 7) ? +b.start.slice(8, 10) : day(b.start)} to ${day(b.end)}`,
    // under 5 says nothing
    change = (a, b, k) =>
      a == null || b == null || (((M[k] || {}).k || k) === "pct" && b < 5) ? "" : delta(a, b, k).replace(/>0%?</, ">same<"),
    // one metric row
    line = (m, a, b, two, early) => ({
      c: m.c,
      l: m.l,
      v: m.f(a),
      w: two ? m.f(b) : null,
      d: two && !early ? change(a, b, m.k) : null,
    });
  // | starts a line
  const words = (t, named) => {
    const [a, ...b] = esc(t).split("|");
    return named ? `<b>${a}</b>${b.map((s) => `<small>${s}</small>`).join("")}` : [a, ...b].map((s) => `<p>${s}</p>`).join("");
  };
  // hover card of every chart
  function card({ title, vs, tag, rows, none }) {
    const R = (rows || []).map((r) => (r.n === undefined ? r : { ...r, v: num(r.n || 0), z: !r.n })),
      has = (k) => R.some((r) => r[k] != null),
      C = has("c"),
      W = has("w"),
      D = has("d");
    return `<div class="tip-h"><b class="t">${esc(title)}</b>${tag ? `<em>${esc(tag)}</em>` : ""}${vs ? `<span>${esc(vs)}</span>` : ""}</div>${
      R.length
        ? `<div class="tip-r" style="grid-template-columns:${C ? "4px " : ""}minmax(0,1fr) auto${W ? " auto" : ""}${D ? " auto" : ""}">${R.map(
            (r) =>
              `${r.sum ? "<hr>" : ""}${C ? `<i style="background:${r.c || "none"}"></i>` : ""}<span class="t${r.z ? " tip-z" : ""}">${esc(r.l)}</span><b${r.z ? ' class="tip-z"' : ""}>${esc(r.v)}</b>${W ? `<s>${esc(r.w == null ? "" : r.w)}</s>` : ""}${D ? `<u>${r.d || ""}</u>` : ""}`,
          ).join("")}</div>`
        : `<p class="tip-n">${esc(none || "No data")}</p>`
    }`;
  }
  const dates = (r) => {
    const two = r.start.slice(0, 4) !== r.end.slice(0, 4);
    return `${r.start === r.end ? "" : `${day(r.start, two)} to `}${day(r.end, 1)}`;
  };
  const ownPage = (it) => !!it.page && !it.new_page && (!!it.steps || it.query == null),
    taskName = (it) => (ownPage(it) ? it.page.label : it.query || it.key),
    // the open tab comes first
    inOrder = (it, kind) => it.steps.filter((s) => s.kind === kind).concat(it.steps.filter((s) => s.kind !== kind)),
    // plain words for each step
    doing = (it, kind) => {
      const first = (k) => (it.queries.find((q) => q.kind === k) || it.queries[0] || {}).query,
        and = (s) => `"${first(s.kind)}"${s.queries > 1 ? ` and ${num(s.queries - 1)} more` : ""}`,
        a = inOrder(it, kind).map(
          (s) =>
            ({
              striking: () => `Answer ${and(s)}`,
              new: () => `No page answers it${it.closest ? `, the closest is ${it.closest.label === "/" ? "the home page" : it.closest.label}` : ""}`,
              cannibal: () => `Make it the one page for ${and(s)}`,
              decay: () => (it.lost && it.lost.before ? `${s.title}, it had ${num(it.lost.before)} clicks and now has ${num(it.lost.clicks)}` : s.title),
              ctr: () => "Rewrite the title",
            })[s.kind](),
        );
      return a.map((t) => `${t}.`).join(" ");
    };
  function toast(t, bad) {
    // one message at a time
    document.querySelectorAll(".toast").forEach((x) => x.remove());
    const e = document.createElement("div");
    e.className = `toast${bad ? " bad" : ""}`;
    e.setAttribute("role", "status");
    e.textContent = t;
    const D = document.querySelector("dialog[open]");
    (D || document.body).append(e);
    if (D) D.addEventListener("close", () => e.isConnected && document.body.append(e), { once: true });
    setTimeout(() => e.remove(), Math.max(2600, t.length * 60));
  }

  // rows, "kpi" numbers or a "chart"
  const skel = (n, kind) => {
      const bar = (w) => `<span class="sk" style="width:${w}px"></span>`;
      if (kind === "kpi")
        return `<div class="k"><div class="l">${bar(64)}</div><div class="v">${bar(96)}</div></div>`.repeat(n);
      if (kind === "chart") return `<div class="sk" style="height:${n || (innerWidth < 640 ? 230 : 310)}px"></div>`;
      return `<div class="ls" aria-hidden="true"><div class="hd"><span>&nbsp;</span></div>${[...Array(n || 6)]
        .map((_, i) => `<div class="rw sr0">${bar(190 - ((i * 37) % 90))}${bar(54)}${bar(54)}</div>`)
        .join("")}</div>`;
    },
    empty = (t, act) => `<div class="em"><span>${t}</span>${act || ""}</div>`,
    failed = (el, e, again) => {
      el.innerHTML = empty(esc(e.message || e), '<button class="pill" type="button" data-again>Try again</button>');
      el.querySelector("[data-again]").onclick = again;
    },
    // filters hid everything
    nothing = (t) => empty(t || "Nothing matches these filters", '<button class="lk" type="button" data-nof>Clear filters</button>');
  // text typed into an open form
  const typed = (d) =>
    !!d.querySelector("form [data-close]") &&
    [...d.querySelectorAll("form input:not([type=search]):not([type=checkbox]):not([type=radio]), form textarea")].some(
      (x) => x.value.trim() && x.value !== x.defaultValue,
    );
  function dialog(id, cls, html) {
    let d = $(id);
    if (!d) {
      d = document.createElement("dialog");
      d.id = id;
      d.addEventListener("cancel", (e) => {
        if (e.target !== d || !typed(d)) return;
        e.preventDefault();
        toast("Not saved yet. Use Cancel to close this");
      });
      document.body.append(d);
    }
    d.className = cls;
    d.innerHTML = html;
    const top = [...document.querySelectorAll("dialog[open]")];
    if (d.open && top.length > 1) d.close();
    if (!d.open) d.showModal();
    hold(d, () => d.close());
    return d;
  }
  const drawer = (title, body) =>
    dialog(
      "k-dr",
      "dr",
      `<div class="dw"><div class="ch"><h3>${esc(
        title,
      )}</h3><span class="sp"></span><button class="ib" data-close aria-label="Close">${ico(
        "close",
      )}</button></div><div class="db">${body}</div></div>`,
    );
  const note = (r) => {
    const w = [].concat(r.notice || [], r.warnings || []).filter(Boolean);
    if ($("wn")) {
      $("wn").textContent = w[0] || "";
      $("wn").hidden = !w.length;
    }
  };
  const place = (s, b) => {
    const r = b.getBoundingClientRect(),
      dock = ($("dock") || { offsetHeight: 0 }).offsetHeight,
      high = innerHeight - (s.closest("dialog") ? 0 : dock),
      room = high - 16;
    Object.assign(s.style, { maxWidth: `min(340px, ${innerWidth - 16}px)`, maxHeight: `${room}px`, overflowY: "auto" });
    const h = s.offsetHeight,
      under = r.bottom + 5;
    s.style.left = `${Math.max(8, Math.min(innerWidth - s.offsetWidth - 8, r.right - s.offsetWidth))}px`;
    s.style.top = `${under + h + 8 <= high ? under : r.top - h - 5 >= 8 ? r.top - h - 5 : Math.max(8, high - h - 8)}px`;
  };
  // shown on the next page
  const later = (t) => sessionStorage.setItem("rbd-say", t);
  const resize = (f) => {
    const wide = () => ($("main") || document.body).clientWidth;
    let w = wide(),
      t;
    addEventListener("resize", () => {
      if (wide() !== w) {
        w = wide();
        clearTimeout(t);
        t = setTimeout(f, 100);
      }
    });
  };
  // newest day may be unfinished
  const lastFull = (t) => {
    const f = (s, n) => {
        const d = new Date(`${s}T12:00`);
        d.setDate(d.getDate() + n);
        return d.toLocaleDateString("sv-SE");
      },
      a = f(t, -1),
      b = f(new Date().toLocaleDateString("sv-SE"), -3);
    return a < b ? a : b;
  };
  // file names without made-up domains
  const named = (f) =>
    P[site] && f.startsWith(`${site}-`) ? nm(site).replace(/[^\w.-]+/g, "-").replace(/^[-.]+/, "") + f.slice(site.length) : f;
  const save = (f, rows) => {
    f = named(f);
    if (K.asSheet) {
      K.asSheet = false;
      return K.sheet(f, rows);
    }
    // no formulas from search terms
    const cell = (v) => String(v == null ? "" : v).replace(/^(?=[=@\t\r\n＝＋－＠]|[+-](?![\d.]+$))/, "'"),
      text = rows.map((r) => r.map((v) => `"${cell(v).replace(/"/g, '""')}"`).join(",")).join("\n"),
      a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
    a.download = f;
    a.click();
  };

  let down = null,
    lit = null;
  const unlit = (e) => {
    if (lit && lit.onpointerleave) lit.onpointerleave(e);
    lit = null;
  };
  // touch: numbers stay until the next tap
  document.addEventListener(
    "pointerdown",
    (e) => {
      down = e.target;
      if (e.pointerType === "mouse") return;
      let v = e.target;
      while (v && !v.onpointermove) v = v.parentElement;
      if (v !== lit) unlit(e);
      if (v) (lit = v).onpointermove(e);
    },
    true,
  );
  document.addEventListener("pointerleave", (e) => lit && e.target === lit && e.stopPropagation(), true);
  // phones: menu opens under its button
  document.addEventListener(
    "toggle",
    (e) => {
      const d = e.target;
      if (d.open && d.matches(".bar .dd"))
        d.style.setProperty("--under", `${Math.round(d.firstElementChild.getBoundingClientRect().bottom + 6)}px`);
      // keep it on the screen
      const p = d.open && d.matches(".dd") && d.querySelector(":scope > .pop");
      if (!p) return;
      p.style.translate = "";
      const r = p.getBoundingClientRect(),
        w = document.documentElement.clientWidth - 12,
        x = r.left < 12 ? 12 - r.left : r.right > w ? Math.max(w - r.right, 12 - r.left) : 0;
      if (x) p.style.translate = `${Math.round(x)}px`;
    },
    true,
  );
  document.addEventListener("click", (e) => {
    document.querySelectorAll(".dd[open]").forEach((d) => {
      if (!d.contains(e.target)) d.open = false;
    });
    const c = e.target.closest("[data-close]");
    if (c) c.closest("dialog").close();
    if (e.target.closest("[data-nof]")) {
      document.querySelectorAll("dialog[open]").forEach((d) => d.close());
      set({ f: null });
    }
    // not after dragging out of it
    if (e.target.tagName === "DIALOG" && down === e.target && !e.target.hasAttribute("data-stay") && !typed(e.target))
      e.target.close();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      document.querySelectorAll(".dd[open]").forEach((d) => (d.open = false));
      hideTip();
    }
  });
  const over = (e) => {
    const t = e.target.closest && e.target.closest("[data-tip]");
    if (t) {
      const r = t.getBoundingClientRect();
      // the label already says it
      if ((t.innerText || "").trim() === t.dataset.tip) return;
      showTip(
        words(t.dataset.tip, t.ownerSVGElement),
        r.left + r.width / 2,
        r.top,
        0,
        r.height,
      );
    } else if (!(e.target.closest && e.target.closest("[data-live]"))) hideTip();
  };
  document.addEventListener("pointerover", over);
  document.addEventListener("focusin", over);
  document.addEventListener("focusout", hideTip);
  addEventListener(
    "scroll",
    (e) => {
      hideTip();
      unlit(e);
    },
    { passive: true, capture: true },
  );
  // image missing: letter or nothing
  document.addEventListener(
    "error",
    (e) => {
      const p = e.target.tagName === "IMG" && e.target.parentNode;
      if (p && p.matches(".fav")) p.textContent = p.dataset.f;
      if (p && p.matches(".fl")) e.target.remove();
    },
    true,
  );

  window.K = {
    boot,
    I,
    $,
    esc,
    num,
    short,
    day,
    path,
    mid,
    ico,
    fav,
    nm,
    named,
    plat,
    isSocial,
    social: isSocial(boot.site),
    flag,
    info,
    pc,
    M,
    delta,
    site,
    page: boot.page,
    section: boot.section,
    source: { bing: "bing", analytics: "ga4", ai_traffic: "ga4" }[boot.page] || "google",
    qs,
    state,
    set,
    address,
    opened: hold,
    onBack: (f) => (popped = f),
    // what a page adds to its address
    always: (f) => (always = f)(),
    on: (f) => hooks.push(f),
    url,
    api,
    sapi,
    leave,
    go,
    all,
    showTip,
    hideTip,
    hair,
    card,
    line,
    when,
    change,
    words,
    dates,
    ownPage,
    taskName,
    inOrder,
    doing,
    toast,
    policy,
    skel,
    empty,
    failed,
    nothing,
    dialog,
    drawer,
    note,
    place,
    later,
    resize,
    lastFull,
    save,
  };
})();
