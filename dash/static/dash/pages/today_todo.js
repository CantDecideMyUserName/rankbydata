(function () {
  const { $, esc, num, day, ico, info, fav, api, all, go, delta, toast, skel, qs, M } = K;
  const { doing, inOrder, taskName, ownPage, seg, menu } = K;
  // icon, name, when to pick it
  const JOBS = {
      all: ["star", "Best first", "Sorted by likely extra clicks, how sure the estimate is and how much work it takes. Starred topics move up."],
      decay: ["trendDown", "Losing clicks", "These pages lost clicks while people still search for them. Pick this when your traffic is dropping."],
      striking: ["chat", "Add answers", "Google already shows these pages close to the top. Add a direct answer for the queries in each task."],
      cannibal: ["split", "Pick one page", "Two or more of your pages show for the same query. Choose the one that should rank."],
      ctr: ["edit", "Rewrite titles", "People see these pages but click less than usual for that position. This takes the least work."],
      new: ["plus", "Write a page", "People search for this and none of your pages answers it. This takes the most work."],
    },
    KIND = {
      striking: "Close to the top",
      cannibal: "Competing pages",
      decay: "Losing clicks",
      ctr: "Low CTR",
      lowvalue: "Almost no clicks",
    },
    SIZE = { low: "Low effort", high: "High effort" },
    VIEWS = [
      ["todo", "To do"],
      ["done", "Finished"],
      ["dismissed", "Skipped"],
    ],
    NUMS = ["clicks", "impressions", "ctr", "position"],
    el = $("todo"),
    P = (k, d) => qs.get(k) || d,
    view = () => P("show", "todo"),
    home = (t) => (t === "/" ? "Home page" : t),
    sign = (n) => (n > 0 ? "+" : n < 0 ? "−" : "") + num(Math.abs(n)),
    keyOf = (i, d) => (i.kind ? `${d || i.domain} ${i.kind} ${i.key}` : `task ${i.task.id}`),
    same = (a, d, b) => keyOf(a) === keyOf(b, d),
    // who does it and by when
    who = ({ task: k }) =>
      k ? [k.person ? (k.person.you ? "You" : k.person.name) : "Nobody yet", k.due ? `${k.late ? "late, " : ""}due ${day(k.due)}` : ""].filter(Boolean).join(", ") : "",
    gain = (i) => Math.round(P("kind") ? i.steps.filter((s) => s.kind === P("kind")).reduce((n, s) => n + s.gain, 0) : i.impact || 0);
  let R = null,
    L = [],
    N = null,
    open = "",
    turn = 0;
  const pick = (o) => {
    K.set(o);
    open = "";
    load();
  };

  function frame() {
    el.hidden = false;
    el.innerHTML = `<div class="ch"><h3>To do</h3><span class="muted" id="t-n"></span><span class="sp"></span><details id="t-site"></details><div id="t-show" role="group" aria-label="Show"></div></div><div class="jb" id="t-jobs" role="group" aria-label="Kind of work"></div><p class="jh" id="t-hint"></p><div class="bd">${skel(8)}</div>`;
  }
  async function load(more) {
    const me = ++turn,
      bd = el.querySelector(".bd"),
      ask = { from: more ? left().length : 0, portfolio: P("portfolio", "all") };
    ["site", "kind", "show"].forEach((k) => P(k) && (ask[k] = P(k)));
    if (!more) bd.classList.add("old");
    let r;
    try {
      r = await api(`today/tasks/?${new URLSearchParams(ask)}`);
    } catch (e) {
      if (me !== turn) return;
      bd.classList.remove("old");
      if (!more) return K.failed(bd, e, () => load());
      toast(e.message, 1);
      return rows();
    }
    if (me !== turn) return;
    bd.classList.remove("old");
    // a site that left the list
    if (P("site") && !r.sites.some((s) => s.domain === P("site"))) return pick({ site: null });
    const moved = !R || R.portfolio !== r.portfolio;
    R = r;
    L = more ? L.concat(r.items.filter((i) => !L.some((x) => same(x, i.domain, i)))) : r.items;
    if (moved) numbers();
    filters();
    rows();
  }

  // all sites until one is picked
  function picker() {
    const now = R.portfolios.find((p) => p.id === R.portfolio),
      dot = (p) => `<i class="pd" style="background:${K.slot(p.color)[1]}"></i>`,
      name = (p) => `${dot(p)}${esc(p.name)}`;
    $("pf").hidden = !R.portfolios.length;
    if (!R.portfolios.length) return;
    menu(
      $("p-pick"),
      "folder",
      now ? name(now) : "All portfolios",
      [["all", "All portfolios"], null, ...R.portfolios.map((p) => [p.id, name(p), `${num(p.sites)} ${p.sites === 1 ? "site" : "sites"}`])],
      R.portfolio || "all",
      (k) => pick({ portfolio: k === "all" ? null : k, site: null }),
      { html: `<hr><a href="${all("portfolios/")}">${ico("edit")}<span class="t">Edit portfolios</span></a>` },
    );
    $("p-open").hidden = !now;
    if (now) $("p-open").href = `${all("portfolios/")}?p=${now.id}`;
  }
  async function numbers() {
    const id = R.portfolio,
      box = $("p-num");
    picker();
    box.hidden = !id;
    $("p-date").textContent = "";
    N = null;
    if (!id) return;
    if (!box.children.length) box.innerHTML = '<p class="sum" id="p-sum"></p><div class="kp four" id="p-kp"></div><div class="plot" id="p-plot"></div>';
    $("p-sum").innerHTML = "&nbsp;";
    $("p-kp").innerHTML = skel(4, "kpi");
    $("p-plot").innerHTML = skel(190, "chart");
    let r;
    try {
      r = await api(`portfolios/${id}/view/?${new URLSearchParams({ range: "28d", cmp: "prev", m: NUMS.join() })}`);
    } catch (e) {
      if (R.portfolio !== id) return;
      $("p-kp").innerHTML = "";
      return K.failed($("p-plot"), e, numbers);
    }
    if (R.portfolio !== id) return;
    if (!r.totals) return (box.hidden = true);
    N = r;
    const c = r.totals.cur,
      p = r.totals.prev;
    $("p-date").textContent = `${day(r.range.start)} to ${day(r.range.end, 1)}`;
    $("p-sum").innerHTML = words(r);
    K.kpis(
      $("p-kp"),
      NUMS.map((k) => [M[k].l, M[k].s(c[k]), p ? delta(c[k], p[k], k) : "", k === "position" ? "Average rank, 1 is best" : ""]),
    );
    chart();
  }
  // which site moved the total
  function words(r) {
    if (!r.totals.prev) return "Clicks of these sites in the last 28 days.";
    const n = r.totals.cur.clicks - r.totals.prev.clicks,
      S = r.sites
        .filter((s) => s.totals && s.totals.prev && s.comparable !== false)
        .map((s) => ({ d: s.domain, n: s.totals.cur.clicks - s.totals.prev.clicks }))
        .sort((a, b) => b.n - a.n),
      up = S[0],
      down = S[S.length - 1],
      link = (s) => `<a href="${esc(go("today/", s.d))}">${esc(K.nm(s.d))}</a>`,
      out = [`<b>${n ? `${num(Math.abs(n))} ${n > 0 ? "more" : "fewer"} clicks` : "The same clicks"}</b> ${n ? "than" : "as"} the 28 days before.`];
    if (S.length > 1 && up.n > 0) out.push(`${link(up)} gained the most, ${sign(up.n)}.`);
    if (S.length > 1 && down.n < 0) out.push(`${link(down)} lost the most, ${sign(down.n)}.`);
    return out.join(" ");
  }
  const chart = () =>
    K.chart($("p-plot"), { buckets: N.buckets, prevBuckets: N.prev_buckets, cur: N.series.cur, prev: N.series.prev, metrics: ["clicks"], h: 190 });

  function filters() {
    seg($("t-show"), VIEWS, view(), (k) => pick({ show: k === "todo" ? null : k, kind: null }));
    const on = P("site", ""),
      now = P("kind", "all"),
      todo = view() === "todo",
      sites = R.sites.filter((s) => s.total || s.domain === on);
    menu(
      $("t-site"),
      "sites",
      on ? esc(on) : "All sites",
      [["", "All sites", num(R.sites.reduce((n, s) => n + s.total, 0))], ...sites.map((s) => [s.domain, `<span class="ws">${fav(s.domain)}<span class="t">${esc(K.nm(s.domain))}</span></span>`, num(s.total)])],
      on,
      (d) => pick({ site: d || null }),
      { active: !!on },
    );
    $("t-site").hidden = R.sites.length < 2;
    const jobs = Object.keys(JOBS).filter((k) => k === "all" || k === now || R.kinds[k]);
    $("t-jobs").hidden = $("t-hint").hidden = !todo || jobs.length < 2;
    $("t-jobs").innerHTML = jobs
      .map((k) => {
        const n = R.kinds[k] || { total: 0, gain: 0 };
        return `<button type="button" class="jo" data-k="${k}" aria-pressed="${k === now}">${ico(JOBS[k][0])}<b>${JOBS[k][1]}</b><span>${num(n.total)} ${n.total === 1 ? "task" : "tasks"}</span><em>+${num(n.gain)} clicks</em></button>`;
      })
      .join("");
    $("t-hint").textContent = JOBS[now][2];
    $("t-jobs")
      .querySelectorAll(".jo")
      .forEach((b) => (b.onclick = () => pick({ kind: b.dataset.k === "all" ? null : b.dataset.k })));
  }

  const left = () => L.filter((i) => view() !== "todo" || i.status === "todo");
  function more0(i, n) {
    return `<div class="dt" id="t-d"><p>${esc(i.why || "")}</p><ol>${inOrder(i, P("kind"))
      .map((s) => `<li><b>${esc(s.title)}</b><span>${esc(s.text)}</span></li>`)
      .join("")}</ol><div class="ac">${i.can ? `<button class="go" type="button" data-do="done" data-n="${n}">${ico("check")}Mark as done</button><button class="pill" type="button" data-do="dismissed" data-n="${n}">${ico("close")}Skip</button>` : ""}${
      ownPage(i) ? `<a class="pill" target="_blank" rel="noopener" href="${esc(i.page.key)}">${ico("external")}Open page</a>` : ""
    }<a class="pill" href="${esc(go(`opportunities/?task=${encodeURIComponent(i.key)}`, i.domain))}">${ico("idea")}All queries</a>${i.task ? `<a class="pill" href="${esc(go(`tasks/?task=${i.task.id}`, i.domain))}">${ico("check")}Task</a>` : ""}</div></div>`;
  }
  const line = (i, n) => {
    const v = view(),
      fin = v === "done",
      gone = v === "todo" && i.status !== "todo",
      own = !i.kind,
      t = own ? i.task.title : fin ? (i.page ? i.page.label : i.key) : taskName(i),
      text = fin ? `${KIND[i.kind]}, finished ${day(i.done_on)}` : [own ? "" : doing(i, P("kind")), who(i)].filter(Boolean).join(" "),
      tip = v !== "todo" ? "Move back to do" : gone ? "Undo" : "Mark as done",
      on = v === "todo" && !gone && open === keyOf(i),
      name = `<span class="nx">${own ? `<span class="t">${esc(t)}</span>` : K.mid(home(t))}${i.priority ? `<span class="st0" data-tip="In a starred topic or section">${ico("star")}</span>` : ""}${SIZE[i.effort] ? `<span class="lb">${SIZE[i.effort]}</span>` : ""}</span><span class="dg2">${gone && i.status === "dismissed" ? "Skipped" : esc(text)}</span>`,
      end = !fin
        ? gain(i)
          ? `+${num(gain(i))}`
          : "-"
        : i.before && i.after
          ? `${num(i.after.clicks)} ${delta(i.after.clicks, i.before.clicks, "clicks")}`
          : `<span class="muted">${i.ready ? `Result on ${day(i.ready)}` : "-"}</span>`,
      title = esc((i.page && !i.new_page && i.page.key) || t);
    return `<div class="it${gone ? " did" : ""}${on ? " on" : ""}"><button class="ck" type="button" data-n="${n}" aria-pressed="${v === "done" || gone}" aria-label="${tip}: ${esc(t)}" data-tip="${tip}"${i.can ? "" : " disabled"}>${ico("check")}</button>${
      v === "todo" && !gone && !own
        ? `<button class="op" type="button" data-open="${n}" aria-expanded="${on}"${on ? ' aria-controls="t-d"' : ""} title="${title}">${name}</button>`
        : `<a class="op" href="${esc(go(own ? `tasks/?task=${i.task.id}` : fin ? `opportunities/?show=done&task=${i.id}` : v === "dismissed" ? "opportunities/?show=skipped" : `opportunities/?task=${encodeURIComponent(i.key)}`, i.domain))}" title="${title}">${name}</a>`
    }<span class="ws" title="${esc(K.nm(i.domain))}">${fav(i.domain)}<span class="t">${esc(K.nm(i.domain))}</span></span><span class="n${fin ? "" : " x"}">${end}</span></div>${on ? more0(i, n) : ""}`;
  };
  function rows() {
    const v = view(),
      bd = el.querySelector(".bd"),
      n = left().length,
      none = {
        todo: P("kind") ? ["No tasks of this kind", "Pick another kind above."] : ["Nothing to do", "New tasks show here when a page can get more clicks."],
        done: ["Nothing finished yet", "Mark a task as done to follow its clicks here."],
        dismissed: ["Nothing skipped", "Tasks you skip are kept here."],
      }[v];
    el.classList.toggle("one", !!P("site") || R.sites.length < 2);
    el.querySelector("h3").outerHTML = `<h3>${{ todo: "To do", done: "Finished tasks", dismissed: "Skipped" }[v]}</h3>`;
    $("t-n").textContent = num(R.total);
    bd.innerHTML = L.length
      ? `<div class="it th"><span></span><span>Page</span><span class="ws">Site</span><span class="n">${v === "done" ? "Clicks after" : `Extra clicks ${info("Estimate for 28 days")}`}</span></div>${L.map(line).join("")}${n < R.total ? `<div class="cf"><button class="lk" type="button" id="t-more">Show more</button><span class="ct">${num(n)} of ${num(R.total)}</span></div>` : ""}`
      : `<div class="em">${ico(v === "dismissed" ? "close" : "check")}<b>${none[0]}</b><span>${none[1]}</span></div>`;
    if ($("t-more"))
      $("t-more").onclick = (e) => {
        e.target.disabled = true;
        load(1);
      };
  }

  // numbers beside the filters
  const count = (i, by) => {
    R.total += by;
    const s = R.sites.find((x) => x.domain === i.domain);
    if (s) s.total += by;
    ["all", ...new Set((i.steps || []).map((x) => x.kind))].forEach((k) => {
      const j = (R.kinds[k] = R.kinds[k] || { total: 0, gain: 0 }),
        g = k === "all" ? i.impact || 0 : i.steps.filter((x) => x.kind === k).reduce((a, x) => a + x.gain, 0);
      j.total += by;
      j.gain = Math.max(0, Math.round(j.gain + by * g));
    });
  };
  async function move(b, i, status) {
    const v = view(),
      n = b.dataset.n,
      items = `s/${encodeURIComponent(i.domain)}/opps/action/items/`,
      me = turn;
    b.disabled = true;
    K.hideTip();
    try {
      const r = !i.kind
        ? await api(`s/${encodeURIComponent(i.domain)}/tasks/${i.task.id}/`, { method: "PATCH", body: { state: status } })
        : status === "todo" ? await api(`${items}${i.id}/`, { method: "DELETE" }) : await api(items, { body: { kind: i.kind, key: i.key, status } });
      Object.assign(i, { id: status === "todo" || !i.kind ? null : r.item.id, status });
      if (i.kind) K.ticked(i.domain, i, status === "todo" ? 1 : -1);
      toast({ todo: "Back in the tasks", done: "Marked as done", dismissed: "Skipped" }[status]);
      if (me !== turn) return;
      open = "";
      count(i, v === "todo" && status === "todo" ? 1 : -1);
      if (v !== "todo") L = L.filter((x) => x !== i);
      filters();
    } catch (x) {
      toast(x.message, 1);
    }
    if (me !== turn) return;
    rows();
    const again = el.querySelector(`.ck[data-n="${n}"]`);
    if (again) again.focus({ preventScroll: true });
  }
  el.addEventListener("click", (e) => {
    const b = e.target.closest(".ck, [data-do], [data-open]");
    if (!b || b.disabled) return;
    if (b.dataset.open) {
      const k = keyOf(L[b.dataset.open]);
      open = open === k ? "" : k;
      rows();
      return el.querySelector(`[data-open="${b.dataset.open}"]`).focus({ preventScroll: true });
    }
    const i = L[b.dataset.n];
    move(b, i, b.dataset.do || (view() === "todo" && i.status === "todo" ? "done" : "todo"));
  });

  K.ticked = () => {};
  K.todo = {
    start() {
      if (el.hidden) frame();
      load();
    },
    // ticked in a card above
    sync(domain, item) {
      if (!R || !R.sites.some((s) => s.domain === domain)) return;
      const i = view() === "todo" && L.find((x) => same(x, domain, item));
      if (!i) return load();
      if (i.status !== item.status) count(i, item.status === "todo" ? 1 : -1);
      Object.assign(i, { id: item.id, status: item.status });
      filters();
      rows();
    },
  };
  K.resize(() => N && chart());
})();
