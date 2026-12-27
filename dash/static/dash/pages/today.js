(function () {
  const { $, esc, num, day, path, mid, ico, info, M, delta, site, sapi, go, all, seg, chart, kpis, stat } = K;
  const { drawer, dialog, tools, save, toast, skel, empty, ownPage, taskName, inOrder, doing } = K;
  const MS = ["clicks", "impressions", "ctr", "position"],
    OFF = { state: false },
    TAG = "From Opportunities: ",
    VERB = {
      striking: "Answer queries",
      cannibal: "Pick one page",
      decay: "Update page",
      ctr: "Rewrite title",
      lowvalue: "Improve or remove",
    },
    EFF = { low: "Low", medium: "Medium", high: "High" },
    PAGES = ["decay", "lowvalue"];
  const span = (r) =>
      `${r.start.slice(0, 7) === r.end.slice(0, 7) ? +r.start.slice(8) : day(r.start)} to ${day(r.end)}`,
    minus = (n) => (n < 0 ? "−" : n > 0 ? "+" : "") + num(Math.abs(n)),
    pos = (v) => (v == null ? "-" : v.toFixed(1)),
    nth = (n, one) => `${num(n)} ${one}${n === 1 ? "" : "s"}`,
    star = (r) =>
      r.priority ? `<span class="mk0" data-tip="Starred, or in a starred topic or section">${ico("star")}</span>` : "",
    badge = (p) =>
      p == null
        ? ""
        : `<span class="rb ${p < 3.5 ? "a" : ""}" data-tip="Average rank ${Math.round(p)}"><span class="sr">Rank </span>${Math.round(p)}</span>`,
    link = (text, href, id) => `<a class="lk"${id ? ` id="${id}"` : ""} href="${esc(href)}">${text}</a>`,
    google = (q) => `https://www.google.com/search?q=${encodeURIComponent(q)}&pws=0`;
  // phones: only the last part
  const addr = (s) => {
    if (s === "/") return '<span class="t">Home page</span>';
    const m = innerWidth <= 860 && /\/([^/]+\/?)$/.exec(s);
    return m ? `<span class="t">${esc(m[1])}</span>` : mid(s);
  };
  let T = null,
    score = null,
    tab = "pages",
    shown = 0;

  const card = (id, title, tip, right, n) => {
    $(id).innerHTML =
      `<div class="ch"><h3>${title}</h3>${tip ? info(tip) : ""}<span class="vd"></span><span class="sp"></span>${right || ""}</div><div class="bd">${skel(n)}</div><div class="cf" hidden></div>`;
  };
  const fill = (id, html) => ($(id).querySelector(".bd").innerHTML = html),
    foot = (id, html) => {
      const cf = $(id).querySelector(".cf");
      cf.hidden = !html;
      cf.innerHTML = html || "";
      return cf;
    };

  const TREND = { growing: ["up", "Growing"], steady: ["flat", "Steady"], falling: ["down", "Falling"] },
    word = (t) => (TREND[t] ? `<span class="dl ${TREND[t][0]}">${TREND[t][1]}</span>` : "");
  // what the score is made of
  function behind(tile) {
    const s = score,
      st = s.starred,
      odd = s.days_evened_out;
    K.showTip(
      K.card({
        title: s.now == null ? "No score yet" : `Score ${s.now} of 100`,
        vs: s.before == null ? "" : `${s.before} four weeks earlier`,
        none: s.reason,
        rows: s.lengths
          .map((x) => ({ l: x.name, v: x.percent == null ? "-" : `${x.percent}%`, w: x.note || `${num(x.clicks)} of ${num(x.best)} clicks` }))
          .concat(s.now == null ? [] : { sum: true, l: "Starred page groups", v: st.now == null ? "-" : num(st.now), w: st.now == null ? st.reason : TREND[st.trend][1] }),
      }) +
        (s.now == null
          ? ""
          : `<p class="tip-n sn">Google clicks against the best level this site has held${s.same_weeks_last_year ? ", for the same weeks of the year" : ""}.${odd ? ` ${nth(odd, "unusual day")} evened out.` : ""}</p>`),
      ...(({ left, top, width, height }) => [left + width / 2, top, 0, height])(tile.getBoundingClientRect()),
    );
  }
  function numbers() {
    const { cur, prev } = T.totals;
    kpis(
      $("kp"),
      MS.map((k) => [
        M[k].l,
        M[k].s(cur[k]),
        prev ? delta(cur[k], prev[k], k) : "",
        k === "position" ? "Average rank, 1 is best" : "",
      ]).concat([[`${ico("sparkline")}Score`, score && score.now != null ? score.now : "-", score ? word(score.trend) || '<span class="dl flat">Not yet</span>' : ""]]),
    );
    if (!score) return;
    const tile = $("kp").lastElementChild;
    Object.assign(tile, { tabIndex: 0, onpointerenter: () => behind(tile), onfocus: () => behind(tile), onclick: () => behind(tile), onpointerleave: K.hideTip });
    tile.dataset.live = "";
    tile.setAttribute("aria-label", `Score ${score.now == null ? `not counted yet. ${score.reason}` : `${score.now} of 100, ${score.trend}. ${score.lengths.map((x) => `${x.name} ${x.percent == null ? x.note : `${x.percent}% of its best`}`).join(". ")}`}`);
    tile.setAttribute("role", "group");
  }

  function plot() {
    const c = T.chart,
      n = c.buckets.length - 1;
    chart($("plot"), {
      buckets: c.buckets,
      prevBuckets: c.prev_buckets,
      cur: c.series.cur,
      prev: c.comparable ? c.series.prev : null,
      metrics: ["clicks"],
      updates: T.updates,
      notes: T.notes.filter((x) => x.date >= c.range.start),
      h: innerWidth < 700 ? 190 : 210,
      onNote: noteBox,
    });
    // shade the last week
    const svg = $("plot").firstChild,
      g = svg.querySelector("line"),
      at = (k) => +g.getAttribute(k),
      X = (i) => at("x1") + (i * (at("x2") - at("x1"))) / n,
      a = c.buckets.findIndex((b) => b.start === T.week.start),
      b = c.buckets.findIndex((q) => q.start === T.week.end);
    if (a >= 0 && b > a) {
      const r = document.createElementNS("http://www.w3.org/2000/svg", "rect");
      Object.entries({
        x: X(a),
        y: 10,
        width: X(b) - X(a),
        height: Math.max(0, svg.height.baseVal.value - 38),
        fill: "var(--p)",
        opacity: ".07",
      }).forEach(([k, v]) => r.setAttribute(k, v));
      g.before(r);
    }
    $("lg").innerHTML =
      `<span style="--c:${M.clicks.c}"><i></i>Clicks</span>${c.comparable ? `<span class="n"><i class="d"></i>${span(c.compare)}</span>` : ""}<span class="n wk"><i class="w"></i>Last 7 days</span>`;
    tools($("cc"), "Daily clicks", () =>
      save(
        `${site}-daily-clicks.csv`,
        [["date", ...MS]].concat(c.buckets.map((q, i) => [q.start, ...MS.map((k) => c.series.cur[k][i])])),
      ),
    );
  }
  const noteBox = (n) =>
    dialog(
      "nt",
      "sm",
      `<div class="fm"><div><h3>${esc(n.title)}</h3><span class="muted">${day(n.date, 1)}</span></div>${n.description && !n.description.startsWith(TAG) ? `<p>${esc(n.description)}</p>` : ""}<div class="end"><a class="pill" href="${go("notes/")}">All notes</a><button class="pill" data-close>Close</button></div></div>`,
    );

  // biggest drops
  const home = (s) => (s === "/" ? "Home page" : s),
    name = (r) => (r.url ? home(path(r.url)) : r.label),
    pct = (r) => (r.prev.clicks >= 5 && r.change.pct != null ? `−${Math.round(Math.abs(r.change.pct))}%` : "");
  function drops() {
    const el = $("drops"),
      D = T.drops,
      r = D[tab],
      vd = el.querySelector(".vd");
    seg(
      el.querySelector("[role=group]"),
      [
        ["pages", "Pages"],
        ["queries", "Queries"],
      ],
      tab,
      (k) => {
        tab = k;
        drops();
      },
    );
    vd.innerHTML = "";
    foot("drops", "");
    const no = D.unavailable || r.unavailable;
    if (no) return fill("drops", empty(esc(no.message)));
    if (!r.rows.length) return fill("drops", `<div class="em">${ico("check")}<b>No drops</b><span>Nothing lost clicks this week.</span></div>`);
    const { drop_pct: p, min_clicks: m } = D.limits,
      mx = -r.rows[0].change.abs || 1;
    vd.innerHTML = `<span class="lb p">${r.big ? `${num(r.big)} down ${p}% or more` : "No big drops"}${info(`Down ${p}% or more, from ${m} clicks or more.|Same limits as Alerts.`)}</span>`;
    fill(
      "drops",
      `<div class="ls"><div class="hd"><span></span><span data-tip="${span(T.week)}">Clicks</span><span data-tip="${span(T.before)}">Before</span><span>Change</span></div>${r.rows
        .map(
          (q, i) =>
            `<button class="rw" data-i="${i}"><span class="nm" title="${esc(q.url || q.label)}" style="--w:${((-100 * q.change.abs) / mx).toFixed(1)}%">${addr(name(q))}${tab === "queries" ? badge(q.cur.position) : ""}${star(q)}</span><span class="vv">${num(q.cur.clicks)}</span><span class="vv was">${num(q.prev.clicks)}</span><span class="vv chg"><b>${minus(q.change.abs)}</b><small>${pct(q)}</small></span></button>`,
        )
        .join("")}</div>`,
    );
    el.querySelectorAll(".rw").forEach((b) => (b.onclick = () => panel(r.rows[b.dataset.i])));
    const cf = foot(
      "drops",
      `${r.total > r.rows.length ? '<button class="lk">Show all</button>' : ""}<span>${num(r.rows.length)} of ${num(r.total)}</span>`,
    );
    if (cf.querySelector(".lk")) cf.querySelector(".lk").onclick = (e) => everyDrop(tab, e.target);
    tools(el, "Biggest drops", () =>
      lost(tab).then(
        (x) => csv(x.rows, tab),
        (e) => toast(e.message, 1),
      ),
    );
  }
  const week = () => ({ range: "custom", ...T.week, cmp: "prev" }),
    lost = (k, x) =>
      sapi(
        `expand/${k}/`,
        { ...week(), tab: "decaying", sm: "clicks", sort: "change", dir: "asc", chg: "abs", per: 500, ...x },
        OFF,
      );
  const csv = (rows, k) =>
    save(
      `${site}-drops-${k}.csv`,
      [
        [
          k === "pages" ? "page" : "query",
          "clicks",
          "clicks_before",
          "change",
          "impressions",
          "impressions_before",
          "position",
          "position_before",
        ],
      ].concat(
        rows.map((q) => [
          q.url || q.label,
          q.cur.clicks,
          q.prev.clicks,
          q.change.abs,
          q.cur.impressions,
          q.prev.impressions,
          q.cur.position,
          q.prev.position,
        ]),
      ),
    );
  // rows open with click or Enter
  const open = (d, fn) =>
    d.querySelectorAll("tbody tr").forEach((t) => {
      t.firstChild.className = "n1";
      t.tabIndex = 0;
      t.onclick = () => fn(+t.dataset.i);
      t.onkeydown = (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          t.onclick();
        }
      };
    });
  async function everyDrop(k, b) {
    let r;
    b.disabled = true;
    try {
      r = await lost(k);
    } catch (e) {
      return toast(e.message, 1);
    } finally {
      b.disabled = false;
    }
    const d = dialog(
      "all",
      "big",
      `<div class="fw"><div class="fb"><h3>${k === "pages" ? "Pages" : "Queries"} that lost clicks</h3><span class="muted">${span(T.week)}${r.total_rows > r.rows.length ? `, ${num(r.rows.length)} of ${num(r.total_rows)}` : ""}</span><span class="sp"></span><button class="pill hs">${ico("download")}Export</button><button class="ib" data-close aria-label="Close">${ico("close")}</button></div><div class="fs">${K.table(
        [
          [k === "pages" ? "Page" : "Query"],
          ["Clicks"],
          ["Before"],
          ["Change"],
          ["Impressions", "hs"],
          ["Position", "hs"],
        ],
        r.rows.map((q) => [
          mid(name(q)),
          num(q.cur.clicks),
          num(q.prev.clicks),
          `<b>${minus(q.change.abs)}</b>`,
          `${num(q.cur.impressions)} ${delta(q.cur.impressions, q.prev.impressions, "pct")}`,
          `${pos(q.cur.position)} ${delta(q.cur.position, q.prev.position, "pos")}`,
        ]),
      )}</div></div>`,
    );
    open(d, (i) => panel(r.rows[i]));
    d.querySelector(".fb .pill").onclick = () => csv(r.rows, k);
  }

  // side panel, any row
  const live = (n) => n === shown && $("k-dr") && $("k-dr").open;
  async function side(o) {
    const n = ++shown,
      d = drawer(
        o.title,
        `${o.top || ""}<div class="dg">${o.nums.map((x) => stat(...x)).join("")}</div><div class="plot" id="pc">${skel(200, "chart")}</div>${o.under || ""}<div class="ac">${o.page ? `<a class="pill" target="_blank" rel="noopener" href="${esc(o.page)}">${ico("external")}Open page</a>` : ""}${o.query ? `<a class="pill" target="_blank" rel="noopener" href="${esc(google(o.query))}">${ico("search")}See on Google</a>` : ""}<a class="pill" href="${esc(go(`google/?${new URLSearchParams({ ...(o.range || week()), cmp: "prev", f: o.filter })}`))}">${ico("analytics")}See in Performance</a></div>${o.kids ? `<div class="pt" id="pt"><h4>${o.kids === "queries" ? "Queries that lost clicks" : "Pages for this query"} <small>${span(T.week)}</small></h4>${skel(4)}</div>` : ""}`,
      );
    if (o.foot) {
      const f = document.createElement("div");
      f.className = "ft";
      f.innerHTML = o.foot;
      d.querySelector(".dw").append(f);
      f.querySelector("button").onclick = () => {
        d.close();
        o.act();
      };
    }
    const kids =
      o.kids &&
      (o.kids === "queries"
        ? lost("queries", { f: o.filter, per: 6 })
        : sapi("pages/", { ...week(), f: o.filter, limit: 6 }, OFF)
      ).then(
        (r) => {
          if (!live(n)) return;
          const L = r.rows || [];
          if (!L.length) return $("pt").remove();
          $("pt").innerHTML =
            $("pt").firstChild.outerHTML +
            K.table(
              [[o.kids === "queries" ? "Query" : "Page"], ["Clicks"], ["Before"], ["Position"]],
              L.map((q) => [
                `<span title="${esc(q.url || q.label)}">${mid(name(q))}</span>`,
                num(q.cur.clicks),
                q.prev ? num(q.prev.clicks) : "-",
                pos(q.cur.position),
              ]),
            );
        },
        (e) => live(n) && K.failed($("pt"), e, main),
      );
    try {
      const c = o.chart || (await sapi("chart/", { range: "28d", cmp: "prev", f: o.filter }, OFF));
      if (live(n))
        chart($("pc"), {
          buckets: c.buckets,
          prevBuckets: c.prev_buckets,
          cur: c.series.cur,
          prev: c.series.prev,
          metrics: ["clicks"],
          updates: T.updates,
          h: 200,
        });
    } catch (e) {
      if (live(n)) K.failed($("pc"), e, main);
    }
    await kids;
  }
  const chips = (a) =>
    `<div class="tk"><div class="r">${a.map((x) => `<span class="lb">${x}</span>`).join("")}</div></div>`;
  const panel = (r) =>
    side({
      title: name(r),
      top: chips([span(T.week) + (T.before ? ` vs ${span(T.before)}` : "")]),
      nums: MS.map((k) => [M[k].l, M[k].f(r.cur[k]), r.prev ? delta(r.cur[k], r.prev[k], k) : ""]),
      filter: r.filter,
      page: r.url,
      query: r.url ? null : r.label,
      kids: r.url ? "queries" : "pages",
    });

  // what to fix first
  const onPage = (it) => ownPage(it) || PAGES.includes(it.kind),
    target = (it) => home(PAGES.includes(it.kind) && !it.page ? path(it.key) : taskName(it));
  function fixes() {
    const F = T.fix,
      el = $("fix");
    if (F.unavailable) return fill("fix", empty(esc(F.unavailable.message)));
    if (!F.items.length) return fill("fix", `<div class="em">${ico("check")}<b>Nothing to fix now</b><span>New tasks show here when a page can get more clicks.</span><a class="pill" href="${esc(go("opportunities/"))}">Opportunities</a></div>`);
    const left = F.todo - F.items.filter((i) => i.status === "done").length;
    el.querySelector(".vd").innerHTML =
      `<span class="lb p">Most extra clicks first${info("Picked for the most extra clicks with the least work.|Extra clicks are an estimate for 28 days.")}</span>`;
    fill(
      "fix",
      `<div class="ls"><div class="fh"><div><span></span><span class="ef">Effort</span><span class="ex">Extra clicks</span></div></div>${F.items
        .map((it, i) => {
          const on = it.status === "done",
            l = target(it);
          return `<div class="fx${on ? " off" : ""}"><button class="ck${on ? " on" : ""}" data-d="${i}" aria-pressed="${on}" data-tip="${on ? "Undo" : "Mark as done"}" aria-label="${esc((on ? "Undo: " : "Mark as done: ") + l)}">${ico("check")}</button><button class="fo" data-o="${i}" title="${esc(it.title)}"><span><span class="l1">${addr(target(it))}${star(it)}</span><span class="l2">${esc(doing(it))}</span></span><span class="ef">${EFF[it.effort] || "-"}</span><span class="x">${on ? "Finished" : `+${num(it.impact)}`}</span></button></div>`;
        })
        .join("")}</div>`,
    );
    el.querySelectorAll("[data-d]").forEach((b) => (b.onclick = () => tick(F.items[b.dataset.d], b)));
    el.querySelectorAll("[data-o]").forEach((b) => (b.onclick = () => task(F.items[b.dataset.o])));
    foot("fix", `${link("All opportunities", go("opportunities/"))}<span>${num(left)} to do</span>`);
    tools(el, "Fix first");
  }
  function snack(text, fn) {
    document.querySelectorAll(".toast").forEach((t) => t.remove());
    const e = document.createElement("div");
    e.className = "toast un";
    e.setAttribute("role", "status");
    e.innerHTML = `<span>${esc(text)}</span><button>Undo</button>`;
    document.body.append(e);
    const t = setTimeout(() => e.remove(), 8000);
    e.querySelector("button").onclick = () => {
      clearTimeout(t);
      e.remove();
      fn();
    };
  }
  const redraw = (it) => {
    const at = T.fix.items.indexOf(it),
      had = document.activeElement === document.body || $("fix").contains(document.activeElement);
    fixes();
    if (had) $("fix").querySelector(`[data-d="${at}"]`).focus({ preventScroll: true });
    finished();
  };
  const save1 = (it) =>
      sapi("opps/action/items/", {}, { body: { kind: it.kind, key: it.key, status: "done" }, ...OFF }),
    drop1 = (it) => sapi(`opps/action/items/${it.id}/`, {}, { method: "DELETE", ...OFF });
  async function tick(it, b) {
    if (it.busy) return;
    if (it.status === "done") return back(it, b);
    it.busy = 1;
    if (b) b.disabled = true;
    K.hideTip();
    try {
      const r = await save1(it);
      Object.assign(it, { id: r.item.id, status: "done" });
      snack("Marked as done", () => back(it));
    } catch (e) {
      toast(e.message, 1);
    }
    it.busy = 0;
    redraw(it);
  }
  async function back(it, b) {
    if (it.busy || it.status !== "done") return;
    it.busy = 1;
    if (b) b.disabled = true;
    K.hideTip();
    document.querySelectorAll(".toast.un").forEach((t) => t.remove());
    try {
      await drop1(it);
      Object.assign(it, { id: null, status: "todo" });
      toast("Back in the tasks");
    } catch (e) {
      toast(e.message, 1);
    }
    it.busy = 0;
    redraw(it);
  }
  const task = (it) =>
    side({
      title: target(it),
      top: `<div class="tk"><div class="r">${EFF[it.effort] ? `<span class="lb">${EFF[it.effort]} effort</span>` : ""}${it.priority ? '<span class="lb">Starred</span>' : ""}<span class="lb">${span(T.fix.range)}</span></div><ol class="todo">${inOrder(it).map((s) => `<li><b>${esc(s.title)}</b><p>${esc(s.text)}</p><p class="muted">${esc(s.why)}</p></li>`).join("")}</ol></div>`,
      nums: [
        ["Clicks", num(it.clicks)],
        ["Impressions", num(it.impressions)],
        ["Position", pos(it.position)],
        [`Extra clicks${info("Estimate for 28 days")}`, `+${num(it.impact)}`],
      ],
      filter: it.filter,
      range: { range: "custom", start: T.fix.range.start, end: T.fix.range.end },
      page: it.page && it.page.key,
      query: onPage(it) ? null : it.query,
      kids: onPage(it) ? "queries" : "pages",
      foot: `<button class="${it.status === "done" ? "pill" : "go"}">${it.status === "done" ? "Undo" : `${ico("check")}Mark as done`}</button>`,
      act: () => tick(it),
    });

  // finished tasks, before and after
  async function finished() {
    let r;
    try {
      r = await sapi("opps/results/", { per: 100 }, OFF);
    } catch (e) {
      foot("fixed", "");
      return K.failed($("fixed").querySelector(".bd"), e, finished);
    }
    const el = $("fixed"),
      known = r.items.filter((i) => i.state !== "waiting"),
      L = known.concat(r.items.filter((i) => i.state === "waiting")).slice(0, 6),
      c = r.clicks.change;
    el.querySelector(".vd").innerHTML =
      known.length && c
        ? `<span class="lb${c.abs > 0 ? " p" : ""}">${minus(c.abs)} clicks from ${nth(r.clicks.tasks, "task")}</span>`
        : "";
    if (!L.length) {
      foot("fixed", "");
      return fill("fixed", `<div class="em">${ico("check")}<b>Nothing finished yet</b><span>Tick a task in Fix first to follow its clicks here.</span></div>`);
    }
    const today = T.date,
      mx = Math.max(...known.map((i) => i.after.clicks), 1);
    fill(
      "fixed",
      `<div class="ls"><div class="hd"><span></span><span class="lo">Finished</span><span class="lo"></span><span>Before</span><span>After</span><span>Change</span><span class="lo">Measured</span></div>${L.map(
        (i, k) => {
          const head = `<span class="nm" title="${esc(i.page ? i.page.key : i.key)}" style="--w:${i.after ? ((100 * i.after.clicks) / mx).toFixed(1) : 0}%"><b>${VERB[i.kind] || "Fix"}</b>${addr(target(i))}</span><span class="vv m lo">${day(i.done_on)}</span>`;
          if (i.state === "waiting")
            return `<button class="rw w0" data-i="${k}">${head}<span class="vv m w8">${i.ready > today ? `Result on ${day(i.ready)}` : "Waiting for new data"}</span></button>`;
          const s = i.series,
            two = s ? s.before.concat(s.after) : [];
          return `<button class="rw" data-i="${k}">${head}<span class="lo">${K.spark(two, 120, 26)}</span><span class="vv m">${i.before ? num(i.before.clicks) : "-"}</span><span class="vv">${num(i.after.clicks)}</span><span class="vv">${i.before ? delta(i.after.clicks, i.before.clicks, "abs") : "-"}</span><span class="vv m lo">${i.days} days</span></button>`;
        },
      ).join("")}</div>`,
    );
    el.querySelectorAll(".rw").forEach((b) => (b.onclick = () => outcome(L[b.dataset.i])));
    foot(
      "fixed",
      `${link("All finished tasks", go("opportunities/?show=done"))}<span>${num(r.counts.total)} finished${r.counts.waiting ? `, ${num(r.counts.waiting)} waiting for data` : ""}</span>`,
    );
  }
  const daysOf = (r) => {
    const out = [];
    for (
      let d = new Date(`${r.start}T12:00Z`);
      d.toISOString().slice(0, 10) <= r.end;
      d.setUTCDate(d.getUTCDate() + 1)
    ) {
      const s = d.toISOString().slice(0, 10);
      out.push({ start: s, end: s, partial: false });
    }
    return out;
  };
  function outcome(i) {
    const on = onPage(i),
      wait = i.state === "waiting",
      has = !wait && i.series;
    side({
      title: target(i),
      top: chips(
        [
          VERB[i.kind] || "Fix",
          `Finished ${day(i.done_on)}`,
          wait
            ? i.ready > T.date
              ? `Result on ${day(i.ready)}`
              : "Waiting for new data"
            : `${i.days} days ${i.before ? "before and after" : "after, no data before"}`,
        ].map(esc),
      ),
      nums: wait ? [] : MS.map((k) => [M[k].l, M[k].f(i.after[k]), i.before ? delta(i.after[k], i.before[k], k) : ""]),
      filter: i.filter,
      range: has ? { range: "custom", start: i.range.start, end: i.range.end } : null,
      page: on ? i.key : i.page && i.page.key,
      query: on ? null : i.query,
      chart: has
        ? {
            buckets: daysOf(i.range),
            prev_buckets: daysOf(i.compare),
            series: { cur: { clicks: i.series.after }, prev: i.before ? { clicks: i.series.before } : null },
          }
        : null,
      foot: '<button class="pill">Move back to do</button>',
      act: async () => {
        try {
          await drop1(i);
          const f = T.fix.items.find((x) => x.id === i.id);
          if (f) Object.assign(f, { id: null, status: "todo" });
          toast("Back in the tasks");
          fixes();
        } catch (e) {
          toast(e.message, 1);
        }
        finished();
      },
    });
  }

  // everything else that happened
  const ev = (a, tip, d, v, w, act) =>
    `<button class="ev" data-e="${act}"><span class="nx"${tip ? ` title="${esc(tip)}"` : ""}>${a}</span><span class="d t">${d}</span><span class="v">${v}</span><span class="w">${w}</span></button>`;
  const allNew = (title, params, turn) =>
    K.full(
      {
        title,
        section: "new",
        tabKey: "kind",
        tabs: [["queries"]],
        params: { g: "day", ...params },
        label: (q) => {
          q.prev = null;
          return q.label;
        },
        onRow: (q) => panel(turn ? gone(q) : q),
      },
      "queries",
      ["impressions", "clicks"],
    );
  const gone = (q) => ({ ...q, cur: { clicks: 0, impressions: 0, ctr: null, position: null }, prev: q.cur });
  function more() {
    const A = T.also,
      G = [],
      acts = [],
      act = (fn) => acts.push(fn) - 1,
      to = (h) => act(() => (location.href = go(h))),
      group = (icon, label, n, rows, see) =>
        rows.length &&
        G.push(
          `<div class="gx"><div class="gl"><div>${ico(icon)}${label}${n == null ? "" : `<small>${n}</small>`}</div>${see == null ? "" : `<button class="lk" data-e="${see}" aria-label="See all, ${label}">See all</button>`}</div><div>${rows.join("")}</div></div>`,
        ),
      count = (x) => (x.total > x.items.length ? num(x.total) : null),
      see = (x, h) => (x.total > x.items.length ? to(h) : null),
      state = (s) => esc(String(s).split(" - ")[0]);
    group(
      "alert",
      "Alerts",
      count(A.alerts),
      A.alerts.items.map((e) => {
        const f = e.metric === "position" ? pos : num;
        return ev(
          e.kind === "site" ? "Whole site" : mid(e.label),
          e.label,
          (M[e.metric] || { l: esc(e.metric) }).l,
          `${f(e.before)} to ${f(e.after)} ${delta(e.after, e.before, e.metric === "position" ? "pos" : "pct")}`,
          day(e.window_end),
          to("alerts/"),
        );
      }),
      see(A.alerts, "alerts/"),
    );
    group(
      "indexing",
      "Left Google",
      count(A.left_google),
      A.left_google.items.map((m) => ev(mid(home(m.label)), m.url, state(m.after_label), "", day(m.date), to("indexing/"))),
      see(A.left_google, "indexing/"),
    );
    group(
      "refresh",
      "Google update",
      null,
      T.updates.map((u) =>
        ev(
          esc(u.name),
          "",
          "",
          "",
          u.end ? span(u) : `Since ${day(u.start)}`,
          act(() => update(u)),
        ),
      ),
    );
    group(
      "competitors",
      "Competitors",
      count(A.competitors),
      A.competitors.items.map((c) =>
        ev(
          mid(home(path(c.url))),
          c.summary || c.url,
          esc(c.competitor),
          esc(c.kind_label),
          day(c.date),
          to(`competitors/?change=${+c.id}`),
        ),
      ),
      see(A.competitors, "competitors/"),
    );
    const now = { range: "custom", start: T.week && T.week.start, end: T.week && T.week.end },
      was = { range: "custom", start: T.before && T.before.start, end: T.before && T.before.end },
      vs = (a, b) => ({ ...a, cmp: "custom", cstart: b.start, cend: b.end });
    [
      [A.new_queries, "New queries", "plus", () => vs(now, was), 0],
      [A.lost_queries, "Lost queries", "trendDown", () => vs(was, now), 1],
    ].forEach(([r, title, icon, win, turn]) => {
      if (!r || r.unavailable) return;
      group(
        icon,
        title,
        num(r.total),
        r.rows.map((q) => {
          const x = turn ? q.prev : q.cur;
          return ev(
            mid(q.label),
            q.label,
            `Position ${pos(x.position)}`,
            nth(x.impressions, "impression"),
            nth(x.clicks, "click"),
            act(() => panel(turn ? q : { ...q, prev: null })),
          );
        }),
        r.total > r.rows.length ? act(() => allNew(title, win(), turn)) : null,
      );
    });
    const x = A.not_in_google;
    if (x && x.enabled)
      group(
        "indexing",
        "Not on Google",
        `${num(x.total)} of ${num(x.checked)} checked`,
        x.items.map((p) =>
          ev(mid(home(p.label)), p.url, esc(p.status_title || state(p.status_label)), "", p.since ? `Since ${day(p.since)}` : "", to("indexing/")),
        ),
        see(x, "indexing/"),
      );
    $("other").hidden = !G.length && !!T.unavailable;
    fill("other", G.length ? G.join("") : `<div class="em">${ico("check")}<b>No other changes</b><span>Alerts, Google updates and new queries show here.</span></div>`);
    $("other")
      .querySelectorAll("[data-e]")
      .forEach((b) => (b.onclick = () => acts[b.dataset.e]()));
  }
  const update = (u) =>
    dialog(
      "nt",
      "sm",
      `<div class="fm"><div><h3>${esc(u.name)}</h3><span class="muted">${u.end ? span(u) : `Running since ${day(u.start, 1)}`}</span></div>${u.description ? `<p>${esc(u.description)}</p>` : ""}<div class="end">${/^https?:/.test(u.url) ? `<a class="pill" target="_blank" rel="noopener" href="${esc(u.url)}">${ico("external")}Google status</a>` : ""}<button class="pill" data-close>Close</button></div></div>`,
    );

  const NUMBERS = ["kp", "cc", "drops", "fix", "fixed"];
  function stop(text, act) {
    NUMBERS.forEach((id) => ($(id).hidden = true));
    $("sub").hidden = true;
    $("none").hidden = false;
    $("none").innerHTML = empty(text, act);
  }
  function start() {
    $("kp").innerHTML = skel(5, "kpi");
    $("lg").innerHTML = "";
    $("plot").innerHTML = skel(innerWidth < 700 ? 190 : 210, "chart");
    card("drops", "Biggest drops", "", '<div role="group" aria-label="Show"></div>', 8);
    card("fix", "Fix first", "", "", 7);
    card("fixed", "Finished tasks", "Clicks after the task against the same number of days before it", "", 2);
    card("other", "Other changes", "", "", 6);
  }
  async function main() {
    NUMBERS.concat("other", "sub").forEach((id) => ($(id).hidden = false));
    $("none").hidden = true;
    start();
    try {
      const mine = sapi("score/", {}, OFF).catch(() => null);
      T = await sapi("today/", {}, OFF);
      score = await mine;
    } catch (e) {
      $("other").hidden = true;
      stop(esc(e.message), '<button class="pill" id="again">Try again</button>');
      $("again").onclick = main;
      return;
    }
    more();
    if (T.unavailable && /^not_(connected|synced)$/.test(T.unavailable.code)) {
      stop("");
      $("none").innerHTML = K.nodata("google", T.unavailable.code === "not_synced");
      return;
    }
    if (T.unavailable)
      return stop(esc(T.unavailable.message));
    K.note(T.fix);
    $("sub").textContent =
      `${span(T.week)}${T.before ? `, compared with ${span(T.before)}` : ". No earlier week to compare yet"}`;
    numbers();
    plot();
    drops();
    fixes();
    finished();
  }
  K.fresh();
  K.on(main);
  main();
  K.resize(() => {
    if (!T || !T.chart) return;
    plot();
    drops();
    fixes();
  });
})();
