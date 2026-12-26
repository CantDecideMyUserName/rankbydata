(function () {
  const { $, qs, esc, num, day, mid, ico, info, seg, sapi, skel, empty, tools, save, site, delta } = K;
  const NAME = {
      lcp: ["LCP", "Main content", "Largest Contentful Paint: how long until the largest picture or text shows"],
      inp: ["INP", "Reaction", "Interaction to Next Paint: how long until the page answers a tap or a click"],
      cls: ["CLS", "Layout shift", "Cumulative Layout Shift: how much the page jumps while it loads"],
      fcp: ["FCP", "First content", "First Contentful Paint: how long until anything shows"],
      ttfb: ["TTFB", "Server answer", "Time to First Byte: how long until the server starts to answer"],
    },
    ALL = Object.keys(NAME),
    CORE = ["lcp", "inp", "cls"],
    RATE = { good: ["Good", "var(--sg)"], middling: ["Middling", "var(--sm)"], slow: ["Slow", "var(--ss)"] },
    COL = ["var(--sg)", "var(--sm)", "var(--ss)"],
    WORD = ["Good", "Middling", "Slow"],
    FIX = {
      lcp: "Make the main picture smaller, do not lazy load it, and load fewer scripts before it.",
      inp: "Remove scripts nobody needs, chat and ad scripts first. Do less work when somebody taps.",
      cls: "Give pictures, ads and embeds a fixed size, so nothing moves when they arrive.",
      fcp: "Load less CSS and fewer fonts before the first text shows.",
      ttfb: "Keep ready made copies of pages (a cache or a CDN), or move to a faster server.",
    },
    SHOW = 15;
  let R = null,
    run = 0,
    timer;
  const S = { q: "", all: false };
  const device = () => (qs.get("device") === "desktop" ? "desktop" : "phone"),
    metric = () => (ALL.includes(qs.get("m")) ? qs.get("m") : "lcp"),
    on = (d) => (d === "desktop" ? "on desktop" : "on phones"),
    val = (m, v) => (v == null ? "-" : m === "cls" ? v.toFixed(2) : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`),
    part = (v) => (v > 0 && v < 0.005 ? "<1%" : `${Math.round(100 * v)}%`),
    dot = (rate, t) => `<span class="rt" style="--c:${RATE[rate][1]}"><i></i>${t || RATE[rate][0]}</span>`,
    bar = (p, m) => `<span class="vb" data-tip="${esc(`${NAME[m][0]}|${p.map((v, i) => `${WORD[i]}: ${part(v)}`).join("|")}`)}">${p.map((v, i) => `<i style="--c:${COL[i]};--w:${(100 * v).toFixed(2)}%"></i>`).join("")}</span>`,
    limit = (m) => `Good up to ${val(m, R.limits[m][0])}, slow above ${val(m, R.limits[m][1])}`,
    label = (r) => (r.label === "/" ? "Home page" : r.label);

  function top() {
    seg($("s-dv"), [["phone", "Phone"], ["desktop", "Desktop"]], device(), (d) => K.set({ device: d === "phone" ? null : d }));
    $("s-ck").textContent = !R ? "" : R.waiting ? "Asking Google now" : R.checked ? `Checked ${day(R.checked.slice(0, 10))}, ${R.again ? "Google has new numbers" : "new numbers every Monday"}` : "";
    $("cta").hidden = !(R && R.on && R.can && (!R.checked || R.again) && !R.waiting);
    const e = R && R.site.series && R.site.series.ends.slice(-1)[0];
    $("sub").textContent = R && R.site.now ? `Real Chrome visits ${on(device())}, 28 days to ${day(e, 1)}` : R && R.pages.length ? `Real Chrome visits ${on(device())}, 28 days` : "";
  }
  function numbers() {
    const n = R.site.now,
      el = $("kp");
    el.hidden = !n;
    if (!n) return;
    K.kpis(
      el,
      ALL.map((m) => [
        `${NAME[m][1]} (${NAME[m][0]})`,
        n[m] ? val(m, n[m].p75) : "-",
        n[m] ? dot(n[m].rate) + (n[m].was == null || n[m].was === n[m].p75 ? "" : `<span class="dl flat">was ${val(m, n[m].was)}</span>`) : "",
        `${NAME[m][2]}|${limit(m)}|3 of 4 visits were at least this fast. "Was" is ${R.step} weeks earlier`,
      ]),
    );
    [...el.children].forEach((k, i) => {
      k.tabIndex = 0;
      k.setAttribute("role", "button");
      k.setAttribute("aria-pressed", metric() === ALL[i]);
      k.onclick = () => K.set({ m: ALL[i] === "lcp" ? null : ALL[i] });
      k.onkeydown = (e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), k.click());
    });
  }
  const nice = (v) => {
    const p = 10 ** Math.floor(Math.log10(v || 1));
    return [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map((z) => z * p).find((z) => z >= v) || v;
  };
  // one line with Google's two limits
  function line(el, ends, vals, m, H) {
    const w = el.clientWidth - (parseFloat(getComputedStyle(el).paddingLeft) || 0) * 2,
      sm = w < 520,
      [good, bad] = R.limits[m],
      seen = vals.filter((v) => v != null),
      hi = Math.max(...seen, good * 1.25),
      step = nice(hi / 4),
      n = vals.length,
      L = 48,
      B = 26,
      X = (i) => L + (n > 1 ? (i * (w - L - 8)) / (n - 1) : (w - L) / 2),
      Y = (v) => H - B - (v / (step * 4)) * (H - B - 12);
    let g = [0, 1, 2, 3, 4].map((z) => `<line x1="${L}" x2="${w - 8}" y1="${Y(z * step)}" y2="${Y(z * step)}" stroke="var(--line)"/><text x="${L - 9}" y="${Y(z * step) + 4}" text-anchor="end" fill="var(--muted)">${!z ? 0 : m === "cls" ? +(z * step).toFixed(3) : z * step >= 1000 ? `${+((z * step) / 1000).toFixed(2)} s` : `${+(z * step).toFixed(0)} ms`}</text>`).join("");
    // words go where the line is not
    const end = vals.slice(-Math.ceil(n / 4)).filter((v) => v != null),
      under = (v) => end.filter((x) => x > v).length * 2 > end.length;
    let top = "";
    [[good, "var(--sg)", "Good"], [bad, "var(--ss)", "Slow"]].forEach(([v, c, t]) => {
      if (v <= step * 4) top += `<line x1="${L}" x2="${w - 8}" y1="${Y(v)}" y2="${Y(v)}" stroke="${c}" stroke-dasharray="4 4"/><text x="${w - 10}" y="${Y(v) + (under(v) ? 15 : -6)}" text-anchor="end" fill="var(--ink-2)" stroke="#fff" stroke-width="4" paint-order="stroke">${t === "Good" ? "Good below" : "Slow above"} ${val(m, v)}</text>`;
    });
    const T = Math.min(sm ? 3 : 6, n);
    for (let t = 0; t < T; t++) {
      const i = T > 1 ? Math.round((t * (n - 1)) / (T - 1)) : 0;
      g += `<text x="${X(i)}" y="${H - 5}" text-anchor="${t ? (t === T - 1 ? "end" : "middle") : "start"}" fill="var(--muted)">${day(ends[i])}</text>`;
    }
    let d = "";
    vals.forEach((v, i) => (d += v == null ? "" : `${i && vals[i - 1] != null ? "L" : "M"}${X(i).toFixed(1)} ${Y(v).toFixed(1)}`));
    g += `<path d="${d}" fill="none" stroke="var(--p)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
    vals.forEach((v, i) => v != null && (i ? vals[i - 1] == null : true) && vals[i + 1] == null && (g += `<circle cx="${X(i)}" cy="${Y(v)}" r="3" fill="var(--p)"/>`));
    el.innerHTML = `<svg data-live width="${w}" height="${H}" role="img" aria-label="${NAME[m][0]} by week"><g>${g}${top}</g><g class="cur" opacity="0"><line y1="12" y2="${H - B}" stroke="var(--ink-2)" stroke-opacity=".45"/><circle r="4.5" fill="var(--p)" stroke="#fff" stroke-width="2"/></g></svg>`;
    const s = el.firstChild,
      c = s.querySelector(".cur");
    s.onpointermove = (e) => {
      const r = s.getBoundingClientRect(),
        i = Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left - L) / (w - L - 8)) * (n - 1) || 0))),
        v = vals[i];
      c.setAttribute("opacity", v == null ? 0 : 1);
      c.setAttribute("transform", `translate(${X(i)} 0)`);
      if (v != null) c.querySelector("circle").setAttribute("cy", Y(v));
      K.showTip(`<div class="h"><span>28 days to ${day(ends[i], 1)}</span></div><div class="g"><i style="background:var(--p)"></i><span>${NAME[m][0]}</span><b>${v == null ? "no numbers" : val(m, v)}</b><s></s></div>`, r.left + X(i), r.top + 10, 1);
    };
    s.onpointerleave = () => (K.hideTip(), c.setAttribute("opacity", 0));
  }
  function draw() {
    const el = $("plot"),
      s = R.site.series,
      m = metric(),
      head = $("cc").querySelector(".ch"),
      rows = s ? s[m] : [];
    el.classList.remove("old");
    if (!R.site.now) {
      head.hidden = true;
      el.innerHTML = R.site.until
        ? empty(`<b>No numbers since ${day(R.site.until, 1)}</b>Google has none for this site ${on(device())} after that day. It needs more Chrome visits.`)
        : empty(`<b>No data yet</b>Google has no numbers for this site ${on(device())}. It needs more visits from Chrome users.`, R.site.other ? `<button class="pill" type="button" data-dv="${device() === "phone" ? "desktop" : "phone"}">Show ${device() === "phone" ? "desktop" : "phones"}</button>` : "");
      return;
    }
    head.hidden = false;
    seg($("s-vw"), [["time", m === "cls" ? "Shift" : "Time"], ["share", "Visits"]], qs.get("v") === "share" ? "share" : "time", (v) => K.set({ v: v === "share" ? v : null }));
    if (!rows.some(Boolean)) {
      $("lg").innerHTML = "";
      el.innerHTML = empty(`<b>No data yet</b>Google has no ${NAME[m][0]} numbers for this site ${on(device())}.`);
    } else if (qs.get("v") === "share") {
      $("lg").innerHTML = WORD.map((w, i) => `<span style="--c:${COL[i]}"><i></i>${w}</span>`).join("");
      el.innerHTML = `<div class="fig"></div>${K.ends(s.ends.map((e) => ({ start: e, end: e })))}`;
      K.cols(el.firstChild, rows.map((r) => (r ? r.slice(1).map((v) => 100 * v) : [0, 0, 0])), COL, (i) => `28 days to ${day(s.ends[i], 1)}|${rows[i] ? rows[i].slice(1).map((v, k) => `${WORD[k]}: ${part(v)}`).join("|") : "No numbers"}`, 312);
    } else {
      $("lg").innerHTML = `<span style="--c:var(--p)"><i></i>${NAME[m][1]} (${NAME[m][0]})</span><span class="n">3 of 4 visits were at least this ${m === "cls" ? "steady" : "fast"}</span>`;
      line(el, s.ends, rows.map((r) => r && r[0]), m, 336);
    }
    tools($("cc"), `Speed ${NAME[m][0]}`, () =>
      save(`${site}-speed-${device()}.csv`, [["28 days to"].concat(ALL.flatMap((k) => [k, `${k} good`, `${k} middling`, `${k} slow`]))].concat(s.ends.map((e, i) => [e].concat(ALL.flatMap((k) => s[k][i] || ["", "", "", ""]))))),
    );
  }
  function verdict() {
    const el = $("vd"),
      n = R.site.now;
    el.hidden = !n;
    $("cc").classList.toggle("full", !n);
    if (!n) return;
    const bad = CORE.filter((m) => n[m] && n[m].rate !== "good"),
      p = R.site.pass;
    el.innerHTML = `<div class="ch"><h3>Core Web Vitals</h3>${info("Google looks at LCP, INP and CLS. All three must be good for 3 of 4 visits")}</div><div class="vd"><p>${
      p == null ? "Google has too few numbers to say if the site passes." : p ? "The site passes. All of them are good." : `The site does not pass yet. ${bad.map((m) => NAME[m][0]).join(" and ")} ${bad.length > 1 ? "are" : "is"} not good.`
    }</p>${CORE.map((m) => (n[m] ? `<div class="m"><div>${dot(n[m].rate, NAME[m][1])}<b>${val(m, n[m].p75)}</b></div>${bar(n[m].parts, m)}<div><span>${part(n[m].parts[0])} good</span><span>${part(n[m].parts[2])} slow</span></div></div>` : `<div class="m"><div><span class="muted">${NAME[m][1]}, no numbers</span></div></div>`)).join("")}${
      Object.keys(R.split).length ? `<div class="dv"><div>Chrome visits by device</div><ul>${[["phone", "Phone"], ["desktop", "Desktop"], ["tablet", "Tablet"]].filter(([k]) => R.split[k]).map(([k, l]) => `<li>${l} <b>${part(R.split[k])}</b></li>`).join("")}</ul></div>` : ""
    }</div>`;
  }
  const first = () => R.pages.filter((p) => p.both);
  const tab = () => {
    const t = qs.get("t");
    if (["first", "all", "none"].includes(t)) return t;
    return first().length ? "first" : R.pages.length ? "all" : "none";
  };
  function pages() {
    const el = $("pg"),
      had = el.querySelector(".fnd"),
      typing = had && document.activeElement === had,
      at = typing && had.selectionStart,
      t = tab(),
      f = first(),
      T = [["first", "Slow and losing clicks", f.length], ["all", "All pages", R.pages.length], ["none", "No numbers", R.none.length]],
      rows = (t === "first" ? f : t === "all" ? R.pages : R.none).filter((p) => p.label.toLowerCase().includes(S.q.toLowerCase())),
      shown = S.all ? rows : rows.slice(0, SHOW);
    el.hidden = !R.pages.length && !R.none.length;
    if (el.hidden) return;
    const cell = (p, m) => (p.now[m] ? dot(p.now[m].rate, val(m, p.now[m].p75)) : '<span class="z">-</span>');
    el.innerHTML = `<nav class="tabs tb" aria-label="Pages by speed">${T.map(([k, l, n]) => `<a href="#" data-t="${k}"${k === t ? ' aria-current="page"' : ""}>${l} <small>${num(n)}</small></a>`).join("")}</nav><div class="ch"><h3>${t === "none" ? "Pages without numbers" : "Pages"}</h3>${t === "none" ? "" : info(`The ${num(R.pages.length + R.none.length)} pages with the most clicks or the biggest loss of clicks.|Clicks are from Google in the last 28 days, next to the 28 days before`)}<span class="sp"></span><input class="in fnd" type="search" placeholder="Search pages" aria-label="Search pages" autocomplete="off" value="${esc(S.q)}"><span class="tools"></span></div>${
      t === "none" ? `<p class="exp">Google has no speed numbers for these ${on(device())}. A page needs enough Chrome visits in 28 days, and Google does not say how many.</p>` : ""
    }<div class="bd">${
      !rows.length
        ? empty(S.q ? "<b>No matches</b>No page has these words." : t === "first" ? "<b>No page is slow and losing clicks</b>" : t === "all" ? `<b>No data yet</b>Google has no numbers for single pages ${on(device())}.` : "<b>Google has numbers for every page on this list</b>")
        : t === "none"
          ? `<ul class="non">${shown.map((p) => `<li><a href="${esc(p.url)}" target="_blank" rel="noopener" title="${esc(p.url)}">${mid(label(p))}</a><span class="muted">${[p.until ? `numbers until ${day(p.until)}` : "", p.other ? `has ${device() === "phone" ? "desktop" : "phone"} numbers` : "", `${num(p.clicks)} ${p.clicks === 1 ? "click" : "clicks"}`].filter(Boolean).join(", ")}</span></li>`).join("")}</ul>`
          : `<table class="gr spg"><thead><tr><th scope="col" class="nc">Page</th><th scope="col" class="c3">Clicks</th><th scope="col" class="m1">LCP</th><th scope="col" class="m1 ip">INP</th><th scope="col" class="m1 cl">CLS</th><th scope="col" class="bb">LCP by visit</th><th scope="col" class="tr">LCP, 26 weeks</th></tr></thead><tbody>${shown
              .map((p, i) => `<tr data-i="${i}" tabindex="0"><td class="nc"><span class="nm" title="${esc(p.url)}">${mid(label(p))}</span></td><td class="c3 r1">${num(p.clicks)}${delta(p.clicks, p.before, "pct")}</td><td class="m1">${cell(p, "lcp")}</td><td class="m1 ip">${cell(p, "inp")}</td><td class="m1 cl">${cell(p, "cls")}</td><td class="bb">${p.now.lcp ? bar(p.now.lcp.parts, "lcp") : '<span class="z">-</span>'}</td><td class="tr">${K.spark(p.lcp, 108, 28)}</td></tr>`)
              .join("")}</tbody></table>`
    }</div>${rows.length > SHOW && !S.all ? `<div class="cf"><button class="pill" type="button" data-more>Show all ${num(rows.length)}</button></div>` : ""}`;
    el.querySelectorAll("[data-t]").forEach((a) => (a.onclick = (e) => (e.preventDefault(), (S.all = false), K.set({ t: a.dataset.t }))));
    el.querySelectorAll("tr[data-i]").forEach((r) => {
      r.onclick = () => K.set({ page: shown[r.dataset.i].url });
      r.onkeydown = (e) => e.key === "Enter" && r.click();
    });
    const more = el.querySelector("[data-more]"),
      box = el.querySelector(".fnd");
    if (more) more.onclick = () => ((S.all = true), pages());
    box.oninput = () => ((S.q = box.value.trim()), pages());
    if (typing) {
      box.focus();
      box.setSelectionRange(at, at);
    }
    if (t !== "none" && rows.length)
      tools(el, "Page speed", () => save(`${site}-page-speed-${device()}.csv`, [["page", "clicks", "clicks before"].concat(ALL, "lcp good", "lcp middling", "lcp slow")].concat(rows.map((p) => [p.url, p.clicks, p.before].concat(ALL.map((m) => (p.now[m] ? p.now[m].p75 : "")), p.now.lcp ? p.now.lcp.parts : ["", "", ""])))));
  }
  async function open() {
    const url = qs.get("page");
    if (!url) return;
    const d = K.drawer("Page speed", `<div class="pl">${skel(6)}</div>`),
      box = d.querySelector(".db");
    d.addEventListener("close", () => qs.get("page") && K.set({ page: null }), { once: true });
    let r,
      dv = device();
    try {
      r = await sapi("speed/page/", { url }, { state: false });
    } catch (e) {
      return K.failed(box, e, () => (d.close(), open()));
    }
    d.querySelector("h3").textContent = r.label === "/" ? "Home page" : r.label;
    const show = () => {
      const p = r.devices[dv],
        n = p.now,
        todo = n ? ALL.filter((m) => n[m] && n[m].rate !== "good") : [];
      box.innerHTML = `<div class="dtop"><div id="d-dv" role="group" aria-label="Device"></div><span class="muted">${n ? `28 days to ${day(p.until, 1)}` : ""}</span></div>${
        n
          ? `<div class="dgr">${ALL.filter((m) => n[m]).map((m) => `<div class="m"><div class="n0"><b>${NAME[m][1]}</b>${dot(n[m].rate, `${NAME[m][0]}, ${RATE[n[m].rate][0].toLowerCase()}`)}<strong>${val(m, n[m].p75)}</strong></div>${bar(n[m].parts, m)}${todo.includes(m) ? `<p>${FIX[m]}</p>` : ""}</div>`).join("")}</div><div class="pl"><h4 style="margin:0 0 10px;font-size:14px;font-weight:600">LCP by week</h4><div id="d-ln"></div></div>`
          : empty(`<b>No data yet</b>Google has no numbers for this page ${on(dv)}${p.until ? ` since ${day(p.until, 1)}` : ""}.`)
      }<div class="end0"><a class="pill" href="https://pagespeed.web.dev/analysis?url=${encodeURIComponent(r.url)}&form_factor=${dv === "phone" ? "mobile" : "desktop"}" target="_blank" rel="noopener">${ico("external")}Test it in PageSpeed Insights</a><a class="pill" href="${esc(r.url)}" target="_blank" rel="noopener">${ico("external")}Open the page</a></div>`;
      seg(box.querySelector("#d-dv"), [["phone", "Phone"], ["desktop", "Desktop"]], dv, (k) => ((dv = k), show()));
      const ln = box.querySelector("#d-ln");
      if (ln) p.series.lcp.some(Boolean) ? line(ln, p.series.ends, p.series.lcp.map((x) => x && x[0]), "lcp", 200) : (ln.innerHTML = '<p class="muted" style="margin:0">No numbers</p>');
    };
    show();
  }
  const LOW = ["vd", "pg"];
  function start() {
    // nothing to show yet
    LOW.forEach((i) => ($(i).hidden = true));
    $("kp").hidden = $("sb").hidden = true;
    $("cc").classList.add("full");
    $("cc").querySelector(".ch").hidden = true;
    $("plot").innerHTML = R.waiting
      ? empty("<b>Asking Google now</b>It looks at the site and its top pages. This takes a few minutes.")
      : !R.on
        ? empty(R.admin ? "<b>Speed needs a free Google key</b>Put CRUX_API_KEY on the server. The steps are in docs/configure.md." : "<b>Speed is not switched on here yet</b>")
        : empty("<b>No data yet</b>See how fast the site and its top pages are for real Chrome visitors, on phones and desktop.", R.can ? '<button class="pill" type="button" data-go>Get data</button>' : "");
  }
  function paint() {
    $("sb").hidden = false;
    LOW.forEach((i) => $(i).classList.remove("old"));
    top();
    if (!R.checked && !R.pages.length && !R.none.length && !R.site.series) return start();
    numbers();
    verdict();
    draw();
    pages();
    $("wn").hidden = !R.error;
    $("wn").textContent = R.error ? (R.admin && R.problem ? `The last check stopped: ${R.problem}` : "The last check did not finish. Click Get data to try again.") : "";
  }
  async function all(quiet) {
    const me = ++run;
    clearTimeout(timer);
    if (!quiet) top();
    if (R && !quiet) ["kp", "plot", ...LOW].forEach((i) => $(i).classList.add("old"));
    let r;
    try {
      r = await sapi("speed/", { device: device() }, { state: false });
    } catch (e) {
      if (me !== run) return;
      LOW.forEach((i) => ($(i).hidden = true));
      $("cc").querySelector(".ch").hidden = true;
      $("plot").classList.remove("old");
      return K.failed($("plot"), e, () => all());
    }
    if (me !== run) return;
    R = r;
    $("kp").classList.remove("old");
    paint();
    if (R.waiting) timer = setTimeout(() => all(true), 10000);
  }
  async function ask() {
    $("cta").disabled = true;
    try {
      await sapi("speed/check/", {}, { state: false, method: "POST", body: {} });
      R.waiting = true;
      paint();
      timer = setTimeout(() => all(true), 10000);
    } catch (e) {
      K.toast(e.message.replace(/\.$/, ""), 1);
    }
    $("cta").disabled = false;
  }
  $("cta").onclick = ask;
  $("cc").addEventListener("click", (e) => {
    const b = e.target.closest("[data-dv]");
    if (b) K.set({ device: b.dataset.dv === "phone" ? null : b.dataset.dv });
    if (e.target.closest("[data-go]")) ask();
  });
  K.on((ch) => {
    const k = Object.keys(ch);
    if ("page" in ch) return open();
    if (R && k.length && k.every((x) => ["m", "v", "t"].includes(x))) return paint();
    if (k.length) all();
  });
  K.resize(() => R && R.site.now && draw());
  $("kp").className = "kp five";
  $("kp").innerHTML = skel(5, "kpi");
  $("plot").innerHTML = skel(0, "chart");
  K.hold(["vd"], 5);
  K.hold(["pg"], 8);
  all();
  open();
})();
