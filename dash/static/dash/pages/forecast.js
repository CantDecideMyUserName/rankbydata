(function () {
  const { $, M, qs, esc, num, short, day, mid, ico, info, delta, menu, seg, sapi, go, skel, empty, tools, save, site, pc } = K;
  const AHEAD = [3, 6, 12],
    TO = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10];
  let R = null,
    C = null,
    W = null,
    run = 0,
    wrun = 0;
  const ahead = () => (AHEAD.includes(+qs.get("ahead")) ? +qs.get("ahead") : 3),
    of = () => qs.get("of") || "",
    metric = () => (qs.get("m") === "impressions" ? "impressions" : "clicks"),
    to = () => (TO.includes(+qs.get("to")) ? +qs.get("to") : 3),
    m = () => R.metrics[metric()],
    word = () => M[metric()].l.toLowerCase(),
    months = (n) => `${n} months`,
    span = (a, b) => (a === b ? day(a) : a.slice(0, 7) === b.slice(0, 7) ? `${+a.slice(8)} to ${day(b)}` : `${day(a)} to ${day(b)}`),
    lastDay = (s) => new Date(Date.UTC(+s.slice(0, 4), +s.slice(5, 7), 0)).getUTCDate(),
    monthName = (x) => (x.start.endsWith("-01") && +x.end.slice(8) === lastDay(x.end) ? day(x.start, 1).replace(/^\d+ /, "") : span(x.start, x.end));

  function bar() {
    const now = of(),
      [kind, id] = now.split(/:(.*)/s),
      list = (rows, k) => (rows || []).map((g) => [`${k}:${g.id}`, esc(g.name)]);
    const items = [["", "Whole site"]];
    if (C && C.topics.length) items.push(null, ...list(C.topics, "topic"));
    if (C && C.sections.length) items.push(null, ...list(C.sections, "section"));
    items.push(null, ["page", "One page"]);
    const icon = kind === "topic" ? "topics" : kind === "section" ? "folder" : kind === "page" ? "indexing" : "analytics",
      name = !now ? "Whole site" : R && R.of && of() === now ? R.of.label : kind === "page" ? K.path(id) : ((C && (kind === "topic" ? C.topics : C.sections).find((x) => String(x.id) === id)) || {}).name || "";
    menu($("f-of"), icon, `<span class="t" style="display:inline-block;max-width:min(260px,46vw);vertical-align:bottom">${esc(name === "/" ? "Home page" : name)}</span>`, items, now, (k) => (k === "page" ? pagePick() : K.set({ of: k || null })), { active: !!now });
    seg($("f-ah"), AHEAD.map((n) => [n, innerWidth < 640 ? `${n} mo` : months(n)]), ahead(), (n) => K.set({ ahead: +n === 3 ? null : n }));
    seg($("f-ms"), ["clicks", "impressions"].map((k) => [k, M[k].l]), metric(), (k) => K.set({ m: k === "clicks" ? null : k }));
  }
  // search in pages or queries
  function finder(title, section, pick, first) {
    const d = K.dialog("f-pick", "sm", `<form class="fm"><h3>${title}</h3><input class="in" type="search" name="q" placeholder="Search" aria-label="Search" autocomplete="off"><div class="pk"></div><div class="end"><button type="button" class="pill" data-close>Cancel</button></div></form>`),
      f = d.querySelector("form"),
      box = d.querySelector(".pk");
    let n = 0,
      t;
    const look = async () => {
      const me = ++n;
      if (!box.children.length) box.innerHTML = skel(6);
      let rows;
      try {
        rows = (await sapi(`expand/${section}/`, { range: "3m", cmp: "off", per: 25, sort: "clicks", dir: "desc", search: f.q.value.trim() }, { state: false })).rows || [];
      } catch (e) {
        if (me === n) K.failed(box, e, look);
        return;
      }
      if (me !== n) return;
      box.innerHTML =
        (f.q.value.trim() ? "" : first || "") +
        (rows.map((r, i) => `<button type="button" data-i="${i}" title="${esc(r.url || r.label)}">${mid(r.label === "/" ? "Home page" : r.label)}<span class="muted">${num(r.cur.clicks)} clicks</span></button>`).join("") || '<p class="muted" style="margin:0;padding:8px">Nothing has these words</p>');
      box.querySelectorAll("[data-i]").forEach((b) => (b.onclick = () => (d.close(), pick(rows[b.dataset.i]))));
      box.querySelectorAll("[data-g]").forEach((b) => (b.onclick = () => (d.close(), pick(null, b.dataset.g))));
    };
    f.onsubmit = (e) => e.preventDefault();
    f.q.oninput = () => {
      clearTimeout(t);
      t = setTimeout(look, 220);
    };
    look();
    f.q.focus();
  }
  const pagePick = () => finder("Pick a page", "pages", (r) => K.set({ of: `page:${r.url}` }));

  const WHY = {
    short: (x) => `There are ${num(x.days)} days of numbers here. That is too few to draw a line from.`,
    horizon: (x) => `${months(ahead())} ahead needs ${months(ahead())} of history. There are ${num(x.days)} days so far.`,
    quiet: () => `Fewer than 28 ${word()} in the last 28 days. That is too few to draw a line from.`,
    uneven: () => `The ${word()} jumped up and down too much to say anything useful about the next ${months(ahead())}.`,
  };
  function noLine(x) {
    const back = AHEAD.filter((n) => n < ahead() && x.days >= n * 31).pop();
    return empty(
      `${WHY[x.why](x)}${x.opens ? ` It opens on ${day(x.opens, 1)}.` : ""}`,
      x.why === "horizon" && back
        ? `<button class="pill" type="button" data-ah="${back}">Show ${months(back)}</button>`
        : of()
          ? '<button class="pill" type="button" data-all>Show the whole site</button>'
          : x.why === "quiet" && metric() === "clicks" && !R.metrics.impressions.why
            ? '<button class="pill" type="button" data-im>Show impressions</button>'
            : "",
    );
  }
  function numbers() {
    const c = R.metrics.clicks,
      i = R.metrics.impressions,
      cell = (x, k) => [`Likely ${k}`, x.why ? "-" : num(x.line), x.why || x.before == null ? "" : delta(x.line, x.before, "pct"), x.why ? "" : `Compared with the last ${months(ahead())}`],
      x = m();
    K.kpis($("kp"), [
      cell(c, "clicks"),
      ["Lowest to highest", x.why ? "-" : ((f) => `${f(x.low)} to ${f(x.high)}`)(x.high < 1e5 ? num : short), "", `${M[metric()].l}. In tests on past data, the real total was inside the range about 8 times in 10`],
      cell(i, "impressions"),
      ["History used", `${num(x.days)} days`, "", x.since ? `From ${day(x.since, 1)} to ${day(R.through, 1)}` : ""],
    ]);
  }
  const nice = (v) => {
    const p = 10 ** Math.floor(Math.log10(v || 1));
    return [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map((z) => z * p).find((z) => z >= v) || v;
  };
  function draw() {
    const el = $("plot"),
      x = m(),
      k = metric(),
      col = M[k].c;
    el.classList.remove("old");
    $("how").hidden = !!x.why;
    if (x.why) {
      $("lg").innerHTML = "";
      $("cc").querySelector(".ch").hidden = true;
      el.innerHTML = noLine(x);
      return;
    }
    $("cc").querySelector(".ch").hidden = false;
    $("lg").innerHTML = `<span style="--c:${col}"><i></i>${M[k].l} a week</span><span style="--c:${col}"><i class="ds"></i>Forecast</span><span class="n" style="--c:${col}"><i class="bn"></i>Likely range</span>`;
    const P = R.past,
      N = R.next,
      A = P.concat(N),
      n = A.length,
      p = P.length,
      wide = el.clientWidth - 32,
      sm = wide < 560,
      H = sm ? 230 : 320,
      L = sm ? 36 : 46,
      T = 12,
      B = 28,
      top = Math.max(...P.map((w) => w[k]), ...N.map((w) => w[k].high), 4),
      st = nice(top / 4),
      X = (i) => L + (i * (wide - L - 8)) / (n - 1),
      Y = (v) => H - B - (v / (st * 4)) * (H - T - B),
      pt = (i, v) => `${X(i).toFixed(1)} ${Y(v).toFixed(1)}`,
      last = [p - 1, P[p - 1][k]],
      line = N.map((w, i) => [p + i, w[k].line]),
      ax = (v) => (v >= 1e6 ? `${+(v / 1e6).toFixed(2)}M` : v >= 1e3 ? `${+(v / 1e3).toFixed(1)}K` : String(+v.toFixed(1)));
    let g = [0, 1, 2, 3, 4].map((z) => `<line x1="${L}" x2="${wide - 8}" y1="${Y(z * st)}" y2="${Y(z * st)}" stroke="var(--line)"/><text x="${L - 10}" y="${Y(z * st) + 4}" text-anchor="end" fill="var(--muted)">${ax(z * st)}</text>`).join("");
    const ticks = Math.min(sm ? 4 : 7, n);
    for (let t = 0; t < ticks; t++) {
      const i = Math.round((t * (n - 1)) / (ticks - 1));
      g += `<text x="${X(i)}" y="${H - 6}" text-anchor="${t ? (t === ticks - 1 ? "end" : "middle") : "start"}" fill="var(--muted)">${n > 40 ? day(A[i].start, 1).replace(/^\d+ /, "") : day(A[i].start)}</text>`;
    }
    g += `<path d="M${pt(...last)}${N.map((w, i) => `L${pt(p + i, w[k].high)}`).join("")}${N.map((w, i) => `L${pt(p + N.length - 1 - i, N[N.length - 1 - i][k].low)}`).join("")}Z" fill="${col}" opacity=".12"/>`;
    g += `<line x1="${X(p - 1)}" x2="${X(p - 1)}" y1="${T}" y2="${H - B}" stroke="var(--faint)" stroke-dasharray="2 3"/><text x="${X(p - 1) + (sm ? 0 : 7)}" y="${T + (sm ? -2 : 6)}" fill="var(--muted)"${sm ? ' text-anchor="middle"' : ""}>${sm ? "Now" : `Data to ${day(R.through)}`}</text>`;
    g += `<path d="${P.map((w, i) => (i ? "L" : "M") + pt(i, w[k])).join("")}" fill="none" stroke="${col}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
    g += `<path d="M${pt(...last)}${line.map((q) => `L${pt(...q)}`).join("")}" fill="none" stroke="${col}" stroke-width="2" stroke-dasharray="5 5" stroke-linejoin="round" stroke-linecap="round"/>`;
    el.innerHTML = `<svg data-live width="${wide}" height="${H}" role="img" aria-label="${M[k].l} so far and forecast"><g>${g}</g><g class="cur" opacity="0"><line y1="${T}" y2="${H - B}" stroke="var(--ink-2)" stroke-opacity=".45"/><circle r="4.5" fill="${col}" stroke="#fff" stroke-width="2"/></g></svg>`;
    const v = el.firstChild,
      c = v.querySelector(".cur");
    v.onpointermove = (e) => {
      const r = v.getBoundingClientRect(),
        i = Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left - L) / (wide - L - 8)) * (n - 1)))),
        w = A[i],
        f = i >= p,
        q = f ? w[k].line : w[k];
      c.setAttribute("opacity", 1);
      c.setAttribute("transform", `translate(${X(i)} 0)`);
      c.querySelector("circle").setAttribute("cy", Y(q));
      K.showTip(`<div class="h"><span>${span(w.start, w.end)}</span><span>${f ? "Forecast" : ""}</span></div><div class="g"><i style="background:${col}"></i><span>${M[k].l}</span><b>${num(q)}</b><s></s>${f ? `<i></i><span>Range</span><b>${num(w[k].low)} to ${num(w[k].high)}</b><s></s>` : ""}</div>`, r.left + X(i), r.top + 10, 1);
    };
    v.onpointerleave = () => {
      K.hideTip();
      c.setAttribute("opacity", 0);
    };
    $("how").innerHTML = `<span>${
      x.yearly
        ? `Made from ${num(x.days)} days. Half of it follows the same dates last year, half follows the last 28 days with the pattern of the week. One year is a short history for a yearly pattern.`
        : `Made from ${num(x.days)} days: the trend of all weeks, the newest counting most, and the pattern of the week from the last 12 weeks. A yearly pattern joins once there are 13 months.`
    }${R.of.kind === "topic" ? " Google hides rare queries, so a topic counts only the ones it names." : ""}</span>`;
    tools($("cc"), "Forecast", () =>
      save(`${site}-forecast-${k}.csv`, [["week from", "week to", k, "forecast", "low", "high"]].concat(P.map((w) => [w.start, w.end, w[k], "", "", ""]), N.map((w) => [w.start, w.end, "", w[k].line, w[k].low, w[k].high]))),
    );
  }
  function byMonth() {
    const el = $("months"),
      k = metric(),
      other = k === "clicks" ? "impressions" : "clicks",
      x = m(),
      two = !R.metrics[other].why;
    el.hidden = !!x.why;
    if (x.why) return;
    const old = R.months.filter((r) => r.last_year[k] != null).length > R.months.length / 2;
    el.className = `card${R.months.length > 8 ? " full" : ""}`;
    el.innerHTML = `<div class="ch"><h3>Month by month</h3><span class="sp"></span><span class="tools"></span></div><div class="bd"><table class="mt"><thead><tr><th scope="col">Month</th><th scope="col" class="c">${M[k].l}</th><th scope="col" class="rg">Range</th>${old ? '<th scope="col" class="c hs">Last year</th>' : ""}${two ? `<th scope="col" class="c hs ot">${M[other].l}</th>` : ""}</tr></thead><tbody>${R.months
      .map((r) => `<tr><td>${monthName(r)}</td><td class="x">${num(r[k].line)}</td><td class="r">${num(r[k].low)} to ${num(r[k].high)}</td>${old ? `<td class="r hs">${num(r.last_year[k])}</td>` : ""}${two ? `<td class="r hs ot">${num(r[other].line)}</td>` : ""}</tr>`)
      .join("")}</tbody></table></div>`;
    tools(el, "Month by month", () =>
      save(`${site}-forecast-months.csv`, [["from", "to", "clicks", "clicks low", "clicks high", "impressions", "impressions low", "impressions high"]].concat(R.months.map((r) => [r.start, r.end].concat(["clicks", "impressions"].flatMap((q) => (r[q] ? [r[q].line, r[q].low, r[q].high] : ["", "", ""])))))),
    );
  }
  function tested() {
    const el = $("check"),
      x = m();
    el.hidden = !!x.why;
    if (!x.why && !x.check) $("months").classList.add("full");
    if (x.why || !x.check) return (el.hidden = true);
    const c = x.check,
      g = c.guesses,
      rows = [
        ["What happened", c.truth, "var(--p)", ""],
        ["This forecast", g.ours.total, "var(--p300)", g.ours.off],
        ["Last 28 days again", g.repeat.total, "var(--p160)", g.repeat.off],
      ].concat(g.last_year ? [["Same days last year", g.last_year.total, "var(--p160)", g.last_year.off]] : []),
      mx = Math.max(...rows.map((r) => r[1]), 1),
      best = Object.entries(g).sort((a, b) => a[1].off - b[1].off)[0][0];
    el.className = `card${R.months.length > 8 ? " full" : ""}`;
    el.innerHTML = `<div class="ch"><h3>Tested on the last 90 days</h3>${info("The last 90 days were left out, a forecast was made from the days before, then compared with what happened")}</div><div class="ck"><p>Made on ${day(c.from, 1)} from ${num(c.days)} days, the forecast ${
      g.ours.off < 0.005 ? "would have been right" : `would have been ${Math.round(100 * g.ours.off)}% too ${g.ours.total > c.truth ? "high" : "low"}`
    }. ${best === "ours" ? "It was closer than the simple guesses." : `${best === "repeat" ? "Repeating the last 28 days" : "Copying last year"} was closer this time.`} ${c.inside ? "The real number was inside the range." : "The real number was outside the range."}</p><div class="cb">${rows
      .map(([l, v, col, off]) => `<div><span>${l}</span><span class="b" style="--c:${col};--w:${((62 * v) / mx).toFixed(1)}%"><i></i><b>${num(v)}</b>${off === "" ? "" : `<span class="muted">${Math.round(100 * off)}% off</span>`}</span></div>`)
      .join("")}</div></div>`;
  }

  // what if
  const kw = () => qs.get("kw"),
    grp = () => qs.get("grp") || "";
  function chosen() {
    if (kw()) return { keyword: kw() };
    if (grp()) return { group: grp() };
    if (C && C.keywords.length) return { group: "all" };
    return C && C.top ? { keyword: C.top } : null;
  }
  const named = (w) => (w.keyword ? w.keyword : w.group === "all" ? "All tracked keywords" : ((C.groups.find((g) => String(g.id) === w.group) || {}).name || ""));
  const wordPick = () =>
    finder("Pick a keyword or a group", "queries", (r, g) => K.set(r ? { kw: r.label, grp: null } : { kw: null, grp: g }), (C.keywords.length ? [["all", "All tracked keywords", C.keywords.length]] : []).concat(C.groups.filter((g) => g.keywords).map((g) => [g.id, g.name, g.keywords])).map(([id, l, n]) => `<button type="button" data-g="${id}">${ico("folder")}<span class="t">${esc(l)}</span><span class="muted">${num(n)} ${n === 1 ? "keyword" : "keywords"}</span></button>`).join(""));
  async function what() {
    if (!C) return;
    const el = $("wi"),
      w = chosen(),
      me = ++wrun;
    if (!el.querySelector(".wf"))
      el.innerHTML = `<div class="ch"><h3>What if a keyword moves up</h3>${info("Clicks now, plus the difference in your own CTR between the two positions. It counts the same impressions as now")}</div><div class="wc"><button class="pill" type="button" id="w-k" data-ic="search"></button><div class="po"><span class="muted">moves to position</span><div id="w-to" role="group" aria-label="Position"></div></div></div><div class="wf"><div id="w-a"></div><div class="ra" id="w-r"></div></div>`;
    $("w-k").innerHTML = `${ico(w && w.group ? "folder" : "search")}<span class="t" style="max-width:min(300px,56vw)">${esc(w ? named(w) : "Pick a keyword")}</span>${ico("chevronDown")}`;
    $("w-k").onclick = wordPick;
    seg($("w-to"), TO.map((n) => [n, String(n)]), to(), (n) => K.set({ to: +n === 3 ? null : n }));
    if (!w) {
      $("w-a").innerHTML = empty("Pick a keyword to see the likely clicks", '<button class="pill" type="button" id="w-p">Pick a keyword</button>');
      $("w-p").onclick = wordPick;
      $("w-r").hidden = true;
      return;
    }
    if (W) $("w-a").classList.add("old");
    else $("w-a").innerHTML = skel(6);
    let r;
    try {
      r = await sapi("forecast/what-if/", { ...w, to: to() }, { state: false });
    } catch (e) {
      if (me === wrun) {
        $("w-a").classList.remove("old");
        K.failed($("w-a"), e, what);
      }
      return;
    }
    if (me !== wrun) return;
    W = r;
    $("w-a").classList.remove("old");
    rates(r);
    if (!r.total_rows) return ($("w-a").innerHTML = empty("Nobody saw your site for this in the last 28 days, so there is nothing to work from"));
    const more = r.likely - r.clicks;
    $("w-a").innerHTML = `<div class="wk"><div><div class="l">Clicks now</div><strong>${num(r.clicks)}</strong></div><div><div class="l">Likely clicks</div><strong>${num(r.likely)}</strong></div><div><div class="l">Extra in 28 days</div><strong class="${more ? "up" : ""}">${more ? "+" : ""}${num(more)}</strong></div></div><table class="wi"><thead><tr><th scope="col">Keyword</th><th scope="col" class="c">Position</th><th scope="col" class="c p2">Impressions</th><th scope="col" class="c">Clicks</th><th scope="col" class="c">Likely</th></tr></thead><tbody>${r.rows
      .slice(0, 10)
      .map((q) => `<tr><td><a class="t" href="${esc(go(`keyword/?${new URLSearchParams({ q: q.query })}`))}" title="${esc(q.query)}">${esc(q.query)}</a></td><td>${q.position.toFixed(1)}</td><td class="p2">${num(q.impressions)}</td><td>${num(q.clicks)}</td><td class="${q.likely > q.clicks ? "up" : "z"}">${num(q.likely)}</td></tr>`)
      .join("")}</tbody></table><div class="cf"><span class="ct">${[r.total_rows > 10 ? `10 of ${num(r.total_rows)} keywords` : "", r.there ? `${num(r.there)} already at ${r.to} or better` : "", r.unseen ? `${num(r.unseen)} nobody saw` : "", `${span(r.start, r.end)}, 28 days`].filter(Boolean).join(". ")}</span></div>`;
  }
  function rates(r) {
    const el = $("w-r"),
      top = r.rates.slice(0, 10),
      mx = Math.max(...top.map((p) => p.rate), 0.001);
    el.hidden = false;
    el.innerHTML = `<h4>Your CTR by position${info("Clicks out of impressions in the last 3 months, your own name left out.|Positions where few people saw you lean on the usual CTR for Google")}</h4><ol>${top
      .map((p) => `<li${p.position === r.to ? ' class="on"' : ""} data-tip="${num(p.impressions)} impressions${p.own ? "" : ", mostly the usual CTR"}">${p.position}<span style="--w:${((100 * p.rate) / mx).toFixed(1)}%"></span><b>${pc(p.rate)}</b></li>`)
      .join("")}</ol><div style="margin-top:12px"><a class="lk" href="${esc(go("opportunities/ctr/"))}">See it against the usual CTR</a></div>`;
  }

  const LOW = ["kp", "months", "check"];
  async function all() {
    const me = ++run;
    bar();
    [...LOW, "plot"].forEach((i) => $(i).classList.toggle("old", !!R));
    let r;
    try {
      r = await sapi("forecast/", { of: of() || null, ahead: ahead() }, { state: false });
    } catch (e) {
      if (me !== run) return;
      LOW.forEach((i) => ($(i).hidden = true));
      $("how").hidden = true;
      $("cc").querySelector(".ch").hidden = true;
      $("plot").classList.remove("old");
      K.failed($("plot"), e, all);
      if (e.status === 404 && of()) $("plot").querySelector(".em").insertAdjacentHTML("beforeend", '<button class="pill" type="button" data-all>Show the whole site</button>');
      R = null;
      return;
    }
    if (me !== run) return;
    R = r;
    bar();
    paint();
  }
  function paint() {
    LOW.forEach((i) => $(i).classList.remove("old"));
    if (!R.through) {
      [...LOW, "how", "fb", "wi"].forEach((i) => ($(i).hidden = true));
      $("cc").querySelector(".ch").hidden = true;
      $("plot").classList.remove("old");
      $("plot").innerHTML = K.nodata("google", true);
      return;
    }
    $("sub").textContent = `${R.of.kind === "site" ? "" : `${R.of.label === "/" ? "Home page" : R.of.label}, `}next ${months(ahead())}, to ${day(R.end, 1)}`.replace(/^n/, "N");
    $("kp").hidden = !!(R.metrics.clicks.why && R.metrics.impressions.why);
    numbers();
    draw();
    byMonth();
    tested();
  }
  $("plot").addEventListener("click", (e) => {
    const a = e.target.closest("[data-ah]");
    if (a) K.set({ ahead: +a.dataset.ah === 3 ? null : a.dataset.ah });
    if (e.target.closest("[data-all]")) K.set({ of: null });
    if (e.target.closest("[data-im]")) K.set({ m: "impressions" });
  });
  K.on((ch) => {
    const k = Object.keys(ch);
    if (!k.length) return;
    if (k.every((x) => ["kw", "grp", "to"].includes(x))) return what();
    if (R && R.through && k.every((x) => x === "m")) return bar(), paint();
    all();
  });
  K.resize(() => R && R.through && draw());
  $("kp").className = "kp four";
  $("kp").innerHTML = skel(4, "kpi");
  $("plot").innerHTML = skel(0, "chart");
  K.hold(["months", "check"], 5);
  K.hold(["wi"], 8);
  K.fresh();
  all();
  sapi("forecast/choices/", {}, { state: false })
    .then((c) => {
      C = c;
      bar();
      $("wi").innerHTML = "";
      what();
    })
    .catch((e) => K.failed($("wi"), e, () => location.reload()));
})();
