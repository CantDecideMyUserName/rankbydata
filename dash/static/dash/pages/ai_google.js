(function () {
  const { $, M, chart, delta, empty, esc, flag, ga, go, grain, ico, info, kpis, mid, num, pc } = K;
  const { qs, sapi, save, seg, short, site, star, tools } = K;
  const AI = "var(--ic-orange)",
    ALL = "var(--p)",
    SHOW = 10,
    VIEWS = [
      ["all", "All"],
      ["growing", "Growing"],
      ["decaying", "Losing clicks"],
      ["missed", "Shown, not clicked"],
    ],
    COLS = [
      ["clicks", "Clicks"],
      ["impressions", "Impressions"],
      ["ctr", "CTR"],
      ["share", 'Share<span class="hs"> of its Google clicks</span>'],
    ],
    DEVICE = { MOBILE: "mobile", DESKTOP: "desktop", TABLET: "tablet" };
  M["g-all"] = { ...M.clicks, l: "All Google clicks" };
  M["g-ai"] = { ...M.clicks, l: "From AI answers", c: AI };
  let A = null,
    P = null,
    MK = {},
    run = 0;
  const S = { view: "all", q: "", sort: "", dir: -1, all: false };
  const vs = (r, k) => (r.prev ? delta(r.cur[k], r.prev[k], k === "share" ? "pp" : k) : "");
  const open = (f) => esc(go(`google/?${new URLSearchParams({ type: "ai", ...(f && { f }) })}`));
  const width = (v, mx) => `--w:${((100 * v) / (mx || 1)).toFixed(1)}%`;
  const part = (v) => `<span class="shr"><i style="width:${(100 * (v || 0)).toFixed(0)}%"></i></span>${pc(v)}`;

  function card(id, title, extra) {
    const el = $(id);
    el.classList.add("card");
    el.innerHTML = `<div class="ch"><h3>${title}</h3><span class="sp"></span>${extra || ""}</div><div class="bd"></div>`;
    return el;
  }
  // one card instead of the block
  function only(html) {
    ["g-pages", "g-places", "g-kp"].forEach((id) => ($(id).hidden = true));
    $("g-cc").querySelector(".ch").hidden = true;
    $("g-plot").innerHTML = html;
  }
  function whole() {
    ["g-pages", "g-places", "g-kp"].forEach((id) => ($(id).hidden = false));
    $("g-cc").querySelector(".ch").hidden = false;
  }
  function numbers() {
    const t = A.totals,
      cell = (l, k, f, tip) => [l, f(t.cur[k]), vs(t, k), tip];
    kpis($("g-kp"), [
      cell("Clicks", "clicks", num, "Your Google clicks already include these"),
      cell("Share of all clicks", "share", pc, "Clicks from AI answers out of all clicks from Google"),
      cell("Impressions", "impressions", num, "How often an AI answer showed a link to this site"),
      cell("CTR", "ctr", pc, "Clicks out of impressions"),
    ]);
  }
  // its own number, never added
  function discover() {
    const d = A.discover,
      el = $("g-dk");
    el.hidden = !d;
    if (!d) return;
    const cell = (l, k, f, tip) => [l, f(d.cur[k]), vs(d, k), tip],
      to = new URLSearchParams([["type", "ai_disc"], ...qs.getAll("f").map((f) => ["f", f])]);
    el.innerHTML = `<div class="ch"><h3>AI in Discover</h3>${info("Clicks from the AI features inside Google Discover. The numbers above do not include them")}<span class="sp"></span><a class="lk" href="${esc(go(`google/?${to}`))}">See more</a></div><div class="kp"></div>`;
    kpis(el.querySelector(".kp"), [
      cell("Clicks", "clicks", num, "Your Discover clicks already include these"),
      ...(d.cur.discover_clicks == null
        ? []
        : [cell("Share of Discover", "share", pc, "Clicks from AI in Discover out of all clicks from Discover")]),
      cell("Impressions", "impressions", num, "How often an AI feature in Discover showed a link to this site"),
      cell("CTR", "ctr", pc, "Clicks out of impressions"),
    ]);
  }
  // the other chart shows it too
  const noteBox = (n) => ga.noteBox(n, A.range.end, () => K.answers.all());
  $("g-an").onclick = () => noteBox();
  function draw() {
    if (!A || A.unavailable || $("g-kp").hidden) return;
    const s = A.series.cur,
      all = s.google_clicks,
      w = A.totals.prev && A.series.prev;
    $("g-lg").innerHTML =
      `<span style="--c:${ALL}"><i></i>All Google clicks</span><span style="--c:${AI}"><i></i>From AI answers</span>` +
      (w ? `<span class="n"><i class="d"></i>${ga.span(A.compare)}</span>` : "");
    grain($("g-gr"), A, A.range.granularity);
    chart($("g-plot"), {
      same: true,
      buckets: A.buckets,
      prevBuckets: A.prev_buckets,
      cur: { "g-all": all, "g-ai": s.clicks },
      prev: w ? { "g-all": w.google_clicks, "g-ai": w.clicks } : null,
      metrics: ["g-all", "g-ai"],
      updates: MK.updates,
      notes: MK.notes,
      onNote: noteBox,
      more: (i) => [["Share", s.share[i], w ? w.share[i] : null, M.ctr]],
    });
    tools($("g-cc"), "Google AI answers", () =>
      save(
        `${site}-google-ai-answers.csv`,
        [["date", "ai_clicks", "all_google_clicks", "share", "impressions", "ctr"]].concat(
          A.buckets.map((b, i) => [b.start, s.clicks[i], all[i], s.share[i], s.impressions[i], s.ctr[i]]),
        ),
      ),
    );
  }

  const diff = (r) => (r.prev ? r.cur.clicks - r.prev.clicks : 0);
  const PICK = {
    all: [(r) => r.cur.impressions, (r) => r.cur.clicks + r.cur.impressions / 1e9],
    growing: [(r) => diff(r) > 0, diff],
    decaying: [(r) => diff(r) < 0, (r) => -diff(r)],
    missed: [(r) => r.missed, (r) => r.missed],
  };
  function why() {
    if (S.view !== "missed" || P.average_ctr == null) return "";
    return `<p class="why">Shown often, but clicked less than half as often as your average page (CTR ${pc(P.average_ctr)})</p>`;
  }
  const none = () =>
    S.q
      ? "No pages with that text"
      : (S.view === "growing" || S.view === "decaying") && A && !A.totals.prev
        ? A.comparable === false
          ? "No earlier data to compare"
          : "Turn on a comparison to see this"
        : {
            growing: "No page got more clicks than before",
            decaying: "No page lost clicks",
            missed: "No page is shown often without clicks",
          }[S.view] || "No pages in these dates";
  function pages() {
    if (!P) return;
    const had = $("g-pages").querySelector(".fnd"),
      typing = had && document.activeElement === had,
      at = typing && had.selectionStart,
      el = card(
        "g-pages",
        "Pages in AI answers",
        `<div class="vws" role="group" aria-label="Which pages"></div><input class="in fnd" type="search" placeholder="Search pages" aria-label="Search pages" autocomplete="off" value="${esc(S.q)}">`,
      ),
      bd = el.querySelector(".bd");
    seg(el.querySelector(".vws"), VIEWS, S.view, (v) => {
      Object.assign(S, { view: v, sort: "", dir: -1, all: false });
      pages();
      $("g-pages").querySelector(`[data-k="${v}"]`).focus({ preventScroll: true });
    });
    if (P.unavailable) {
      bd.innerHTML = empty(esc(P.unavailable.message), '<button class="pill" type="button" data-more>Try again</button>');
      bd.querySelector("[data-more]").onclick = lower;
      return;
    }
    const [fits, order] = PICK[S.view],
      rows = P.rows
        .filter((r) => fits(r) && r.label.toLowerCase().includes(S.q.toLowerCase()))
        .sort((a, b) =>
          !S.sort
            ? order(b) - order(a)
            : S.sort === "label"
              ? -S.dir * a.label.localeCompare(b.label)
              : S.dir * ((a.cur[S.sort] || 0) - (b.cur[S.sort] || 0)),
        ),
      shown = S.all ? rows : rows.slice(0, SHOW),
      missed = S.view === "missed",
      size = (r) => (missed ? r.cur.impressions : r.cur.clicks),
      mx = Math.max(...rows.map(size), 1),
      head = [["label", "Page"]]
        .concat(missed ? COLS.slice(0, 3) : COLS)
        .map(
          ([k, l]) =>
            `<span><button type="button" data-s="${k}" aria-pressed="${S.sort === k}">${l}${S.sort === k ? (S.dir < 0 ? " ↓" : " ↑") : ""}</button></span>`,
        )
        .join("");
    bd.innerHTML = rows.length
      ? `${why()}<div class="ls"><div class="hd">${head}${missed ? `<span class="mi">Missed<span class="hs"> clicks</span>${info("Extra clicks if people clicked this page as often as your average page")}</span>` : ""}</div>${shown
          .map(
            (r) =>
              `<a class="rw" href="${open(r.filter)}"><span class="nm" title="${esc(r.url)}" style="${width(size(r), mx)}">${mid(r.label)}${r.priority ? star() : ""}</span><span class="vv">${short(r.cur.clicks)}${vs(r, "clicks")}</span><span class="vv">${short(r.cur.impressions)}</span><span class="vv">${pc(r.cur.ctr)}</span><span class="vv">${missed ? num(r.missed) : part(r.cur.share)}</span></a>`,
          )
          .join("")}</div>`
      : empty(none());
    el.classList.toggle("miss", missed);
    if (rows.length)
      el.insertAdjacentHTML(
        "beforeend",
        `<div class="cf"><button class="lk" type="button" data-more${rows.length > SHOW ? "" : " hidden"}>${
          S.all ? "Show fewer" : `Show all ${num(rows.length)}`
        }</button><span class="ct">${P.total_rows > P.rows.length ? `Top ${num(P.rows.length)} of ${num(P.total_rows)} pages` : ""}</span></div>`,
      );
    const more = el.querySelector("[data-more]"),
      q = el.querySelector(".fnd");
    if (more)
      more.onclick = () => {
        S.all = !S.all;
        pages();
      };
    bd.querySelectorAll("[data-s]").forEach((b) => {
      b.onclick = () => {
        S.dir = S.sort === b.dataset.s ? -S.dir : -1;
        S.sort = b.dataset.s;
        pages();
        $("g-pages").querySelector(`[data-s="${S.sort}"]`).focus();
      };
    });
    q.oninput = () => {
      S.q = q.value.trim();
      pages();
    };
    if (typing) {
      q.focus();
      q.setSelectionRange(at, at);
    }
    if (rows.length)
      tools(el, "Pages in AI answers", () =>
        save(
          `${site}-google-ai-pages.csv`,
          [
            ["page", "clicks", "clicks_before", "impressions", "ctr", "all_google_clicks", "share", "missed_clicks"],
          ].concat(
            rows.map((r) => [
              r.url,
              r.cur.clicks,
              r.prev && r.prev.clicks,
              r.cur.impressions,
              r.cur.ctr,
              r.cur.google_clicks,
              r.cur.share,
              r.missed,
            ]),
          ),
        ),
      );
  }
  function places(L) {
    const el = card("g-places", "Countries and devices"),
      bd = el.querySelector(".bd");
    if (L.unavailable) {
      bd.innerHTML = empty(esc(L.unavailable.message), '<button class="pill" type="button" data-more>Try again</button>');
      bd.querySelector("[data-more]").onclick = lower;
      return;
    }
    const list = (rows, icon) => {
      const mx = Math.max(...rows.map((r) => r.cur.clicks), 1);
      return `<div class="ls"><div class="hd"><span></span><span>Clicks</span><span>Share<span class="hs"> of Google clicks</span></span></div>${rows
        .map(
          (r) =>
            `<a class="rw" href="${open(r.filter)}"><span class="nm" style="${width(r.cur.clicks, mx)}">${icon(r)}<span class="t">${esc(r.label)}</span></span><span class="vv">${short(r.cur.clicks)}${vs(r, "clicks")}</span><span class="vv">${part(r.cur.share)}</span></a>`,
        )
        .join("")}</div>`;
    };
    bd.innerHTML = `<div class="duo">${list(L.countries.rows.slice(0, 5), flag)}${list(L.devices.rows, (r) => ico(DEVICE[r.code] || "device"))}</div>`;
    el.insertAdjacentHTML("beforeend", `<div class="cf"><a class="lk" href="${open()}">See more in Performance</a></div>`);
  }
  const wait = (ids, on) => ids.forEach((id) => $(id).classList.toggle("old", on));
  async function lower() {
    const me = run,
      fail = (e) => ({ unavailable: { message: e.message }, rows: [], total_rows: 0 });
    wait(["g-pages", "g-places"], true);
    const [p, l] = await Promise.all([sapi("google-ai/pages/").catch(fail), sapi("google-ai/places/").catch(fail)]);
    if (me !== run) return;
    wait(["g-pages", "g-places"], false);
    P = p;
    pages();
    places(l);
  }
  function quiet() {
    if (qs.getAll("f").length) return K.nothing("No AI answers match these filters");
    return empty(
      A.last
        ? `No AI answer showed this site in these dates. The last one was on ${K.day(A.last, 1)}`
        : "No AI answer has shown this site yet",
    );
  }
  function gone(u) {
    if (u.code === "not_connected")
      return empty(
        "See the clicks you get from AI Overviews and AI Mode, and the pages they show",
        `<a class="pill" href="${esc(go("settings/data/"))}">Connect Google</a>`,
      );
    if (u.code === "not_synced" && !A.through) return empty("No Google data for this site yet", ga.getData("g-fr"));
    const act = {
      too_early: '<button class="pill" type="button" data-recent>Show the last 28 days</button>',
      no_queries: '<button class="pill" type="button" data-nof>Clear filters</button>',
      not_synced: "",
    };
    return empty(esc(u.message), act[u.code] == null ? '<button class="pill" type="button" data-again>Try again</button>' : act[u.code]);
  }
  async function load() {
    const me = ++run;
    wait(["g-kp", "g-plot"], true);
    let a,
      k = {};
    try {
      [a, k] = await Promise.all([sapi("google-ai/"), sapi("markers/", { source: "google" }).catch(() => ({}))]);
    } catch (e) {
      a = { unavailable: { message: e.message }, range: null };
    }
    if (me !== run) return;
    A = a;
    MK = k;
    wait(["g-kp", "g-plot"], false);
    const u = A.unavailable,
      dated = !u || !/^not_/.test(u.code || "not_");
    $("g-sub").textContent = dated ? ga.span(A.range, 1) + (A.notice && !u ? `. ${A.notice}` : "") : "";
    $("g-wn").textContent = (A.warnings || [])[0] || "";
    $("g-wn").hidden = !$("g-wn").textContent;
    $("g-fr").hidden = !!u && !dated;
    discover();
    if (u) only(gone(u));
    else if (!A.totals.cur.impressions && !(A.totals.prev || {}).impressions) only(quiet());
    else {
      whole();
      numbers();
      draw();
      lower();
    }
  }
  $("g-plot").addEventListener("click", (e) => {
    if (e.target.closest("[data-recent]")) K.set({ range: null, start: null, end: null });
    if (e.target.closest("[data-again]")) load();
  });
  $("g-kp").innerHTML = K.skel(4, "kpi");
  $("g-plot").innerHTML = K.skel(innerWidth < 640 ? 200 : 250, "chart");
  K.hold(["g-pages"], SHOW);
  K.hold(["g-places"], 5);
  K.resize(draw);
  K.answers = { load };
})();
