(function () {
  const { $, M, chart, day, delta, drawer, empty, esc, ga, go, ico, info, kpis, metricsOn, mid, num, pc } =
    K;
  const { qs, sapi, save, seg, set, short, site, spark, star, stat, tools } = K;
  M.revenue.i = "tag";
  const TIP = {
    sessions: "Visits to the site from an AI assistant",
    share: "Sessions from AI assistants out of all sessions",
    part: "Out of all sessions from AI assistants",
    eng_rate: "Sessions over 10 seconds, with 2 or more pages, or with a key event",
    key_events: "Actions marked as key in Analytics",
  };
  const SHOW = 15;
  // metric lines too close in colour
  const NEAR = { claude: "engaged", copilot: "key_events", mistral: "eng_rate" };
  let meta,
    A = null,
    P = null,
    E = null,
    MK = {},
    run = 0;
  const S = { q: "", sort: "sessions", dir: -1, all: false };
  const who = () => (A && A.rows.some((r) => r.id === qs.get("who")) ? qs.get("who") : "");
  const picked = () => A.rows.find((r) => r.id === who());
  const money = () => A && [A.total.cur, A.total.prev || {}].some((t) => t.revenue);
  const MS = () => ["sessions", "engaged", "eng_rate", "key_events"].concat(money() ? "revenue" : []);
  const vs = (a, b, k) => {
    if (!ga.compared(A) || (k === "eng_rate" && (a == null || b == null))) return "";
    return a && !b && k !== "eng_rate" ? '<span class="dl flat">was 0</span>' : delta(a, b || 0, k);
  };
  const share = (v, all) => (!all ? "-" : v && v / all < 0.005 ? "&lt;1%" : `${Math.round((100 * v) / all)}%`);
  const LOW = ["who", "pages", "new", "events"];
  // the one without a connection comes last
  if (!("on" in $("g-ai").dataset) && "on" in $("v-ai").dataset) $("v-ai").after($("g-ai"));
  const link = (t, h) => `<a class="pill" href="${h}">${t}</a>`;

  // one card instead of the page
  function only(text, act) {
    LOW.forEach((id) => ($(id).hidden = true));
    $("kp").hidden = $("v-ms").hidden = true;
    $("cc").classList.remove("old");
    $("lg").innerHTML = $("vw").innerHTML = $("gr").innerHTML = "";
    $("vw").className = $("gr").className = "";
    $("cc").querySelector(".ch").hidden = true;
    $("plot").innerHTML = empty(text, act);
  }
  function blank(connected) {
    const logos = ["chatgpt", "gemini", "copilot", "claude", "perplexity"].map(ga.logo).join("");
    only("");
    $("sub").textContent = "";
    $("v-fr").hidden = true;
    $("plot").innerHTML = `<div class="wl0">${logos}</div>${empty(
      connected ? "No Analytics data for this site yet" : "See who comes from ChatGPT, Gemini and other assistants, and the pages they open",
      connected ? ga.getData("v-fr") : K.connect("ga4"),
    )}`;
  }
  function whole() {
    LOW.forEach((id) => ($(id).hidden = false));
    $("kp").hidden = $("v-ms").hidden = $("v-fr").hidden = $("cc").querySelector(".ch").hidden = false;
  }
  // dates and filters work on both blocks
  function bar(m, source) {
    K.bar(m, { source, dims: ["page", "country", "device"].concat((m.groups || []).length ? "group" : []) });
  }
  const metrics = () => K.picks($("ms"), MS(), metricsOn(MS()), (n) => set({ m: n.join(",") }));
  function head() {
    const p = A && who() && picked();
    $("wrap").style.setProperty("--c", p ? ga.color(p.id) : "");
    $("sub").textContent = (p ? `${p.label} only, ` : "") + ga.span(meta.range, 1);
    K.grain($("gr"), meta, meta.range.granularity);
  }
  function numbers() {
    const p = who() && picked(),
      cur = (p || A.total).cur,
      prev = (p || A.total).prev || {},
      part = (t) => (A.total[t] && A.total[t].sessions ? p[t].sessions / A.total[t].sessions : null),
      cells = [
        ["Sessions", num(cur.sessions), vs(cur.sessions, prev.sessions, "sessions"), TIP.sessions],
        p
          ? [
              "Share of AI sessions",
              pc(part("cur")),
              ga.compared(A) ? delta(part("cur"), part("prev"), "pp") : "",
              TIP.part,
            ]
          : [
              "Share of all sessions",
              pc(A.share.cur),
              ga.compared(A) ? delta(A.share.cur, A.share.prev, "pp") : "",
              TIP.share,
            ],
        ["Engagement", pc(cur.eng_rate), vs(cur.eng_rate, prev.eng_rate, "eng_rate"), TIP.eng_rate],
        ["Key events", num(cur.key_events), vs(cur.key_events, prev.key_events, "key_events"), TIP.key_events],
      ];
    if (money()) cells.push(["Revenue", M.revenue.s(cur.revenue), vs(cur.revenue, prev.revenue, "revenue")]);
    kpis($("kp"), cells);
  }
  const key = (c, l) => `<span style="--c:${c}"><i></i>${esc(l)}</span>`;
  function draw() {
    if (!A || $("who").hidden) return;
    const p = who() && picked(),
      on = metricsOn(MS()),
      sum = on.find((k) => k !== "eng_rate"),
      split = !p && sum && qs.get("v") !== "total";
    if (p) {
      $("vw").className = "";
      $("vw").innerHTML = `<button class="pill" type="button" id="wx">${ico("close")}Show all assistants</button>`;
      $("wx").onclick = () => set({ who: null });
    } else
      seg(
        $("vw"),
        [
          ["split", "By assistant", !sum],
          ["total", "Total"],
        ],
        split ? "split" : "total",
        (v) => set({ v: v === "total" ? v : null }),
      );
    const csv = () =>
      save(
        `${site}-ai-visits.csv`,
        [
          ["date"].concat(
            A.rows.map((r) => r.label),
            "Total",
          ),
        ].concat(
          A.buckets.map((b, i) =>
            [b.start].concat(
              A.rows.map((r) => r.series.sessions[i]),
              A.series.cur.sessions[i],
            ),
          ),
        ),
      );
    if (!A.total.cur.sessions) {
      $("lg").innerHTML = $("vw").innerHTML = "";
      $("vw").className = "";
      $("plot").innerHTML = empty(...quiet());
    } else if (split && A.total.cur[sum]) {
      const G = A.rows.filter((r) => r.cur[sum]),
        o = !ga.compared(A),
        by = (s) => Object.fromEntries(G.map((r) => [`as-${r.id}`, (r[s] || {})[sum] || []]));
      G.forEach((r) => (M[`as-${r.id}`] = { ...M[sum], l: r.label, c: ga.color(r.id) }));
      $("lg").innerHTML =
        G.map((r) => key(ga.color(r.id), r.label)).join("") +
        (o ? "" : `<span class="n"><i class="d"></i>${ga.span(A.compare)}</span>`);
      chart($("plot"), {
        same: true,
        buckets: A.buckets,
        prevBuckets: A.prev_buckets,
        cur: by("series"),
        prev: o ? null : by("before"),
        metrics: G.map((r) => `as-${r.id}`),
        updates: MK.updates,
        notes: MK.notes,
        onNote: noteBox,
        more: (i) => {
          // only seen in the earlier dates
          const gone = o
            ? []
            : A.rows
                .filter((r) => !G.includes(r) && r.before && r.before[sum][i])
                .map((r) => [r.label, 0, r.before[sum][i], null, ga.color(r.id)]);
          return G.length + gone.length > 1
            ? gone.concat([["Total", A.series.cur[sum][i], o ? null : A.series.prev[sum][i]]])
            : [];
        },
      });
    } else if (split || !(p || A.total).cur.sessions) {
      $("lg").innerHTML = "";
      $("plot").innerHTML = empty(split ? `No ${M[sum].l.toLowerCase()} in these dates` : "No visits in these dates");
    } else {
      const o = !ga.compared(A),
        as = (s) => p && s ? Object.fromEntries(on.map((k) => [`own-${k}`, s[k]])) : s,
        ks = p ? on.map((k) => `own-${k}`) : on;
      // first line takes the assistant's colour
      if (p)
        on.forEach((k, i) => {
          M[ks[i]] = { ...M[k], c: !i ? ga.color(p.id) : NEAR[p.id] === k ? "var(--p)" : M[k].c };
        });
      chart($("plot"), {
        buckets: A.buckets,
        prevBuckets: A.prev_buckets,
        cur: as(p ? p.series : A.series.cur),
        prev: o ? null : as(p ? p.before : A.series.prev),
        metrics: ks,
        updates: MK.updates,
        notes: MK.notes,
        onNote: noteBox,
      });
      $("lg").innerHTML =
        ks.map((k) => key(M[k].c, p ? `${p.label}, ${M[k].l.toLowerCase()}` : M[k].l)).join("") +
        (o ? "" : `<span class="n"><i class="d"></i>${ga.span(A.compare)}</span>`);
    }
    tools($("cc"), "AI visits", csv);
  }
  const card = (id, title, tip, extra) => {
    const el = $(id);
    el.classList.add("card");
    el.innerHTML = `<div class="ch"><h3>${title}</h3>${tip ? info(tip) : ""}<span class="sp"></span>${extra || ""}</div><div class="bd"></div>`;
    return el;
  };
  function assistants() {
    const el = card("who", "Assistants", "", "<span class='tools'></span>"),
      mx = Math.max(...A.rows.map((r) => r.cur.sessions), 1);
    el.classList.add("as");
    el.querySelector(".bd").innerHTML =
      `<div class="ls"><div class="hd"><span></span><span>Sessions</span><span>Share</span><span>Engagement</span><span>Key events</span><span>Trend</span></div>${A.rows
        .map(
          (r) =>
            `<button class="rw" type="button" data-k="${r.id}" aria-pressed="${who() === r.id}" title="Show ${esc(r.label)} only" style="--c:${ga.color(r.id)}"><span class="nm" style="--w:${((100 * r.cur.sessions) / mx).toFixed(1)}%"><i class="dt"></i>${ga.logo(r.id)}<span class="t">${esc(r.label)}</span></span><span class="vv">${short(r.cur.sessions)}${vs(r.cur.sessions, r.prev && r.prev.sessions, "sessions")}</span><span class="vv">${share(r.cur.sessions, A.total.cur.sessions)}</span><span class="vv">${pc(r.cur.eng_rate)}${vs(r.cur.eng_rate, r.prev && r.prev.eng_rate, "eng_rate")}</span><span class="vv">${num(r.cur.key_events)}</span><span class="sp0">${spark(r.series.sessions, 160, 30, ga.color(r.id))}</span></button>`,
        )
        .join("")}</div>`;
    el.querySelectorAll(".rw").forEach((b) => {
      b.onclick = async () => {
        const id = b.dataset.k;
        await set({ who: who() === id ? null : id });
        $("who").querySelector(`[data-k="${id}"]`).focus({ preventScroll: true });
      };
    });
    tools(el, "Assistants", () =>
      save(
        `${site}-ai-assistants.csv`,
        [["assistant", "sessions", "sessions_before", "engaged", "key_events", "revenue"]].concat(
          A.rows.map((r) => [
            r.label,
            r.cur.sessions,
            r.prev && r.prev.sessions,
            r.cur.engaged,
            r.cur.key_events,
            r.cur.revenue,
          ]),
        ),
      ),
    );
  }
  const name = (r) => (/^\(/.test(r.label) ? "Page not recorded" : r.label === "/" ? "Home page" : r.label);
  const logos = (r) =>
    `<span class="wh">${Object.entries(r.who || {})
      .map(([id, v]) => [id, v.cur ? v.cur.sessions : v])
      .filter((x) => x[1])
      .sort((a, b) => b[1] - a[1])
      .slice(0, 4)
      .map(
        ([id, n]) =>
          `<span data-tip="${esc(ga.name(id))}: ${num(n)}"><span class="sr">${esc(ga.name(id))}</span>${ga.logo(id)}${num(n)}</span>`,
      )
      .join("")}</span>`;
  // numbers of the picked assistant
  const mine = () => {
    const w = P.by_assistant ? who() : "";
    return P.rows
      .map((r) => (w ? r.who[w] && Object.assign({}, r, { cur: r.who[w].cur, prev: r.who[w].prev }) : r))
      .filter((r) => r && r.cur.sessions);
  };
  const NEW = () => `First visit from an AI assistant. None since ${day(P.since, 1)}`;
  function pages() {
    if (!P) return;
    const had = $("pages").querySelector(".fnd"),
      typing = had && document.activeElement === had,
      at = typing && had.selectionStart,
      all = mine(),
      el = card(
        "pages",
        "Pages they send people to",
        "",
        all.length > 5 || S.q
          ? `<input class="in fnd" type="search" placeholder="Search pages" aria-label="Search pages" autocomplete="off" value="${esc(S.q)}">`
          : "",
      ),
      bd = el.querySelector(".bd");
    el.classList.add("pg");
    el.classList.toggle("own", P.by_assistant && !!who());
    const rows = all
        .filter((r) => name(r).toLowerCase().includes(S.q.toLowerCase()))
        .sort((a, b) =>
          S.sort === "label"
            ? S.dir * -name(a).localeCompare(name(b))
            : S.dir * ((a.cur[S.sort] || 0) - (b.cur[S.sort] || 0)),
        ),
      shown = S.all ? rows : rows.slice(0, SHOW),
      mx = Math.max(...rows.map((r) => r.cur.sessions), 1),
      h = (k, l) =>
        `<span><button type="button" data-s="${k}" aria-pressed="${S.sort === k}">${l}${S.sort === k ? (S.dir < 0 ? " ↓" : " ↑") : ""}</button></span>`;
    el.insertAdjacentHTML(
      "beforeend",
      `<div class="cf"><button class="lk" type="button" id="pg-more"${rows.length > SHOW ? "" : " hidden"}>${
        S.all ? "Show fewer" : `Show all ${num(rows.length)}`
      }</button><span class="ct">${P.total_rows > P.rows.length ? `Top ${num(P.rows.length)} of ${num(P.total_rows)} pages` : ""}</span></div>`,
    );
    const why = P.unavailable
      ? `<p class="why">Analytics did not answer, so these pages are not split by assistant. <button class="lk" type="button" id="again" style="margin:0">Try again</button></p>`
      : "";
    bd.innerHTML =
      why +
      (rows.length
        ? `<div class="ls"><div class="hd">${h("label", "Page")}<span>${P.by_assistant ? "Assistants" : ""}</span>${h("sessions", "Sessions")}${h("eng_rate", "Engagement")}${h("key_events", "Key events")}</div>${shown
            .map(
              (r, i) =>
                `<button class="rw" type="button" data-i="${i}"><span class="nm" title="${esc(r.url || "Analytics did not record the first page")}" style="--w:${((100 * r.cur.sessions) / mx).toFixed(1)}%">${mid(name(r))}${r.priority ? star() : ""}${
                  r.new ? `<span class="nw0" data-tip="${esc(NEW())}">New</span>` : ""
                }</span>${logos(r)}<span class="vv">${short(r.cur.sessions)}${vs(r.cur.sessions, r.prev && r.prev.sessions, "sessions")}</span><span class="vv">${pc(r.cur.eng_rate)}</span><span class="vv">${num(r.cur.key_events)}</span></button>`,
            )
            .join("")}</div>`
        : empty(S.q ? "No pages with that text" : "No pages in these dates"));
    if ($("again")) $("again").onclick = () => lower(run);
    bd.querySelectorAll(".rw").forEach((b) => (b.onclick = () => panel(shown[b.dataset.i])));
    bd.querySelectorAll("[data-s]").forEach((b) => {
      b.onclick = () => {
        S.dir = S.sort === b.dataset.s ? -S.dir : -1;
        S.sort = b.dataset.s;
        pages();
        $("pages").querySelector(`[data-s="${S.sort}"]`).focus();
      };
    });
    $("pg-more").onclick = () => {
      S.all = !S.all;
      pages();
    };
    const q = el.querySelector(".fnd");
    if (q) {
      q.oninput = () => {
        S.q = q.value.trim();
        pages();
      };
      if (typing) {
        q.focus();
        q.setSelectionRange(at, at);
      }
    }
    tools(el, "AI pages", () =>
      save(
        `${site}-ai-pages.csv`,
        [["page", "sessions", "sessions_before", "engaged", "key_events", "new"].concat(A.rows.map((r) => r.label))].concat(
          rows.map((r) =>
            [
              r.url || name(r),
              r.cur.sessions,
              r.prev && r.prev.sessions,
              r.cur.engaged,
              r.cur.key_events,
              r.new ? "yes" : "",
            ].concat(A.rows.map((a) => (r.who[a.id] ? r.who[a.id].cur.sessions : 0))),
          ),
        ),
      ),
    );
    fresh();
  }
  const small = (head, rows) =>
    `<div class="ls"><div class="hd"><span></span><span>${head[0]}</span><span>${head[1]}</span></div>${rows.join("")}</div>`;
  function fresh() {
    const el = card("new", "New pages this period", P.since ? `No AI visits before, back to ${day(P.since, 1)}` : ""),
      rows = mine().filter((r) => r.new),
      mx = Math.max(...rows.map((r) => r.cur.sessions), 1);
    el.classList.add("sm");
    el.classList.toggle("own", P.by_assistant && !!who());
    el.querySelector(".bd").innerHTML = !P.since
      ? empty("Pick later dates. Your data starts here")
      : rows.length
        ? small(
            [P.by_assistant ? "Assistants" : "", "Sessions"],
            rows
              .slice(0, 8)
              .map(
                (r, i) =>
                  `<button class="rw" type="button" data-i="${i}"><span class="nm" title="${esc(r.url || name(r))}" style="--w:${((100 * r.cur.sessions) / mx).toFixed(1)}%">${mid(name(r))}${r.priority ? star() : ""}</span>${logos(r)}<span class="vv">${short(r.cur.sessions)}</span></button>`,
              ),
          )
        : empty("No page got its first AI visit in these dates");
    el.classList.toggle("line", !rows.length);
    if (rows.length)
      el.insertAdjacentHTML(
        "beforeend",
        `<div class="cf"><span class="ct">${num(rows.length)} new of ${num(mine().length)} pages</span></div>`,
      );
    el.querySelectorAll(".rw").forEach((b) => (b.onclick = () => panel(rows[b.dataset.i])));
  }
  function events() {
    if (!E) return;
    const el = card("events", "Key events from AI visits", TIP.key_events),
      w = who(),
      rows = (E.rows || [])
        .map((r) => (w ? Object.assign({}, r, { cur: r.who[w] || 0, prev: null }) : r))
        .filter((r) => r.cur || r.prev),
      mx = Math.max(...rows.map((r) => r.cur), 1),
      bd = el.querySelector(".bd");
    el.classList.add("sm");
    el.classList.toggle("own", !!w);
    // nothing to list: one line
    const none = !E.unavailable && !rows.length;
    el.classList.toggle("line", none);
    ["new", "events"].forEach((id) => $(id).classList.toggle("full", none));
    if (E.unavailable) {
      bd.innerHTML = empty(
        "Analytics did not answer",
        '<button class="pill" type="button" id="ev-r">Try again</button>',
      );
      $("ev-r").onclick = () => lower(run);
      return;
    }
    bd.innerHTML = rows.length
      ? small(
          ["Assistants", "Events"],
          rows.map(
            (r) =>
              `<a class="rw" href="${esc(
                go(
                  `analytics/?${new URLSearchParams([
                    ["f", `event:include:${r.key}`],
                    ["f", "preset:llm"],
                  ])}`,
                ),
              )}"><span class="nm" style="--w:${((100 * r.cur) / mx).toFixed(1)}%"><span class="t">${esc(r.label)}</span></span>${logos(r)}<span class="vv">${num(r.cur)}</span></a>`,
          ),
        )
      : empty(
          E.has_key_events === false
            ? "Analytics has no key events for this site. Mark one there, such as a form or a sale, and it shows here"
            : `No key events from ${w ? esc(picked().label) : "AI assistants"} in these dates`,
        );
  }
  async function panel(r) {
    const list = Object.entries(r.who || {}).sort((a, b) => b[1].cur.sessions - a[1].cur.sessions),
      F = qs.getAll("f"),
      cur = r.cur,
      prev = r.prev || {};
    const d = drawer(
        name(r),
        `<div class="dg">${[
          ["Sessions", num(cur.sessions), vs(cur.sessions, prev.sessions, "sessions")],
          ["Engaged", num(cur.engaged), vs(cur.engaged, prev.engaged, "engaged")],
          ["Engagement", pc(cur.eng_rate), vs(cur.eng_rate, prev.eng_rate, "eng_rate")],
          ["Key events", num(cur.key_events), vs(cur.key_events, prev.key_events, "key_events")],
        ]
          .map((x) => stat(...x))
          .join("")}</div><div class="plot" id="p-c"><div class="sk" style="height:200px"></div></div>${
          list.length
            ? `<ul class="wl">${list
                .map(
                  ([id, v]) =>
                    `<li>${ga.logo(id)}${esc(ga.name(id))}<b>${num(v.cur.sessions)}</b>${v.prev ? vs(v.cur.sessions, v.prev.sessions, "sessions") : ""}</li>`,
                )
                .join("")}</ul>`
            : ""
        }<div class="ac">${
          F.includes(r.filter)
            ? ""
            : `<button class="pill" type="button" id="p-f">${ico("filter")}Filter the page by this</button>`
        }<a class="pill" href="${esc(go(`analytics/?${new URLSearchParams({ f: r.filter })}`))}">${ico("sessions")}All sessions on it</a>${
          r.url
            ? `<a class="pill" target="_blank" rel="noopener" href="${esc(r.url)}">${ico("external")}Open page</a>`
            : ""
        }</div>`,
      ),
      el = $("p-c");
    if ($("p-f"))
      $("p-f").onclick = () => {
        d.close();
        set({ f: F.concat(r.filter) });
        scrollTo({ top: 0 });
      };
    try {
      const c = await sapi("ga4/chart/", { f: [r.filter, "preset:llm"] });
      if (el !== $("p-c")) return;
      if (c.unavailable) return el.remove();
      chart(el, {
        buckets: c.buckets,
        prevBuckets: c.prev_buckets,
        cur: c.series.cur,
        prev: ga.compared(c) ? c.series.prev : null,
        metrics: ["sessions"],
        h: 210,
      });
    } catch (e) {
      if (el === $("p-c")) el.remove();
    }
  }
  const noteBox = (n) => ga.noteBox(n, meta.range.end, () => all());
  $("an").onclick = () => noteBox();
  const wait = (ids, on) => ids.forEach((id) => $(id).classList.toggle("old", on));
  async function lower(me) {
    wait(["pages", "new", "events"], true);
    const fail = (e) => ({ unavailable: { message: e.message }, rows: [], total_rows: 0, failed: true });
    const [p, e] = await Promise.all([sapi("ai-traffic/pages/").catch(fail), sapi("ai-traffic/events/").catch(fail)]);
    if (me !== run) return;
    wait(["pages", "new", "events"], false);
    E = e;
    if (p.unavailable && !p.since && !p.rows?.length) {
      P = null;
      card("pages", "Pages they send people to").querySelector(".bd").innerHTML = empty(
        "Analytics did not answer",
        '<button class="pill" type="button" id="pg-r">Try again</button>',
      );
      $("pg-r").onclick = () => lower(run);
      $("new").hidden = true;
    } else {
      P = p;
      $("new").hidden = false;
      pages();
    }
    events();
  }
  const quiet = () =>
    A.last
      ? [
          `No visits from AI assistants in these dates. The last one was on ${day(A.last, 1)}`,
          '<button class="pill" type="button" data-far>Show the last 3 months</button>',
        ]
      : ["No visits from AI assistants yet", link("See all traffic", go("analytics/"))];
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-fetch]"),
      now = b && $(b.dataset.fetch).querySelector("button");
    if (e.target.closest("[data-far]")) set({ range: "3m", start: null, end: null });
    if (!b) return;
    if (now) now.click();
    b.outerHTML = '<span class="muted">Getting data. This page fills in by itself</span>';
  });
  async function visits(asked) {
    const me = ++run;
    wait(["kp", "plot", "who"], true);
    let m, a, k;
    try {
      [m, a, k] = await Promise.all([
        asked,
        sapi("ai-traffic/"),
        sapi("markers/", { source: "ga4" }).catch(() => ({})),
      ]);
    } catch (e) {
      if (me !== run) return;
      wait(["kp", "plot", "who"], false);
      only(esc(e.message), '<button class="pill" type="button" id="rt">Try again</button>');
      $("rt").onclick = all;
      return;
    }
    if (me !== run) return;
    wait(["kp", "plot", "who"], false);
    meta = m;
    MK = k;
    A = a.unavailable ? null : a;
    K.note(a);
    if (!m.connected) return blank(false);
    if (a.unavailable && a.unavailable.code === "not_synced") return blank(true);
    head();
    if (a.unavailable)
      return (
        only(
          qs.getAll("f").length ? "Analytics did not answer for these filters" : esc(a.unavailable.message),
          qs.getAll("f").length ? '<button class="pill" type="button" id="nf">Remove filters</button>' : "",
        ),
        $("nf") && ($("nf").onclick = () => set({ f: null }))
      );
    if (!A.rows.length) return only(...quiet());
    whole();
    top();
    if (A.total.cur.sessions) return lower(me);
    ["pages", "new", "events"].forEach((id) => ($(id).hidden = true));
  }
  let turn = 0;
  // Google and Analytics end on different days
  async function all() {
    const me = ++turn,
      asked = K.social ? Promise.reject() : sapi("ga4/meta/"),
      g = sapi("meta/", { type: null }).catch(() => null);
    K.answers.load();
    asked.catch(() => null);
    if (!K.social) visits(asked);
    const own = await g,
      m = own && own.earliest ? own : (await asked.catch(() => null)) || own;
    if (me !== turn) return;
    $("bar").hidden = !m || !m.earliest;
    if (m) bar(m, m === own ? "google" : "ga4");
  }
  function top() {
    head();
    metrics();
    numbers();
    draw();
    assistants();
  }
  if (qs.getAll("f").includes("preset:llm")) set({ f: qs.getAll("f").filter((f) => f !== "preset:llm") });
  $("kp").innerHTML = K.skel(4, "kpi");
  $("plot").innerHTML = K.skel(0, "chart");
  K.hold(["who"], 5);
  K.hold(["pages"], 10);
  K.hold(["new", "events"], 6);
  if ("on" in $("g-ai").dataset) ga.fresh("google", "g-fr");
  if ("on" in $("v-ai").dataset) ga.fresh("ga4", "v-fr");
  K.on((ch) => {
    const only = Object.keys(ch).join();
    if (!A || !["m", "v", "who"].includes(only)) return all();
    if (only === "m") metrics();
    if (only === "who") {
      top();
      pages();
      events();
    } else draw();
  });
  K.answers.all = all;
  all();
  K.resize(draw);
})();
