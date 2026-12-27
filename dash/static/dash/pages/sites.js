(function () {
  const {
    $,
    esc,
    num,
    day,
    ico,
    fav,
    M,
    delta,
    qs,
    set,
    api,
    url,
    seg,
    menu,
    toast,
    empty,
    showTip,
    hideTip,
  } = K;
  const SRC = ["bing", "ga4"].includes(qs.get("src")) ? qs.get("src") : "google",
    G4 = SRC === "ga4",
    NAME = { google: "Google", bing: "Bing", ga4: "Analytics" }[SRC];
  const ALL = G4
      ? ["sessions", "engaged", "eng_rate", "key_events", "revenue"]
      : ["clicks", "impressions", "ctr", "position"],
    AI = () => SRC === "google" && (qs.get("type") || "") in K.HIDES,
    hides = (d) => K.HIDES[qs.get("type")].dims.includes(d),
    // no position, no queries
    flat = () => AI() || (SRC === "google" && qs.get("type") === "discover"),
    ms = () => (flat() ? ALL.slice(0, 3) : ALL),
    SUM = ["clicks", "impressions", "sessions", "engaged", "key_events", "revenue"],
    DIMS = {
      google: ["query", "page", "country", "device", "pos", "brand", "preset"],
      bing: ["query", "page", "pos", "brand", "preset"],
      ga4: ["page", "country", "device", "source"],
    }[SRC];
  $("cta").onclick = () => (location.href = K.all("setup/"));
  // dates move along to the other source
  document.querySelectorAll("#tabs a").forEach((a) => {
    const o = K.state();
    ["f", "m", "type", "g"].forEach((k) => o.delete(k));
    if (a.dataset.src !== "google") o.set("src", a.dataset.src);
    a.href = K.all("sites/") + (o.toString() ? `?${o}` : "");
  });
  $("q").insertAdjacentHTML("beforebegin", ico("search"));
  $("q").value = qs.get("q") || "";

  let meta = null,
    whose = {},
    R = null,
    cards = [],
    seq = 0,
    more = {},
    shut = {};
  try {
    shut = JSON.parse(localStorage.getItem("rbd-shut") || "{}");
  } catch (e) {
    shut = {};
  }
  const picked = () => K.metricsOn(ms()),
    metric = () => (picked().includes(qs.get("by")) ? qs.get("by") : picked()[0]),
    hid = () => qs.get("hidden") === "1",
    sort = () => qs.get("sort") || "total",
    view = () => (qs.get("view") === "table" ? "table" : "cards"),
    grp = () => qs.get("grp") || "",
    split = () => qs.get("split") === "1";
  const base = (x) =>
    Object.assign({ source: SRC === "google" ? null : SRC, hidden: hid() ? 1 : null, m: picked()[0] }, x);

  // each site ends on its own last day
  function dress(c, r) {
    const w = []
      .concat(c.warnings || [], r.warnings || [])
      .find((x) => /starts before the first day of data|^Data starts on/.test(x));
    return Object.assign(c, {
      b: c.buckets || r.buckets,
      pb: c.prev_buckets || r.prev_buckets,
      rng: c.range || r.range,
      cmp: r.compare,
      short: c.comparable === false ? w || "Too little data in the earlier dates to compare" : "",
    });
  }
  const live = () => cards.filter((c) => c.has_data && !c.unavailable && !c.hidden),
    tot = (c, w, k) => {
      const t = c.totals && c.totals[w];
      return t ? (t[k] == null && SUM.includes(k) ? 0 : t[k]) : null;
    };
  const dl = (c, k) =>
    !c.totals || (!(c.totals.prev && c.cmp) && !(AI() && c.short))
      ? ""
      : c.short
        ? `<span class="dl flat" data-tip="${esc(c.short)}">no earlier data</span>`
        : delta(tot(c, "cur", k), tot(c, "prev", k), k);
  const link = (d) => {
    const o = K.state(),
      p = { google: "google/", bing: "bing/", ga4: "analytics/" }[SRC];
    o.delete("g");
    return `${K.all()}${d}/${p}${o.toString() ? `?${o}` : ""}`;
  };
  const gain = (c, abs) => {
    const k = metric(),
      a = tot(c, "cur", k),
      b = tot(c, "prev", k);
    if (!c.has_data || c.short || a == null || b == null) return null;
    const v = M[k].flip ? b - a : a - b;
    return abs ? v : b ? v / b : a ? 1e9 : 0;
  };
  const scored = (c) => !!c.score && c.score.now != null,
    TREND = { growing: ["up", "Growing"], steady: ["flat", "Steady"], falling: ["down", "Falling"] },
    trend = (c) => `<span class="dl ${TREND[c.score.trend][0]}">${TREND[c.score.trend][1]}</span>`,
    // | starts a line
    about = (c) => {
      const s = c.score;
      return esc(
        `Score ${s.now} of 100: Google clicks against the best this site has held.${s.before == null ? "" : `|4 weeks earlier: ${s.before}`}${s.starred == null ? "" : `|Starred page groups: ${s.starred}`}`,
      );
    };
  function order(L) {
    const k = metric(),
      s = sort(),
      v =
        {
          total: (c) => (tot(c, "cur", k) == null ? null : M[k].flip ? -tot(c, "cur", k) : tot(c, "cur", k)),
          growth: (c) => gain(c, 1),
          growth_pct: (c) => gain(c),
          down: (c) => (gain(c) == null ? null : -gain(c)),
          score: (c) => (scored(c) ? -c.score.now : null),
          az: () => 0,
        }[s] || (() => 0);
    return L.slice().sort(
      (a, b) =>
        (s !== "score" && b.favourite - a.favourite) || (v(a) == null) - (v(b) == null) || v(b) - v(a) || a.domain.localeCompare(b.domain),
    );
  }

  function spark(c, H) {
    const ks = picked();
    if (ks.length < 2) return line1(c, H, ks[0]);
    const z = ks.map((k) => line1(c, H, k, 1));
    return `${
      z[0].replace(/>.*/, ">") +
      z
        .reverse()
        .map((s) => s.slice(s.indexOf(">") + 1, -6))
        .join("")
    }</svg>`;
  }
  function line1(c, H, k, many) {
    const S = c.ser[k] || {},
      col = many ? M[k].c : "var(--p)",
      a = S.cur || [],
      p = (!many && c.cmp && !c.short && S.prev) || [],
      W = 300,
      dot = a.length > 1 && c.b[a.length - 1] && c.b[a.length - 1].partial,
      flip = M[k].flip,
      all = a.concat(p).filter((v) => v != null),
      hi = Math.max(...all, flip ? 1 : 1e-6),
      lo = flip ? Math.min(...all, hi) : 0,
      n = a.length,
      x = (i) => (n > 1 ? (W * i) / (n - 1) : W / 2),
      y = (v) => {
        const t = (v - lo) / (hi - lo || 1);
        return 3 + (flip ? t : 1 - t) * (H - 8);
      };
    const line = (z) => {
        let s = "",
          on = 0;
        z.forEach((v, i) => {
          if (v == null || i >= n) {
            on = 0;
            return;
          }
          s += `${(on ? "L" : "M") + x(i).toFixed(1)} ${y(v).toFixed(1)}`;
          on = 1;
        });
        return s;
      },
      v = 'vector-effect="non-scaling-stroke" fill="none"',
      d = line(a);
    return `<svg class="sprk" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="width:100%;height:${H}px" aria-hidden="true">${many || flip || a.includes(null) || n < 2 ? "" : `<path d="${d}L${W} ${H}L0 ${H}Z" fill="var(--p)" opacity=".07"/>`}${p.length ? `<path d="${line(p)}" ${v} stroke="#C4C7CD" stroke-width="1.25" stroke-dasharray="3 3"/>` : ""}${n === 1 && a[0] != null ? `<path d="M0 ${y(a[0])}L${W} ${y(a[0])}" ${v} stroke="${col}" stroke-width="2"/>` : `<path d="${dot ? line(a.slice(0, -1)) : d}" ${v} stroke="${col}" stroke-width="2" stroke-linejoin="round"/>${dot ? `<path d="${line(a.map((q, i) => (i < n - 2 ? null : q)))}" ${v} stroke="${col}" stroke-width="2" stroke-dasharray="2 3"/>` : ""}`}</svg>`;
  }
  const bn = (c) =>
    `<button class="ib s${c.favourite ? " on" : ""}" data-star="${esc(c.domain)}" aria-pressed="${c.favourite}" aria-label="Favourite ${esc(K.nm(c.domain))}" data-tip="Favourite">${ico("star")}</button><button class="ib s" data-more="${esc(c.domain)}" aria-haspopup="true" aria-label="Actions for ${esc(K.nm(c.domain))}">${ico("more")}</button>`;
  // only when behind the others
  const late = (c) => {
    const top = Math.max(...live().map((x) => new Date(x.rng.end)));
    return top - new Date(c.rng.end) > 3 * 864e5 ? `to ${day(c.rng.end)}` : "";
  };
  const teamOf = (c) => (whose[c.domain] || {}).team || "",
    roleOf = (c) => (whose[c.domain] || {}).role || "owner",
    works = (c) => !["viewer", "contributor"].includes(roleOf(c)),
    team = (c) =>
      teamOf(c) ? `<span class="lb tm" data-tip="Shared by ${esc(teamOf(c))}">${ico("users")}<span class="t">${esc(teamOf(c))}</span></span>` : "";
  function card(c) {
    const k = metric(),
      P = picked(),
      old = late(c);
    return `<article class="card st" data-live><div class="a">${fav(c.domain)}<a class="t" href="${esc(link(c.domain))}">${esc(K.nm(c.domain))}</a>${team(c)}${bn(c)}</div>${
      P.length > 1
        ? `<div class="mx${P.length + !!c.score > 4 ? " five" : ""}">${P.map(
            (x) =>
              `<div><span class="muted"><i style="background:${M[x].c}"></i>${M[x].l}</span><b>${M[x].s(tot(c, "cur", x))}</b>${c.short ? "" : dl(c, x)}</div>`,
          ).join("")}${
            c.score
              ? `<div><span class="muted">Score</span>${scored(c) ? `<span class="sc" tabindex="0" data-tip="${about(c)}"><b>${c.score.now}</b>${trend(c)}</span>` : `<span class="sc" tabindex="0" data-tip="${esc(c.score.reason)}"><b>-</b></span>`}</div>`
              : ""
          }</div>`
        : `<div class="b"><strong>${M[k].s(tot(c, "cur", k))}</strong><span class="muted">${M[k].l === "CTR" ? "CTR" : M[k].l.toLowerCase()}</span>${dl(c, k)}<span class="sp"></span>${old ? `<span class="muted">${old}</span>` : ""}${
            !c.score
              ? ""
              : scored(c)
                ? `<span class="sc" tabindex="0" data-tip="${about(c)}"><span class="muted">Score</span><b>${c.score.now}</b>${trend(c)}</span>`
                : `<span class="sc muted" tabindex="0" data-tip="${esc(c.score.reason)}">No score</span>`
          }</div>`
    }${spark(c, 52)}</article>`;
  }
  function table(L) {
    const k = metric(),
      hs = (x) => (x === k ? "" : "hs"),
      th = (x) =>
        `<button aria-pressed="${picked().includes(x)}" data-th="${x}">${M[x].l}${x === k && sort() === "total" ? " ↓" : ""}</button>`;
    return `<div class="wrap"><section class="card full"><div class="tw">${K.table(
      [
        ["Site"],
        ...ms().map((x) => [th(x), hs(x)]),
        ...(SRC === "google" ? [[`<button aria-pressed="${sort() === "score"}" data-low>Score${sort() === "score" ? " ↑" : ""}</button>`, "sc1"]] : []),
        [picked().length > 1 ? "By day" : `${M[k].l} by day`, "hs sp1"],
        ["On Google", "hs"],
        ["Data to", "hs"],
        ['<span class="sr">Actions</span>', "ac1"],
      ],
      L.map((c) => [
        `<span class="cell">${fav(c.domain)}<a class="t" href="${esc(link(c.domain))}">${esc(K.nm(c.domain))}</a>${team(c)}</span>`,
        ...ms().map((x) => `${M[x].f(tot(c, "cur", x))} ${c.short && x !== k ? "" : dl(c, x)}`),
        ...(SRC === "google"
          ? [scored(c) ? `<span tabindex="0" data-tip="${about(c)}">${c.score.now} ${trend(c)}</span>` : `<span tabindex="0" data-tip="${esc((c.score || {}).reason || "")}">-</span>`]
          : []),
        spark(c, 36),
        c.index && c.index.pct != null
          ? `<span tabindex="0" data-tip="${num(c.index.indexed)} of ${num(c.index.total)} checked pages are on Google.${c.index.pending ? `|${num(c.index.pending)} more not checked yet.` : ""}">${Math.round(c.index.pct)}%</span>`
          : "-",
        day(c.rng.end),
        `<span>${bn(c)}</span>`,
      ]),
    )}</div></section></div>`;
  }
  const show = (L) =>
    view() === "table"
      ? table(L)
      : `<div class="wrap gd ${L.length === 3 ? "three" : L.length < 5 ? "two" : ""}">${L.map(card).join("")}</div>`;
  const pf = () => meta.portfolios || [],
    inGrp = (c) => {
      const g = grp();
      return !g || (g === "fav" ? c.favourite : g === "none" ? !c.portfolios.length : c.portfolios.includes(+g));
    },
    hit = (c) => {
      const q = $("q").value.trim().toLowerCase();
      return !q || `${c.domain} ${c.name} ${teamOf(c)}`.toLowerCase().includes(q);
    };

  const open = (id) => !!$("q").value.trim() || (id in more ? more[id] : id === "hidden" || !live().length);
  function box(id, title, L, act) {
    if (!L.length) return "";
    const on = open(id);
    return `<div class="ch"><button class="fo" data-all="${id}" aria-expanded="${on}">${ico("chevronDown")}<span><b>${num(L.length)}</b> ${title}</span></button><span class="sp"></span>${act || ""}</div>${
      on
        ? `<div class="wt">${L.map((c) => `<div class="wi">${fav(c.domain)}<a class="t" href="${esc(link(c.domain))}">${esc(K.nm(c.domain))}</a>${id === "hidden" ? `<button class="lk" style="margin:0" data-unhide="${esc(c.domain)}">Show</button>` : `<button class="ib s" data-more="${esc(c.domain)}" aria-haspopup="true" aria-label="Actions for ${esc(K.nm(c.domain))}">${ico("more")}</button>`}</div>`).join("")}</div>`
        : ""
    }`;
  }
  function draw() {
    if (!R) return;
    const none = !cards.length && !R.counts.hidden && !qs.getAll("f").length;
    ["bar", "tools"].forEach((id) => ($(id).hidden = none));
    [$("gm"), $("so")].forEach((x) => (x.hidden = false));
    if (none) {
      $("rest").innerHTML = "";
      $("list").innerHTML =
        `<div class="wrap"><section class="card full">${empty("<b>No sites yet</b>", `<span>Pick your first one from Search Console.</span><a class="pill" href="${K.all("setup/")}">${ico("plus")}Add site</a>`)}</section></div>`;
      return;
    }
    const on = cards.filter((c) => !c.hidden),
      L = order(live().filter((c) => inGrp(c) && hit(c))),
      rest = on.filter((c) => !live().includes(c) && inGrp(c) && hit(c)),
      k = metric(),
      P = pf(),
      g = grp(),
      nh = R.counts.hidden;
    const gn = (f) => on.filter(f).length,
      cur = P.find((p) => String(p.id) === g);
    menu(
      $("gm"),
      "folder",
      g === "fav" ? "Favourites" : g === "none" ? "Not in a portfolio" : cur ? esc(cur.name) : "All sites",
      [
        ["", "All sites", gn(() => 1)],
        ["fav", "Favourites", gn((c) => c.favourite) || "0"],
        ...(P.length
          ? [
              null,
              ...P.map((p) => [p.id, esc(p.name), p.sites.length || "0"]),
              ["none", "Not in a portfolio", gn((c) => !c.portfolios.length) || "0"],
              null,
              ["split", split() ? "One list" : "Split by portfolio"],
            ]
          : [null, ["new", "New portfolio"]]),
        null,
        ["hidden", hid() ? "Leave out hidden" : "Show hidden", nh || "0"],
      ],
      g,
      (v) =>
        v === "new"
          ? (location.href = K.all("portfolios/?new=1"))
          : v === "split"
            ? set({ split: split() ? null : 1 })
            : v === "hidden"
              ? set({ hidden: hid() ? null : 1 })
              : set({ grp: v || null }),
      { active: !!g },
    );
    const lk = M[k].l === "CTR" ? "CTR" : M[k].l.toLowerCase(),
      SO = {
        total: M[k].flip ? "Best position" : M[k].k === "pp" ? `Highest ${lk}` : `Most ${lk}`,
        growth: "Biggest gain",
        growth_pct: "Biggest gain in %",
        down: "Biggest drop in %",
        ...(SRC === "google" ? { score: "Lowest score" } : {}),
        az: "A to Z",
      };
    menu($("so"), "sort", SO[sort()] || SO.az, Object.entries(SO), sort(), (v) =>
      set({ sort: v === "total" ? null : v }),
    );
    seg(
      $("vw"),
      [
        ["cards", `${ico("cards")}<span class="w">Cards</span>`],
        ["table", `${ico("table")}<span class="w">Table</span>`],
      ],
      view(),
      (v) => set({ view: v === "cards" ? null : v }),
    );
    const sec = (id, name, X, p) =>
      `<details class="sec" data-s="${id}"${shut[id] ? "" : " open"}><summary>${ico("chevronDown")}${p ? `<i class="dt" style="background:${tint(p.color)}"></i>` : ""}${esc(name)}<span class="muted">${X.length}</span><span class="sp"></span>${p ? `<a class="lk" href="${K.all(`portfolios/?p=${p.id}`)}">Open</a>` : ""}</summary>${X.length ? show(X) : `<div class="wrap"><section class="card full">${empty("<b>No data yet</b>", "<span>No site in this portfolio has data.</span>")}</section></div>`}</details>`;
    $("list").innerHTML =
      split() && P.length && !g
        ? P.map((p) =>
            sec(
              `p${p.id}`,
              p.name,
              L.filter((c) => c.portfolios.includes(p.id)),
              p,
            ),
          ).join("") +
          (L.some((c) => !c.portfolios.length)
            ? sec(
                "none",
                "Not in a portfolio",
                L.filter((c) => !c.portfolios.length),
              )
            : "")
        : L.length
          ? show(L)
          : `<div class="wrap"><section class="card full">${empty(`<b>${$("q").value.trim() ? (rest.length ? "No site with data matches" : "No site matches") : "No data yet"}</b>`, g || $("q").value.trim() ? `${$("q").value.trim() ? "" : "<span>No site here has data.</span>"}<button class="pill" type="button" data-every>Show all sites</button>` : rest.length ? "<span>Numbers show here once a site has data.</span>" : `<span>Add a site to see its numbers here.</span><a class="pill" href="${K.all("setup/")}">${ico("plus")}Add site</a>`)}</section></div>`;
    document.querySelectorAll(".sec").forEach(
      (d) =>
        (d.ontoggle = () => {
          shut[d.dataset.s] = !d.open;
          try {
            localStorage.setItem("rbd-shut", JSON.stringify(shut));
          } catch (e) {
            return;
          }
        }),
    );
    // those load on top of the page
    const wait = rest.filter((c) => c.connected && !c.unavailable && !c.through && !soon[c.domain]),
      out = rest.filter((c) => !c.connected);
    const why = (c) => c.connected && !c.unavailable && c.through,
      bad = rest.filter((c) => c.connected && c.unavailable),
      hs = cards.filter((c) => c.hidden && hit(c));
    const more0 =
      box("nodata", "with no data in these dates", rest.filter(why)) +
      box("bad", bad[0] ? `not shown. ${esc(bad[0].unavailable.message)}` : "", bad) +
      box(
        "wait",
        "waiting for first data",
        wait,
        wait.some(works) && `<button class="pill" id="sy">${ico("refresh")}Get data</button>`,
      ) +
      box(
        "off",
        `not connected to ${NAME}`,
        out,
        out.some((c) => !teamOf(c)) && `<a class="pill" href="${K.all("account/connections/")}">${ico("plug")}Connect</a>`,
      ) +
      (hid()
        ? box("hidden", "hidden", hs, '<button class="pill" data-hid>Close</button>')
        : nh
          ? `<div class="ch"><button class="fo" data-hid aria-expanded="false">${ico("chevronDown")}<span><b>${num(nh)}</b> hidden</span></button></div>`
          : "");
    $("rest").innerHTML = more0 ? `<section class="card full rs">${more0}</section>` : "";
  }
  // first import, shown until it ends
  let soon = {};
  const progress = () =>
    K.importing((r, more) => {
      const was = Object.keys(soon).join();
      soon = Object.fromEntries(r.sites.filter((x) => /waiting|running/.test(x.state)).map((x) => [x.domain, x]));
      if (more) load();
      else if (was !== Object.keys(soon).join()) draw();
    });
  async function start(b) {
    b.disabled = true;
    try {
      const r = await api("setup/first-sync/", { body: { source: SRC } });
      toast(
        r.sites.length
          ? `Getting data for ${r.sites.length} ${r.sites.length === 1 ? "site" : "sites"}`
          : "No site is waiting for data",
      );
      progress();
    } catch (e) {
      toast(e.message, 1);
    }
    b.disabled = false;
  }
  async function renew(c) {
    try {
      await api(`s/${encodeURIComponent(c.domain)}/fresh/`, { body: { source: SRC } });
      toast(`Getting new data for ${K.nm(c.domain)}`);
    } catch (e) {
      toast(e.message, 1);
    }
  }
  // stored colour, shown colour
  const TINT = { "#7e22ce": "p700", "#c084fc": "p400", "#3f434b": "ink-2", "#70757f": "muted", "#a3a7af": "faint" },
    tint = (c) => (TINT[String(c).toLowerCase()] ? `var(--${TINT[String(c).toLowerCase()]})` : K.slot(c)[1]);

  // Google shares no searches here
  function trim(m) {
    if (!AI()) return [];
    const words = hides("device") ? /^(query|pos|brand|preset|device):/ : /^(query|pos|brand|preset):/,
      saved = (f) => (m.saved_filters || []).find((x) => f === `saved:${x.id}`),
      bad = (f) => words.test(f) || (saved(f) && new URLSearchParams(saved(f).params).getAll("f").some((x) => words.test(x))),
      F = qs.getAll("f"),
      names = F.filter(bad).map((f) => (m.chips.find((c) => c.f === f) || { label: f }).label);
    if (!names.length) return [];
    qs.delete("f");
    F.filter((f) => !bad(f)).forEach((f) => qs.append("f", f));
    K.address(`${location.pathname}?${qs}`);
    return names;
  }
  const without = (names) =>
    names.length
      ? [
          `${names.length > 1 ? `${names.length} filters` : `Filter "${names[0]}"`} removed. ${K.HIDES[qs.get("type")].why}.`,
        ]
      : [];
  async function load(fresh) {
    const me = ++seq;
    if (!R || fresh) $("list").innerHTML = `<div class="wrap gd two">${'<div class="sk fsk"></div>'.repeat(4)}</div>`;
    else $("list").classList.add("old");
    try {
      let [m, own] = await Promise.all([api(url("overview/meta/", base())), api("sites/").catch(() => ({ sites: [] }))]);
      if (me !== seq) return;
      const gone = trim(m);
      if (gone.length) m = await api(url("overview/meta/", base()));
      if (me !== seq) return;
      meta = m;
      whose = Object.fromEntries(own.sites.map((s) => [s.domain, s]));
      paint();
      const all = await Promise.all(
          picked().map(async (k) => {
            const r = await api(url("overview/cards/", base({ m: k })));
            return { k, r, c: r.cards.map((c) => dress(c, r)) };
          }),
        ),
        { r, c } = all[0];
      if (me !== seq) return;
      c.forEach((x) => {
        x.ser = {};
        all.forEach((z) => (x.ser[z.k] = (z.c.find((y) => y.domain === x.domain) || {}).series));
      });
      R = r;
      cards = c;
      K.note({
        warnings: without(gone).concat(
          m.warnings || [],
          (r.warnings || []).filter((w) => !/first day of data|^Data starts/.test(w)),
        ),
      });
      draw();
    } catch (e) {
      if (me !== seq) return;
      R = null;
      $("tools").hidden = true;
      $("rest").innerHTML = "";
      $("list").innerHTML =
        `<div class="wrap"><section class="card full">${empty(esc(e.message), '<button class="pill" id="again">Try again</button>')}</section></div>`;
    }
    $("list").classList.remove("old");
  }
  // dates asked for, even without data
  const asked = (m) => {
    const st = m.state,
      c = m.compare_options.find((x) => x.id === st.cmp && x.start);
    return m.compare || st.cmp === "off" ? m : { ...m, compare: c || { start: st.cstart, end: st.cend } };
  };
  function paint() {
    K.bar(asked(meta), {
      metrics: ms(),
      types: SRC === "google" && meta.search_types,
      dims: flat() ? DIMS.filter((d) => d === "page" || (AI() && /country|device/.test(d) && !hides(d))) : DIMS,
    });
    document.body.classList.remove("mc");
    // kit ties this to one site
    if ($("fs"))
      $("fs").onsubmit = async (e) => {
        e.preventDefault();
        const p = new URLSearchParams();
        qs.getAll("f").forEach((x) => p.append("f", x));
        try {
          await api("saved-filters/", {
            body: { name: e.target.name.value.trim(), site: null, source: SRC, params: p.toString() },
          });
          toast("Saved");
          load();
        } catch (x) {
          toast(x.message, 1);
        }
      };
  }
  K.on((ch) => (Object.keys(ch).every((k) => ["sort", "by", "grp", "view", "split"].includes(k)) ? draw() : load()));

  const by = (d) => cards.find((c) => c.domain === d);
  async function pref(d, body, say) {
    const c = by(d);
    try {
      const r = await api(`prefs/${encodeURIComponent(d)}/`, { method: "PUT", body });
      if (c.hidden !== r.hidden) R.counts.hidden += r.hidden ? 1 : -1;
      c.favourite = r.favourite;
      c.hidden = r.hidden;
      if (r.hidden && !hid()) cards = cards.filter((x) => x !== c);
      toast(say);
      draw();
      const b = document.querySelector(`[data-star="${CSS.escape(d)}"]`);
      if (b && "favourite" in body) b.focus();
    } catch (e) {
      toast(e.message, 1);
    }
  }
  let from = null;
  const shutMenu = (back) => {
    if ($("sm")) {
      $("sm").remove();
      if (back && from && from.isConnected) from.focus();
    }
  };
  function siteMenu(b) {
    const c = by(b.dataset.more);
    if (!c) return;
    if ($("sm") && from === b) return shutMenu(1);
    shutMenu();
    from = b;
    const o = (k, i, t, on, off) =>
      `<button class="o" role="menuitem" data-a="${k}" aria-pressed="${!!on}"${off ? " disabled" : ""}>${i}<span class="t">${t}</span>${on ? ico("check") : ""}</button>`;
    document.body.insertAdjacentHTML(
      "beforeend",
      `<div class="pop" id="sm" role="menu" aria-label="${esc(K.nm(c.domain))}">${o("fav", ico("star"), "Favourite", c.favourite)}${o("hide", ico("impressions"), c.hidden ? "Show site" : "Hide site")}${c.connected && c.through ? o("sync", ico("refresh"), "Get data") : ""}<hr><div class="ng">Portfolios</div>${pf()
        .map((p) =>
          o(
            `p${p.id}`,
            `<i class="dt" style="background:${tint(p.color)}"></i>`,
            esc(p.name),
            c.portfolios.includes(p.id),
            !p.mine && !p.can_edit,
          ),
        )
        .join("")}${o("new", ico("plus"), "New portfolio")}</div>`,
    );
    const s = $("sm");
    K.place(s, b);
    s.querySelector("button").focus();
    s.onkeydown = (e) => {
      const B = [...s.querySelectorAll("button:not(:disabled)")],
        i = B.indexOf(document.activeElement);
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        B[(i + (e.key === "ArrowDown" ? 1 : B.length - 1)) % B.length].focus();
      }
      if (e.key === "Tab") shutMenu();
    };
    s.onclick = async (e) => {
      const x = e.target.closest("button");
      if (!x) return;
      const a = x.dataset.a;
      if (a === "new") return (location.href = K.all(`portfolios/?new=${encodeURIComponent(c.domain)}`));
      if (a === "fav") {
        shutMenu();
        return pref(
          c.domain,
          { favourite: !c.favourite },
          c.favourite ? "Removed from favourites" : "Added to favourites",
        );
      }
      if (a === "sync") {
        shutMenu(1);
        return renew(c);
      }
      if (a === "hide") {
        shutMenu();
        return pref(c.domain, { hidden: !c.hidden }, c.hidden ? "Site shown" : "Site hidden");
      }
      const p = pf().find((y) => `p${y.id}` === a),
        on = c.portfolios.includes(p.id);
      x.disabled = true;
      try {
        const z = await api(`portfolios/${p.id}/sites/${encodeURIComponent(c.domain)}/`, {
          method: on ? "DELETE" : "PUT",
        });
        p.sites = z.item.sites;
        c.portfolios = on ? c.portfolios.filter((y) => y !== p.id) : c.portfolios.concat(p.id);
        shutMenu(1);
        toast((on ? "Removed from " : "Added to ") + p.name);
        draw();
      } catch (y) {
        x.disabled = false;
        toast(y.message, 1);
      }
    };
  }
  document.addEventListener("click", (e) => {
    const t = (s) => e.target.closest(s);
    let x;
    if ((x = t("[data-more]"))) return siteMenu(x);
    if (!t("#sm")) shutMenu();
    if ((x = t("[data-star]"))) {
      const c = by(x.dataset.star);
      return pref(
        c.domain,
        { favourite: !c.favourite },
        c.favourite ? "Removed from favourites" : "Added to favourites",
      );
    }
    if ((x = t("[data-unhide]"))) return pref(x.dataset.unhide, { hidden: false }, "Site shown");
    if ((x = t("[data-all]"))) {
      more[x.dataset.all] = !open(x.dataset.all);
      return draw();
    }
    if (t("[data-hid]")) return set({ hidden: hid() ? null : 1 });
    if ((x = t("[data-th]"))) {
      const k = x.dataset.th,
        P = picked();
      return set(
        P.includes(k)
          ? { by: k, sort: null }
          : P.length > 1
            ? { m: ms().filter((y) => y === k || P.includes(y)).join(","), by: k, sort: null }
            : { m: k, by: null, sort: null },
      );
    }
    if (t("[data-low]")) return set({ sort: "score" });
    if ((x = t("#sy"))) return start(x);
    if (t("#again")) return load(1);
    if (t("[data-every]")) {
      $("q").value = "";
      return set({ q: null, grp: null });
    }
    if ((x = t(".tw tbody tr")) && !t("a, button")) x.querySelector("a").click();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") shutMenu(1);
    if (e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) {
      e.preventDefault();
      $("q").focus();
    }
  });
  addEventListener("scroll", () => shutMenu(), { passive: true });
  $("list").onpointermove = (e) => {
    const a = e.target.closest(".st, tbody tr"),
      s = a && a.querySelector(".sprk");
    if (e.target.closest("[data-tip]")) return;
    if (!s || e.target.closest(".ib")) return hideTip();
    const r = s.getBoundingClientRect();
    if (e.clientY < r.top - 4 || e.clientY > r.bottom + 4 || e.clientX < r.left || e.clientX > r.right)
      return hideTip();
    const c = by(a.querySelector("[data-more]").dataset.more),
      n = c.b.length,
      i = Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left) / r.width) * (n - 1)))),
      p = c.cmp && !c.short && c.series.prev,
      one = picked().length < 2,
      x = r.left + (n > 1 ? (r.width * i) / (n - 1) : r.width / 2);
    showTip(
      K.card({
        title: K.when(c.b[i]),
        tag: c.b[i] && c.b[i].partial && "Not final",
        vs: p && c.pb && c.pb[i] && `vs ${K.when(c.pb[i], 1)}`,
        rows: picked().map((k) => {
          const S = c.ser[k] || {};
          return K.line(one ? { ...M[k], c: "var(--p)" } : M[k], (S.cur || [])[i], (S.prev || [])[i], !!p, c.b[i] && c.b[i].partial);
        }),
      }),
      x,
      r.top,
      0,
      r.height,
    );
    K.hair(r, x);
  };
  $("list").onpointerleave = hideTip;
  let qt;
  $("q").oninput = () => {
    clearTimeout(qt);
    qt = setTimeout(() => {
      const v = $("q").value.trim();
      v ? qs.set("q", v) : qs.delete("q");
      K.address(location.pathname + (qs.size ? `?${qs}` : ""));
      draw();
    }, 120);
  };
  load();
  progress();
})();
