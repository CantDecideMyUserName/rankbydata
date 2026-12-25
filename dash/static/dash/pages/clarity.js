(function () {
  const { $, esc, num, short, pc, day, ico, site, qs, set, sapi, seg, menu, kpis, dialog, drawer, stat } = K;
  const { M, chart, spark, table, tools, save, toast, skel, empty, delta, path, mid } = K;
  const PROBLEMS = {
    rage_clicks: ["Rage clicks", "clicks", "Many fast clicks in one spot"],
    dead_clicks: ["Dead clicks", "close", "Clicks that did nothing"],
    quick_backs: ["Quick backs", "refresh", "Opened a page and went straight back"],
    excessive_scroll: ["Excessive scrolling", "chevronUpDown", "Scrolled more than expected"],
    script_errors: ["Script errors", "alert", "The page had a script error"],
    error_clicks: ["Error clicks", "target", "A click caused an error"],
  };
  const P = Object.keys(PROBLEMS),
    SHARES = P.map((k) => `${PROBLEMS[k][0]}, % of sessions`),
    RANGES = [
      ["7d", "Last 7 days"],
      ["28d", "Last 28 days"],
      ["3m", "Last 3 months"],
      ["6m", "Last 6 months"],
      ["12m", "Last 12 months"],
    ];
  // fewer problems is the good colour
  const fewer = (a, b) => delta(a, b, "pp").replace(/dl (up|down)/, (_, c) => (c === "up" ? "dl down" : "dl up"));
  P.forEach((k) => (M[k] = { l: PROBLEMS[k][0], i: PROBLEMS[k][1], c: "var(--p)", f: pc, s: pc, k: "pp" }));
  const time = (v) =>
      v == null ? "-" : v < 60 ? `${Math.round(v)}s` : `${Math.floor(v / 60)}m ${Math.round(v % 60)}s`,
    // the API sends 0 to 100
    part = (o, k) => (o && o[k] && o[k].percent != null ? o[k].percent / 100 : null),
    depth = (v) => (v == null ? "-" : `${Math.round(v)}%`),
    show = (id, on) => ($(id).hidden = !on);
  let D = null,
    pick = "sessions",
    sort = "sessions",
    more = false,
    run = 0,
    tries = 0,
    timer;

  const range = () => (qs.get("start") && qs.get("end") ? "custom" : qs.get("range") || "28d");
  async function load() {
    const me = ++run,
      old = ["kp", "cc", "pb", "pg", "tri"];
    clearTimeout(timer);
    old.forEach((i) => $(i).classList.add("old"));
    let d;
    try {
      d = await sapi("clarity/", {
        range: range() === "custom" ? null : range(),
        start: qs.get("start"),
        end: qs.get("end"),
      });
    } catch (e) {
      if (me !== run) return;
      ["kp", "cn", "st", "cc", "pb", "pg", "tri", "bar"].forEach((i) => show(i, false));
      show("none", true);
      $("none").innerHTML = empty(esc(e.message), '<button class="pill" type="button" id="rt">Try again</button>');
      $("rt").onclick = load;
      return;
    }
    if (me !== run) return;
    old.forEach((i) => $(i).classList.remove("old"));
    D = d;
    draw();
    // the other tables follow in the background
    if (D.connection && !D.connection.last_error && D.totals && !D.pages.count && tries++ < 8)
      timer = setTimeout(load, 5000);
  }

  function draw() {
    const t = D.totals,
      c = D.connection;
    show("cn", !c && D.can_manage);
    show("st", !!c);
    show("bar", D.has_data);
    ["kp", "pb"].forEach((i) => show(i, !!t));
    show("cc", !!t && D.days.length > 1);
    ["pages", "devices", "countries", "sources"].forEach((k) => show(k === "pages" ? "pg" : k, !!t && !!D[k].count));
    show("tri", !!t && ["devices", "countries", "sources"].some((k) => D[k].count));
    $("sub").textContent = t
      ? `${site}, ${K.ga.span({ start: D.days[0].date, end: D.days[D.days.length - 1].date }, 1)}`
      : site;
    status(c);
    show("none", !t && (!!c || !D.can_manage || D.has_data));
    if (!t)
      $("none").innerHTML = D.has_data
        ? empty(
            "No numbers in these dates",
            '<button class="pill" type="button" id="wide">Show the last 28 days</button>',
          )
        : empty(
            c
              ? "No numbers yet. They come with the next update"
              : "The owner of this site can connect Microsoft Clarity here",
          );
    if ($("wide")) $("wide").onclick = () => set({ range: "28d", start: null, end: null });
    if (!D.has_data) return;
    const on = range(),
      name = RANGES.find((r) => r[0] === on);
    menu(
      $("b-r"),
      "calendar",
      name ? name[1] : K.ga.span(D.range, D.range.end.slice(0, 4) !== String(new Date().getFullYear())),
      RANGES,
      on,
      (k) => set({ range: k, start: null, end: null }),
    );
    if (!t) return;
    const p = D.previous || {},
      d = (k, how) => (D.previous && t[k] != null && p[k] != null ? delta(t[k], p[k], how) : "");
    kpis($("kp"), [
      ["Sessions", short(t.sessions), d("sessions", "pct"), t.bots ? `${num(t.bots)} of them bots` : ""],
      ["Users", short(t.users), d("users", "pct"), "Added up by day"],
      ["Pages per session", t.pages_per_session == null ? "-" : t.pages_per_session.toFixed(1), ""],
      ["Active time", time(t.active_seconds), d("active_seconds", "pct"), "Average for a session, without idle time"],
      ["Scroll depth", depth(t.scroll_depth), "", "How far down the page people get, on average"],
    ]);
    plot();
    problems();
    pages();
    ["devices", "countries", "sources"].forEach(small);
  }

  function status(c) {
    if (!c) return;
    const text = c.last_error
      ? `The last update did not work. ${c.last_error}`
      : `${D.through ? `Data to ${day(D.through)}. ` : ""}Updates up to twice a day`;
    $("st").innerHTML = `${ico(c.last_error ? "alert" : "check")}<b>Clarity is connected</b><span class="muted">${esc(
      text,
    )}</span><span class="sp"></span><a class="pill" target="_blank" rel="noopener" href="${esc(c.open_url)}">${ico(
      "external",
    )}Open Clarity</a>${D.can_manage ? '<button class="pill" type="button" id="dc">Disconnect</button>' : ""}`;
    if ($("dc")) $("dc").onclick = leave;
  }

  function leave() {
    const d = dialog(
      "dcd",
      "sm",
      '<form class="fm"><h3 style="margin:0">Disconnect Clarity?</h3><p class="muted" style="margin:0">The numbers already saved stay.</p><div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="dk">Disconnect</button></div></form>',
    );
    d.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      const b = d.querySelector(".dk");
      b.disabled = true;
      try {
        await sapi("clarity/connection/", {}, { method: "DELETE", state: false });
        d.close();
        toast("Disconnected");
        load();
      } catch (x) {
        b.disabled = false;
        toast(x.message, 1);
      }
    };
  }

  const value = (o, k) => (k === "sessions" ? o.sessions : part(o, k));
  function plot() {
    if (!D || !D.totals || D.days.length < 2) return;
    chart($("plot"), {
      buckets: D.days.map((d) => ({ start: d.date, end: d.date })),
      cur: { [pick]: D.days.map((d) => value(d, pick)) },
      metrics: [pick],
      h: innerWidth < 640 ? 210 : 250,
    });
    $("lg").innerHTML =
      `<span style="--c:${M[pick].c}"><i></i>${M[pick].l}${pick === "sessions" ? "" : ", share of sessions"}</span>${
        pick === "sessions" ? "" : '<button class="lk" type="button" id="back">Show sessions</button>'
      }`;
    if ($("back")) $("back").onclick = () => choose("sessions");
    tools($("cc"), "Clarity by day", () =>
      save(
        `${site}-clarity.csv`,
        [["date", "sessions", "users", ...SHARES]].concat(
          D.days.map((d) => [d.date, d.sessions, d.users, ...P.map((k) => d[k].percent)]),
        ),
      ),
    );
  }
  function choose(k) {
    pick = k;
    plot();
    problems();
  }

  function problems() {
    const t = D.totals,
      many = D.days.length > 1,
      rows = P.slice().sort((a, b) => (part(t, b) || 0) - (part(t, a) || 0)),
      mx = Math.max(...rows.map((k) => part(t, k) || 0), 1e-9);
    $("pb").innerHTML =
      `<div class="ch"><h3>Where people get stuck</h3><span class="sp"></span></div><div class="bd"><div class="ls"><div class="hd"><span></span><span>Of sessions</span><span>Times</span><span>${
        many ? "By day" : ""
      }</span></div>${rows
        .map((k) => {
          const [l, i, x] = PROBLEMS[k],
            v = part(t, k);
          return `<${many ? "button" : "div"} class="rw" data-k="${k}"${
            many ? ` type="button" aria-pressed="${pick === k}"` : ""
          }><span class="nm" style="--w:${((100 * (v || 0)) / mx).toFixed(1)}%">${ico(i)}<span class="t"><b>${l}</b><small>${x}</small></span></span><span class="vv">${pc(
            v,
          )}${D.previous ? fewer(v, part(D.previous, k)) : ""}</span><span class="vv">${num(t[k].count)}</span><span>${
            many
              ? spark(
                  D.days.map((d) => part(d, k) * 1000),
                  180,
                  26,
                )
              : ""
          }</span></${many ? "button" : "div"}>`;
        })
        .join("")}</div></div>`;
    $("pb")
      .querySelectorAll("button.rw")
      .forEach((b) => {
        b.onclick = () => {
          choose(pick === b.dataset.k ? "sessions" : b.dataset.k);
          $("pb").querySelector(`[data-k="${b.dataset.k}"]`).focus({ preventScroll: true });
        };
      });
    tools($("pb"), "Problems", () =>
      save(
        `${site}-clarity-problems.csv`,
        [["problem", "percent of sessions", "times"]].concat(rows.map((k) => [M[k].l, t[k].percent, t[k].count])),
      ),
    );
  }

  const link = (u) => (/^https?:/.test(u) ? u : "");
  function pages() {
    const el = $("pg"),
      S = [
        ["sessions", "Sessions"],
        ["rage_clicks", "Rage clicks"],
        ["dead_clicks", "Dead clicks"],
        ["quick_backs", "Quick backs"],
      ],
      hit = (r) => (sort === "sessions" ? r.sessions : (part(r, sort) || 0) * r.sessions),
      all = D.pages.rows.slice().sort((a, b) => hit(b) - hit(a) || b.sessions - a.sessions),
      rows = more ? all : all.slice(0, 10);
    el.innerHTML = `<div class="ch"><h3>Pages</h3><span class="ct">${num(D.pages.count)}</span><span class="sp"></span><div id="ps" role="group" aria-label="Sort by"></div></div><div class="bd">${table(
      [
        ["Page"],
        ["Sessions", "r"],
        ...S.slice(1).map(([k, l]) => [l, k === sort || (sort === "sessions" && k === "dead_clicks") ? "r" : "r hs"]),
        ["Scroll depth", "r hs"],
        ["Active time", "r hs"],
      ],
      rows.map((r) => [
        `<button type="button" title="${esc(r.label)}">${mid(path(r.label))}</button>`,
        num(r.sessions),
        ...S.slice(1).map(([k]) => pc(part(r, k))),
        depth(r.scroll_depth),
        time(r.active_seconds),
      ]),
    )}</div><div class="cf">${
      all.length > 10 ? `<button class="lk" type="button" id="mr">${more ? "Show fewer" : `Show all ${num(all.length)}`}</button>` : ""
    }<span class="ct">${rows.length} of ${num(D.pages.count)}</span><span class="sp"></span></div>`;
    seg($("ps"), S, sort, (k) => {
      sort = k;
      pages();
    });
    if ($("mr"))
      $("mr").onclick = () => {
        more = !more;
        pages();
      };
    el.querySelectorAll("tr[data-i]").forEach((x) => (x.onclick = () => panel(rows[+x.dataset.i])));
    tools(el, "Clarity pages", () =>
      save(
        `${site}-clarity-pages.csv`,
        [["page", "sessions", "users", ...SHARES, "Scroll depth, %", "active seconds"]].concat(
          all.map((r) => [
            r.label,
            r.sessions,
            r.users,
            ...P.map((k) => r[k].percent),
            r.scroll_depth,
            r.active_seconds,
          ]),
        ),
      ),
    );
  }
  function panel(r) {
    const url = link(r.label);
    drawer(
      path(r.label) === "/" ? "Home page" : path(r.label),
      `<div class="dg">${[
        stat("Sessions", num(r.sessions)),
        stat("Users", num(r.users)),
        stat("Scroll depth", depth(r.scroll_depth)),
        stat("Active time", time(r.active_seconds)),
        ...P.map((k) => stat(PROBLEMS[k][0], pc(part(r, k)), `<span class="dl flat">${num(r[k].count)} times</span>`)),
      ].join("")}</div>${
        url
          ? `<div class="ac"><a class="pill" target="_blank" rel="noopener" href="${esc(url)}">${ico("external")}Open page</a></div>`
          : ""
      }`,
    );
  }

  const TITLES = { devices: "Devices", countries: "Countries", sources: "Sources" };
  function small(id) {
    const el = $(id),
      all = D[id].rows,
      rows = all.slice(0, 8),
      name = (r) => (r.label ? r.label : id === "sources" ? "Direct, no source" : "Not recorded"),
      mx = Math.max(...rows.map((r) => r.sessions), 1);
    if (!all.length) return;
    el.innerHTML = `<div class="ch"><h3>${TITLES[id]}</h3><span class="sp"></span></div><div class="bd"><div class="ls"><div class="hd"><span></span><span>Sessions</span><span>Dead clicks</span></div>${rows
      .map(
        (r) =>
          `<div class="rw"><span class="nm" style="--w:${((100 * r.sessions) / mx).toFixed(1)}%"><span class="t">${esc(
            name(r),
          )}</span></span><span class="vv">${num(r.sessions)}</span><span class="vv">${pc(part(r, "dead_clicks"))}</span></div>`,
      )
      .join(
        "",
      )}</div></div><div class="cf"><span class="ct">${rows.length} of ${num(D[id].count)}</span><span class="sp"></span></div>`;
    tools(el, TITLES[id], () =>
      save(
        `${site}-clarity-${id}.csv`,
        [[id, "sessions", "users", ...SHARES]].concat(
          all.map((r) => [name(r), r.sessions, r.users, ...P.map((k) => r[k].percent)]),
        ),
      ),
    );
  }

  $("cf").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target,
      b = f.querySelector(".go"),
      fail = (t) => {
        $("er").textContent = t;
        show("er", !!t);
      };
    fail("");
    b.disabled = true;
    b.textContent = "Connecting";
    try {
      await sapi(
        "clarity/connection/",
        {},
        { body: { project_id: f.project.value, token: f.token.value }, state: false },
      );
      f.reset();
      toast("Connected");
      tries = 0;
      await load();
    } catch (x) {
      fail(x.message);
    }
    b.disabled = false;
    b.textContent = "Connect";
  };

  show("none", true);
  $("none").innerHTML = skel(5);
  K.on(load);
  K.resize(plot);
  load();
})();
