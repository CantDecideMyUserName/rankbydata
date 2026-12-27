(function () {
  const { $, M, esc, num, day, mid, ico, info, fav, api, all, go, delta, toast, skel, empty } = K;
  const { showTip, hideTip } = K;
  const { taskName, ownPage, doing, inOrder } = K;
  const SHOW = 5,
    CARDS = { lead: "", fix: "Then these", sites: "Sites", also: "Also" };
  const span = (r) =>
      `${r.start.slice(0, 7) === r.end.slice(0, 7) ? +r.start.slice(8, 10) : day(r.start)} to ${day(r.end)}`,
    sign = (n) => (n > 0 ? "+" : n < 0 ? "−" : "") + num(Math.abs(n)),
    plural = (n, w) => `${num(n)} ${w}${n === 1 ? "" : "s"}`,
    name = (s) => (s === "/" ? "Home page" : s),
    week = (c) => ({ range: "custom", start: c.range.start, end: c.range.end, cmp: "prev" }),
    to = (p, d, x) => go(p + (x ? `?${new URLSearchParams(x)}` : ""), d);
  // phones: only the last part
  const addr = (t) => {
    const m = innerWidth <= 860 && /\/([^/]+\/?)$/.exec(t);
    return m ? `<span class="t">${esc(m[1])}</span>` : mid(name(t));
  };
  let T = null,
    // things to look at, one at a time
    Q = [],
    at = 0;

  // two weeks, the last one coloured
  function trend(c) {
    const p = c.series.prev || [],
      v = p.concat(c.series.cur).map((q) => q || 0),
      n = v.length,
      k = p.length,
      hi = Math.max(...v, 1),
      x = (i) => ((140 * i) / (n - 1)).toFixed(1),
      y = (q) => (29 - (26 * q) / hi).toFixed(1),
      path = (a, b) =>
        v
          .slice(a, b)
          .map((q, i) => `${(i ? "L" : "M") + x(a + i)} ${y(q)}`)
          .join(""),
      s = 'fill="none" vector-effect="non-scaling-stroke" stroke-linejoin="round"';
    if (n < 2) return "";
    return `<svg class="tr" viewBox="0 0 140 32" preserveAspectRatio="none" aria-hidden="true"><path d="${path(k, n)}L140 31L${x(k)} 31Z" fill="var(--p)" opacity=".08"/><path d="${path(0, k + 1)}" ${s} stroke="var(--faint)" stroke-width="1.5"/><path d="${path(k, n)}" ${s} stroke="var(--p)" stroke-width="2"/></svg>`;
  }
  const head = (id, right) => `<div class="ch"><h3>${CARDS[id]}</h3><span class="sp"></span>${right || ""}</div>`,
    who = (d) => `${fav(d)}<span class="t">${esc(K.nm(d))}</span>`,
    out = (href) => (/^https?:/.test(href) ? ' target="_blank" rel="noopener"' : "");

  function numbers() {
    const n = T.counts;
    $("sub").textContent =
      n.with_data === n.sites
        ? `${plural(n.sites, "site")}, data to ${day(T.through)}`
        : `${num(n.with_data)} of ${plural(n.sites, "site")} have data, to ${day(T.through)}`;
  }

  function queue() {
    const tasks = T.fix
      .flatMap((g) => g.items.map((i) => ({ kind: "task", d: g.domain, g, i })))
      .sort((a, b) => (b.i.impact || 0) - (a.i.impact || 0));
    return T.also.connection
      .map((c) => ({ kind: "link", d: c.domain, c }))
      .concat(T.down.map((c) => ({ kind: "drop", d: c.domain, c })), tasks);
  }
  const LEAD = {
    link: (q) => ({
      h: "Google access stopped working",
      p: esc(q.c.message),
      act: `<a class="go" href="${all("account/connections/")}">Fix the connection</a>`,
    }),
    drop: (q) => {
      const c = q.c,
        r = c.reason,
        L = c.pages.rows.slice(0, 3);
      return {
        h: `Lost ${num(-c.diff)} clicks in a week`,
        p: `${num(c.totals.cur.clicks)} clicks from ${span(c.range)}, ${num(c.totals.prev.clicks)} the week before.${r && !r.spread ? ` Most of it is one ${r.kind}.` : ""}`,
        more: L.length
          ? `<div class="lost">${L.map((x) => `<a href="${esc(to("google/", c.domain, { ...week(c), f: x.filter }))}" title="${esc(x.url || x.label)}"><span class="nx">${addr(x.label)}</span><b>${sign(x.change.abs)}</b></a>`).join("")}</div>`
          : "",
        act: `<a class="go" href="${esc(to("today/", c.domain))}">See what changed</a><a class="pill" href="${esc(to("google/", c.domain, week(c)))}">${ico("analytics")}Performance</a>`,
        key: [span(c.range), c.compare && span(c.compare)],
      };
    },
    task: (q) => {
      const i = q.i,
        did = i.status === "done";
      return {
        h: esc(name(taskName(i))),
        p: i.impact ? `Could bring about ${num(i.impact)} more clicks in 28 days` : esc(i.why || ""),
        more: `<ol>${inOrder(i)
          .slice(0, 3)
          .map((s) => `<li><b>${esc(s.title)}</b><span>${esc(s.text)}</span></li>`)
          .join("")}</ol>`,
        act: `<button class="${did ? "pill" : "go"}" type="button" id="ld">${did ? "Undo" : `${ico("check")}Mark as done`}</button>${ownPage(i) ? `<a class="pill" target="_blank" rel="noopener" href="${esc(i.page.key)}">${ico("external")}Open page</a>` : ""}<a class="pill" href="${esc(to("opportunities/", q.d, { task: i.key }))}">${ico("idea")}Details</a>`,
        key: [span(q.g.range), "28 days before"],
        nums: [
          ["Clicks", num(i.clicks)],
          ["Impressions", num(i.impressions)],
          ["Position", i.position == null ? "-" : i.position.toFixed(1)],
        ],
      };
    },
  };
  function lead() {
    const el = $("lead"),
      q = Q[at];
    if (!q) {
      el.className = "card full";
      el.innerHTML = empty("<b>Nothing needs you today</b>", "<span>No site lost clicks and no task is open.</span>");
      return;
    }
    const v = LEAD[q.kind](q);
    el.className = `card full lead${v.key ? "" : " one"}`;
    el.innerHTML = `<div class="a"><div class="tp"><h2>${at ? "Next" : "Start here"}</h2><span class="sp"></span>${
      Q.length > 1
        ? `<button class="ib" type="button" data-go="-1" aria-label="Previous"${at ? "" : " disabled"}>${ico("chevronRight")}</button><span class="ct">${at + 1} of ${num(Q.length)}</span><button class="ib" type="button" data-go="1" aria-label="Next"${at < Q.length - 1 ? "" : " disabled"}>${ico("chevronRight")}</button>`
        : ""
    }</div><a class="do" href="${esc(to("today/", q.d))}">${who(q.d)}</a><h3>${v.h}</h3><p>${v.p}</p>${v.more || ""}<div class="acts">${v.act}</div></div>${
      v.key
        ? `<div class="b"><div class="lg"><span><i></i>Clicks, ${v.key[0]}</span>${v.key[1] ? `<span class="n"><i class="d"></i>${v.key[1]}</span>` : ""}</div><div class="plot" id="lp">${skel(210, "chart")}</div>${v.nums ? `<div class="ns">${v.nums.map(([l, n]) => `<div><span>${l}</span><b>${n}</b></div>`).join("")}</div>` : ""}</div>`
        : ""
    }`;
    el.querySelectorAll("[data-go]").forEach(
      (b) =>
        (b.onclick = () => {
          at += +b.dataset.go;
          lead();
          const again = el.querySelector(`[data-go="${b.dataset.go}"]`);
          (again.disabled ? el.querySelector("[data-go]:not(:disabled)") : again).focus({ preventScroll: true });
        }),
    );
    if ($("ld")) $("ld").onclick = () => tick(q, $("ld"));
    plot();
  }
  async function plot() {
    const q = Q[at],
      n = at;
    if (!q || !$("lp")) return;
    if (q.kind === "drop")
      q.v = {
        buckets: q.c.buckets,
        prevBuckets: q.c.prev_buckets,
        cur: { clicks: q.c.series.cur },
        prev: { clicks: q.c.series.prev },
      };
    if (!q.v)
      try {
        const r = await api(
          `s/${encodeURIComponent(q.d)}/chart/?${new URLSearchParams({ range: "custom", start: q.g.range.start, end: q.g.range.end, cmp: "prev", f: q.i.filter })}`,
        );
        q.v = {
          buckets: r.buckets,
          prevBuckets: r.prev_buckets,
          cur: r.series.cur,
          prev: r.compare ? r.series.prev : null,
        };
      } catch (e) {
        if (n === at && $("lp")) $("lp").innerHTML = empty(esc(e.message));
        return;
      }
    if (n !== at || !$("lp")) return;
    // as tall as the text beside it
    $("lp").innerHTML = "";
    const h = innerWidth > 860 ? Math.min(340, Math.max(200, $("lp").clientHeight - 10)) : 200;
    K.chart($("lp"), { ...q.v, metrics: ["clicks"], updates: T.also.updates, h });
  }

  // tasks of every site, best first
  function drawFix() {
    const L = Q.filter((q) => q.kind === "task" && q !== Q[0]);
    $("fix").innerHTML = `${head("fix", `<span class="muted cx">Extra clicks ${info("Estimate for 28 days.|The two best tasks of each site.")}</span>`)}${
      L.length
        ? L.slice(0, SHOW)
            .map((q) => {
              const t = name(taskName(q.i)),
                did = q.i.status === "done";
              return `<div class="it${did ? " did" : ""}"><button class="ck" data-n="${Q.indexOf(q)}" aria-pressed="${did}" aria-label="Mark as done: ${esc(t)}" data-tip="${did ? "Undo" : "Mark as done"}">${ico("check")}</button><button class="op" type="button" data-see="${Q.indexOf(q)}" title="${esc(q.i.title)}"><span class="nx">${addr(taskName(q.i))}</span><span class="dg2">${esc(doing(q.i))}</span></button><span class="fw0" data-tip="${esc(K.nm(q.d))}">${fav(q.d)}</span><span class="n x">${q.i.impact ? sign(q.i.impact) : "-"}</span></div>`;
            })
            .join("")
        : empty("No other tasks")
    }${L.length ? '<div class="cf"><button class="lk" type="button" data-all>All tasks</button></div>' : ""}`;
  }
  async function tick(q, b) {
    const i = q.i,
      on = i.status !== "done",
      items = `s/${encodeURIComponent(q.d)}/opps/action/items/`,
      first = b.id === "ld";
    b.disabled = true;
    hideTip();
    try {
      if (on) {
        const r = await api(items, { body: { kind: i.kind, key: i.key, status: "done" } });
        Object.assign(i, { id: r.item.id, status: "done" });
      } else {
        await api(`${items}${i.id}/`, { method: "DELETE" });
        Object.assign(i, { id: null, status: "todo" });
      }
      q.g.todo += on ? -1 : 1;
      K.todo.sync(q.d, i);
      toast(on ? "Marked as done" : "Back in the tasks");
    } catch (x) {
      toast(x.message, 1);
    }
    if (first || Q[at] === q) lead();
    drawFix();
    drawSites();
    const again = first ? $("ld") : $("fix").querySelector(`[data-n="${Q.indexOf(q)}"]`);
    if (again) again.focus({ preventScroll: true });
    hideTip();
  }
  // ticked in the list below
  K.ticked = (d, item, by) => {
    const g = T.fix.find((x) => x.domain === d),
      q = Q.find((x) => x.kind === "task" && x.d === d && x.i.key === item.key && x.i.kind === item.kind);
    if (g) g.todo += by;
    if (q && item.status === "dismissed") {
      const on = Q[at];
      Q = Q.filter((x) => x !== q);
      at = on === q ? Math.min(at, Math.max(0, Q.length - 1)) : Q.indexOf(on);
      lead();
    } else if (q) {
      Object.assign(q.i, { id: item.id, status: item.status });
      if (q === Q[at]) lead();
    }
    drawFix();
    drawSites();
  };
  $("fix").onclick = (e) => {
    if (e.target.closest("[data-all]")) return $("todo").scrollIntoView({ block: "start" });
    const c = e.target.closest(".ck"),
      s = e.target.closest("[data-see]");
    if (c && !c.disabled) tick(Q[c.dataset.n], c);
    if (s) {
      at = +s.dataset.see;
      lead();
      scrollTo({ top: 0, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    }
  };

  // biggest drops first
  function drawSites() {
    const L = T.down.concat(T.same, T.up.slice().sort((a, b) => b.diff - a.diff)),
      todo = Object.fromEntries(T.fix.map((g) => [g.domain, g.todo])),
      why = (c) => {
        const r = c.diff < 0 && c.reason;
        return !r ? "" : r.spread ? `Spread over ${num(r.total)} ${r.kind === "page" ? "pages" : "queries"}` : `Most on ${name(r.label)}`;
      };
    $("sites").innerHTML = `${head("sites", `<a class="lk" href="${all("sites/")}">All sites</a>`)}${
      L.length
        ? `<div class="g1 h"><span></span><span>Last 14 days</span><span>Clicks</span><span>Change</span><span>To do</span></div>${L.slice(0, SHOW)
            .map(
              (c) =>
                `<div class="g1 r" data-live data-d="${esc(c.domain)}"><a class="do" href="${esc(to("today/", c.domain))}">${fav(c.domain)}<span class="t">${esc(K.nm(c.domain))}${why(c) ? `<small title="${esc(c.reason.label || "")}">${esc(why(c))}</small>` : ""}</span></a><span class="tw">${trend(c)}</span><span class="n now">${num(c.totals.cur.clicks)}</span><span class="n cg">${c.totals.prev ? `<b>${sign(c.diff)}</b>${delta(c.totals.cur.clicks, c.totals.prev.clicks, "clicks")}` : '<span class="muted">New</span>'}</span>${todo[c.domain] ? `<a class="lk td" href="${esc(to("opportunities/", c.domain))}">${num(todo[c.domain])}</a>` : '<span class="muted td">-</span>'}</div>`,
            )
            .join("")}`
        : empty("<b>No data yet</b>", "<span>Two full weeks of clicks are needed to compare.</span>")
    }`;
  }

  // one line for each kind
  function drawAlso() {
    const A = T.also,
      rows = [],
      row = (icon, label, L, item, rest) =>
        L.length &&
        rows.push(
          `<div class="al"><span>${ico(icon)}${label}</span><div>${L.slice(0, 4).map(item).join("")}${L.length > 4 ? `<a class="ln" href="${esc(rest)}">${num(L.length - 4)} more</a>` : ""}</div></div>`,
        ),
      link = (href, d, text) => `<a href="${esc(href)}"${out(href)}>${d ? who(d) : ""}<span class="muted">${text}</span></a>`,
      many = (icon, label, L, text, href) =>
        row(icon, label, L.length ? [L] : [], (x) => `<a href="${esc(href)}"><span class="t">${x.length === 1 ? esc(K.nm(x[0])) : plural(x.length, "site")}</span><span class="muted">${text}</span></a>`);
    row(
      "alert",
      "Alerts",
      A.alerts,
      (a) =>
        link(
          to("alerts/", a.domain),
          a.domain,
          `${esc(a.kind === "site" ? "whole site" : name(a.label))}, ${esc((M[a.metric] || { l: a.metric }).l.toLowerCase())} ${delta(a.after, a.before, a.metric === "position" ? "pos" : "pct")}`,
        ),
      all("alerts/"),
    );
    row(
      "refresh",
      "Google update",
      A.updates,
      (u) =>
        `<a href="${esc(/^https?:/.test(u.url) ? u.url : "#")}"${out(u.url)}><span class="t">${esc(u.name)}</span><span class="muted">${u.end ? span(u) : `running since ${day(u.start)}`}</span></a>`,
    );
    row("indexing", "Left Google", A.left_google, (x) => link(to("indexing/", x.domain), x.domain, plural(x.total, "page")), all("sites/"));
    row(
      "indexing",
      "Not on Google",
      A.not_in_google,
      (x) => link(to("indexing/", x.domain), x.domain, `${num(x.total)} of ${num(x.checked)} pages checked`),
      all("sites/"),
    );
    row(
      "calendar",
      "Old data",
      A.no_new_data,
      (x) => link(to("today/", x.domain), x.domain, x.now ? "getting new data" : `to ${day(x.through)}`),
      all("sites/"),
    );
    many("plug", "Not connected", A.not_connected, "connect to Google", all("account/connections/"));
    many("sites", "Waiting for first data", A.no_data, "get data", all("sites/"));
    $("also").hidden = !rows.length;
    $("also").innerHTML = head("also") + rows.join("");
  }

  // old sites are synced one by one
  async function renew() {
    let any = false;
    const of = (d) => `s/${encodeURIComponent(d)}/fresh/`;
    for (const x of T.also.no_new_data.slice(0, 10)) {
      try {
        if (!(await api(`${of(x.domain)}?source=google`)).due) continue;
        await api(of(x.domain), { body: { source: "google" } });
        x.now = true;
        drawAlso();
        let r;
        do {
          await new Promise((ok) => setTimeout(ok, 4000));
          r = await api(`${of(x.domain)}?source=google`);
        } while (r.running);
        x.now = false;
        any = any || r.through !== x.through;
        x.through = r.through;
        drawAlso();
      } catch (e) {
        x.now = false;
      }
    }
    if (any && !document.querySelector("dialog[open]")) {
      toast("New data is in");
      load(1);
    }
  }

  const show = (on) => {
    Object.keys(CARDS).forEach((id) => ($(id).hidden = !on));
    $("none").hidden = on;
  };
  const stop = (text, act) => {
    show(false);
    $("sub").textContent = "";
    $("none").innerHTML = empty(text, act);
  };
  async function load(again) {
    if (!again) {
      show(true);
      $("sub").innerHTML = "&nbsp;";
      Object.keys(CARDS).forEach((id) => {
        $(id).innerHTML = id === "lead" ? `<div class="wait0">${skel(300, "chart")}</div>` : head(id) + skel({ fix: 6, sites: 6, also: 3 }[id]);
      });
    }
    try {
      T = await api("today/");
    } catch (e) {
      stop(esc(e.message), '<button class="pill" id="again">Try again</button>');
      $("again").onclick = () => load();
      return;
    }
    const n = T.counts;
    if (!n.sites) return stop("<b>No sites yet</b>", `<span>Pick your first one from Search Console.</span><a class="go" href="${all("setup/")}">Add site</a>`);
    if (!n.with_data)
      return stop(
        T.also.no_data.length
          ? "<b>No data yet</b>"
          : "<b>Google is not connected</b>",
        T.also.no_data.length
          ? `<span>${plural(T.also.no_data.length, "site")} waiting for first data</span><a class="pill" href="${all("sites/")}">Get data</a>`
          : `<span>${plural(n.sites, "site")} without data from Google</span><a class="pill" href="${all("setup/")}">Connect Google</a>`,
      );
    Q = queue();
    at = 0;
    numbers();
    lead();
    drawFix();
    drawSites();
    drawAlso();
    K.todo.start();
    if (!again) renew();
  }
  document.querySelector(".wrap").addEventListener("pointermove", (e) => {
    const r = e.target.closest(".r[data-live]"),
      v = r && r.querySelector(".tr");
    if (!v) return;
    const q = v.getBoundingClientRect();
    if (e.clientX < q.left - 3 || e.clientX > q.right + 3) return hideTip();
    const c = T.down.concat(T.same, T.up).find((s) => s.domain === r.dataset.d),
      B = c.prev_buckets.concat(c.buckets),
      V = c.series.prev.concat(c.series.cur),
      i = Math.max(0, Math.min(V.length - 1, Math.round(((e.clientX - q.left) / q.width) * (V.length - 1)))),
      x = q.left + (q.width * i) / (V.length - 1);
    showTip(
      K.card({ title: K.when(B[i]), rows: [{ c: "var(--p)", l: "Clicks", v: num(V[i]) }] }),
      x,
      q.top,
      0,
      q.height,
    );
    K.hair(q, x);
  });
  K.resize(plot);
  load();
  K.importing((r, more) => more && load(1));
})();
