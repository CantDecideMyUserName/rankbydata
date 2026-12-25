(function () {
  const { $, esc, num, day, pc, ico, info, delta, site, qs, sapi, go, chart, tools, save, toast, skel, empty } = K;
  const O = window.OPPS,
    { P, pos, plus, perf, home } = O,
    MINE = ["task", "tq", "tp", "ts", "td"],
    PER = 20,
    TABS = [
      { id: "all", path: "opportunities/", l: "All tasks" },
      { id: "close", path: "opportunities/close/", l: "Close to the top", kind: "striking" },
      { id: "competing", path: "opportunities/competing/", l: "Competing pages", kind: "cannibal" },
      { id: "losing", path: "opportunities/losing/", l: "Losing clicks", kind: "decay" },
      { id: "ctr", path: "opportunities/ctr/", l: "Low CTR", kind: "ctr" },
      // no tasks above its list
      { id: "noclicks", path: "opportunities/noclicks/", l: "No clicks", kind: "noclicks", alone: 1 },
      { id: "gems", path: "opportunities/gems/", l: "Hidden gems", kind: "gems", alone: 1 },
      { id: "done", path: "opportunities/", show: "done", l: "Finished" },
      { id: "skipped", path: "opportunities/", show: "skipped", l: "Skipped" },
    ],
    KIND = {
      striking: "Close to the top",
      cannibal: "Competing pages",
      decay: "Losing clicks",
      ctr: "Low CTR",
      lowvalue: "Almost no clicks",
    };
  let meta,
    T = null,
    R = null,
    S = null,
    // opportunities that are tasks
    G = null,
    run = 0,
    list = [];
  const put = (o) => K.set(o),
    tab = () => {
      const s = location.pathname.split("/opportunities/")[1] || "",
        id = s.replace(/\/$/, "") || P("show") || "all";
      return TABS.find((t) => t.id === id) || TABS[0];
    },
    items = (path) => `opps/action/items/${path || ""}`,
    write = (path, method, body) => sapi(items(path), null, { method, body, state: false }),
    { taskName: labelOf, inOrder, doing } = K,
    // numbers of one kind of step
    part = (it, kind) => (kind && it.steps.find((s) => s.kind === kind)) || Object.assign({}, it, { queries: it.query_count }),
    gainOf = (it, kind) => (kind ? it.steps.filter((s) => s.kind === kind).reduce((n, s) => n + s.gain, 0) : it.impact),
    todo = (kind) => T.items.filter((i) => !kind || i.steps.some((s) => s.kind === kind)),
    ago = (n) => {
      const x = new Date(`${meta.through}T00:00:00Z`);
      x.setUTCDate(x.getUTCDate() - n);
      return x.toISOString().slice(0, 10);
    },
    // both halves of a drop
    told = (it, kind) =>
      it.lost
        ? doing(it, kind).replace(/it had (\S+) clicks and now has ([^\s.]+)/, `it had $1 clicks from ${O.span(ago(2 * it.lost.days - 1), ago(it.lost.days))} and $2 since`)
        : doing(it, kind),
    counted = (kind) => {
      const n = (T.items.find((i) => i.lost) || { lost: {} }).lost.days,
        whole = `the whole page${n ? `, ${O.span(ago(n - 1), meta.through, 1)}` : ""}`;
      if (kind === "decay") return `Impressions and position of ${whole}`;
      return kind ? "Impressions and position of only the queries in this list" : `Impressions and position of all queries of the task. A page with no queries here counts as ${whole}`;
    };

  function drawTabs() {
    const on = tab(),
      c = T && T.counts,
      n = (t) =>
        !c ? null : t.kind ? c.steps[t.kind] : { all: c.todo, done: c.done, skipped: c.dismissed }[t.id];
    $("tb").innerHTML = TABS.map(
      (t) =>
        `<a href="${esc(link(t))}" data-t="${t.id}"${t === on ? ' aria-current="page"' : ""}>${t.l}${n(t) == null ? "" : ` <small>${num(n(t))}</small>`}</a>`,
    ).join("");
    const a = $("tb").querySelector("[aria-current]");
    $("tb").scrollLeft = a.offsetLeft - $("tb").offsetLeft - 40;
    document.title = document.title.replace(/^[^|]*/, `${on.id === "all" ? "Opportunities" : `${on.l}, Opportunities`} `);
  }
  // dates and filters stay
  const link = (t) => {
    const x = K.state();
    if (t.show) x.append("show", t.show);
    const s = x.toString();
    return go(t.path).split("?")[0] + (s ? `?${s}` : "");
  };
  const reread = () => {
    [...qs.keys()].forEach((k) => qs.delete(k));
    new URLSearchParams(location.search).forEach((v, k) => qs.append(k, v));
  };
  $("tb").onclick = (e) => {
    const a = e.target.closest("a");
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    if (a.hasAttribute("aria-current")) return;
    K.address(a.href, 1);
    reread();
    show();
  };
  K.onBack(() => {
    const old = K.state().toString();
    reread();
    old === K.state().toString() ? show() : all();
  });

  // numbers above the tasks
  function numbers() {
    const t = tab();
    let a;
    if (t.id === "done") {
      const c = R && R.clicks,
        any = c && c.tasks;
      a = [
        ["Finished tasks", R ? num(R.counts.total) : sk],
        ["Waiting for results", R ? num(R.counts.waiting) : sk, "", "Google needs about a week before a change shows"],
        ["Clicks before", any ? num(c.before) : R ? "-" : sk, "", "The same number of days before each finish date"],
        ["Clicks after", any ? num(c.after) : R ? "-" : sk, any ? delta(c.after, c.before, "clicks") : ""],
      ];
    } else if (t.id === "skipped") return ($("kp").hidden = true);
    else if (t.alone) a = Array(4).fill(["", sk]);
    else {
      const rows = todo(t.kind),
        extra = rows.reduce((n, i) => n + gainOf(i, t.kind), 0);
      a = [
        ["Likely extra clicks", rows.length ? plus(extra) : "0", '<span class="of">in 28 days</span>', `${T.how[t.kind || "striking"]} ${T.how.half}`],
        [t.kind ? "Pages to improve" : "Tasks to do", num(rows.length)],
      ].concat(
        t.kind
          ? [["", sk], ["", sk]]
          : [
              [
                "Finished",
                num(T.counts.done),
                R && R.clicks.tasks ? `${delta(R.clicks.after, R.clicks.before, "clicks")}<span class="of">clicks since</span>` : "",
              ],
              [
                "Queries left out",
                num(T.left_out.total),
                T.left_out.total ? '<button class="lk" data-left>See which</button>' : "",
                "Too small, past years, brand names and other noise",
              ],
            ],
      );
    }
    $("kp").hidden = false;
    K.kpis($("kp"), a);
    const b = $("kp").querySelector("[data-left]");
    if (b) b.onclick = () => left();
  }
  const sk = '<span class="sk" style="width:72px"></span>';
  O.facts = (kind, a, w) => {
    if (tab().kind !== kind) return;
    if (w) $("sub").textContent = `${O.span(w.last.start, w.last.end, 1)}, against ${O.span(w.before.start, w.before.end, 1)}`;
    if (tab().alone) {
      $("kp").hidden = !a;
      return a && K.kpis($("kp"), a);
    }
    [...$("kp").children].slice(2).forEach((k, i) => {
      if (!a) return k.remove();
      const [l, v, d, t] = a[i];
      k.innerHTML = `<div class="l">${K.named(l)}${t ? info(t) : ""}</div><div class="v"><strong>${v}</strong>${d || ""}</div>`;
    });
  };

  const cardOf = (title, tip, right) => {
    const el = $("tasks");
    el.className = "card full tl";
    el.innerHTML = `<div class="ch"><h3>${title}</h3>${tip ? info(tip) : ""}<span class="sp"></span>${right || ""}<span class="tools"></span></div><div class="bd"></div><div class="cf" hidden><span class="ct"></span><span class="pg"></span></div>`;
    return el;
  };
  const body = (el, html) => {
    el.querySelector(".bd").innerHTML = html;
    wide();
  };
  // open row spans the columns on screen
  const wide = () => {
    const d = document.querySelector(".tk0 tr.det > td");
    if (d) d.colSpan = [...d.closest("table").querySelectorAll(":scope > thead th")].filter((h) => h.offsetWidth).length;
  };
  const pager = (el, total, one, many) => {
    const pages = Math.max(1, Math.ceil(total / PER)),
      page = Math.min(pages, Math.max(1, +P("tp", 1) || 1));
    el.querySelector(".cf").hidden = false;
    el.querySelector(".ct").textContent =
      pages > 1 ? `${num((page - 1) * PER + 1)} to ${num(Math.min(total, page * PER))} of ${num(total)}` : `${num(total)} ${total === 1 ? one : many}`;
    el.querySelector(".pg").innerHTML =
      pages > 1
        ? `<button class="pill"${page < 2 ? " disabled" : ""}>Back</button><button class="pill"${page >= pages ? " disabled" : ""}>Next</button>`
        : "";
    el.querySelectorAll(".pg button").forEach(
      (b, i) =>
        (b.onclick = () => {
          put({ tp: page + (i ? 1 : -1), task: null });
          el.scrollIntoView({ block: "start" });
        }),
    );
    return (page - 1) * PER;
  };
  const th = (cols, sort, dir) =>
    `<thead><tr>${cols
      .map(
        (c) =>
          `<th scope="col" class="${c.c || ""}"${c.w ? ` style="width:${c.w}px"` : ""}${c.k && sort === c.k ? ` aria-sort="${dir > 0 ? "ascending" : "descending"}"` : ""}>${
            c.k
              ? `<button data-s="${c.k}" aria-pressed="${sort === c.k}">${c.l}${sort === c.k ? (dir > 0 ? " ↑" : " ↓") : ""}</button>`
              : c.l || `<span class="sr">${c.sr}</span>`
          }${c.t ? info(c.t) : ""}</th>`,
      )
      .join("")}</tr></thead>`;

  // to do, one row per page
  function drawTasks() {
    const t = tab(),
      kind = t.kind,
      el = $("tasks").dataset.t === t.id && $("tasks").querySelector(".bd") ? $("tasks") : cardOf(
        kind ? "Pages to improve" : "Tasks",
        "One task for each page, with all its queries. Open a row to see what to do",
        '<input class="in" type="search" id="tq" placeholder="Search tasks" aria-label="Search tasks" autocomplete="off">',
      ),
      sort = P("ts", "gain"),
      dir = P("td") === "asc" ? 1 : -1,
      flat = (s) => s.toLowerCase().replace(/[-_/]+/g, " ").trim(),
      word = flat(P("tq")),
      val = {
        gain: (i) => gainOf(i, kind),
        queries: (i) => part(i, kind).queries,
        impressions: (i) => part(i, kind).impressions,
        position: (i) => part(i, kind).position,
      }[sort] || ((i) => gainOf(i, kind));
    el.dataset.t = t.id;
    const q = $("tq");
    if (document.activeElement !== q) q.value = P("tq");
    q.oninput = () => {
      clearTimeout(q.t);
      q.t = setTimeout(() => put({ tq: q.value.trim() || null, tp: null, task: null }), 250);
    };
    const whole = todo(kind);
    list = whole
      .filter((i) => !word || flat(`${labelOf(i)} ${i.queries.map((x) => x.query).join(" ")}`).includes(word))
      .sort((a, b) => {
        const x = val(a),
          y = val(b);
        return x == null || y == null ? (x == null) - (y == null) : (x - y) * dir || b.score - a.score;
      });
    if (!list.length) {
      body(
        el,
        empty(
          word ? "No task has these words" : kind ? "No page has this problem now" : "Nothing to do in these dates",
          !word && T.left_out.total ? `<span>${num(T.left_out.total)} queries were left out</span><button class="pill" data-left>See which</button>` : "",
        ),
      );
      el.querySelector(".cf").hidden = true;
      const b = el.querySelector("[data-left]");
      if (b) b.onclick = () => left();
      return;
    }
    if (P("task") && !qs.has("tp")) {
      const at = list.findIndex((i) => i.key === P("task"));
      if (at >= PER) qs.set("tp", Math.floor(at / PER) + 1);
    }
    const from = pager(el, list.length, "task", "tasks"),
      rows = list.slice(from, from + PER),
      mx = Math.max(...list.map((i) => gainOf(i, kind)), 1),
      cols = [
        { w: 48, sr: "Mark as done", c: "w" },
        { l: "Page", c: "nc" },
        { k: "queries", l: "Queries", w: 88, c: "p2" },
        { k: "impressions", l: "Impressions", w: 116, c: "p2" },
        { k: "position", l: "Position", w: 90, c: "p2", t: counted(kind) },
        { k: "gain", l: "Extra clicks", w: 128, c: "x", t: "Likely extra clicks in 28 days" },
        { w: 44, sr: "Open", c: "e" },
      ];
    body(
      el,
      `<table class="gr tk0">${th(cols, sort, dir)}<tbody>${rows
        .map((it, i) => {
          const on = P("task") === it.key,
            lab = labelOf(it),
            n = part(it, kind);
          return `<tr data-i="${i}" class="${on ? "on" : ""}"><td class="w"><button class="ck" data-done="${i}" data-tip="Mark as done" aria-label="Mark as done: ${esc(lab)}">${ico("check")}</button></td><td class="nc"><button class="nm" aria-expanded="${on}" style="--w:${((100 * gainOf(it, kind)) / mx).toFixed(1)}%" title="${esc(it.new_page ? lab : it.key.replace(/#\d+$/, ""))}">${it.new_page ? '<span class="lb p">New page</span>' : ""}${home(lab)}${givenTo(it) ? `<span class="lb gv0" data-tip="In Tasks">${ico("users")}${esc(owner(givenTo(it)))}</span>` : ""}${it.priority ? `<span class="mk2" role="img" aria-label="In a starred topic or section" data-tip="In a starred topic or section">${ico("star")}</span>` : ""}</button><span class="t ds">${esc(told(it, kind))}</span></td><td class="p2">${n.queries ? num(n.queries) : "-"}</td><td class="p2">${num(n.impressions)}</td><td class="p2">${pos(n.position)}</td><td class="x"><b>${plus(gainOf(it, kind))}</b></td><td class="e">${ico("chevronDown")}</td></tr>${on ? `<tr class="det"><td colspan="7"><div class="dt0" id="det"></div></td></tr>` : ""}`;
        })
        .join("")}</tbody></table>`,
    );
    el.querySelectorAll("[data-s]").forEach(
      (b) =>
        (b.onclick = () =>
          put({ ts: b.dataset.s, td: sort === b.dataset.s && dir < 0 ? "asc" : null, tp: null, task: null })),
    );
    el.querySelectorAll("tr[data-i]").forEach(
      (r) =>
        (r.onclick = (e) => {
          const it = rows[r.dataset.i];
          if (e.target.closest("[data-done]")) return mark(it, "done", e.target.closest("button"));
          put({ task: P("task") === it.key ? null : it.key });
        }),
    );
    tools(el, "Tasks", kind ? () => sheet(list, kind) : `${K.boot.base}api/${K.url(`s/${site}/opps/action/export.csv`)}`);
    const it = list.find((i) => i.key === P("task"));
    if (it && $("det")) detail($("det"), it);
  }
  const sheet = (rows, kind) =>
    save(
      `${site}-${tab().id}.csv`,
      [["page", "what to do", "queries", "impressions", "position", "likely extra clicks in 28 days", "why"]].concat(
        rows.map((i) => {
          const s = i.steps.find((x) => x.kind === kind);
          return [i.page ? i.page.key : i.query, `${s.title}. ${s.text}`, s.queries, s.impressions, s.position, s.gain, s.why];
        }),
      ),
    );

  const giving = () => K.api(K.task.at(site)).then((r) => (G = { can: r.can_change, by: new Map(r.given.map((g) => [`${g.kind}:${g.key}`, g])) }), () => (G = null)),
    givenTo = (it) => G && G.by.get(`${it.kind}:${it.key}`),
    owner = (g) => (g.person ? (g.person.you ? "You" : g.person.name) : "Task") + (g.due ? `, ${day(g.due)}` : "");
  const link0 = (icon, text, href, out) =>
    out && !/^https?:\/\//i.test(href) ? "" : `<a class="pill" href="${esc(href)}"${out ? ' target="_blank" rel="noopener"' : ""}>${ico(icon)}${text}</a>`;
  function detail(el, it) {
    const own = it.page && !it.new_page;
    el.innerHTML = `<div class="two0"><div class="todo"><h4>What to do</h4><ol>${inOrder(it, tab().kind)
      .map(
        (s) =>
          `<li><div class="s1"><b>${esc(s.title)}</b><span class="g0">${plus(s.gain)}${it.steps.length > 1 ? "" : " clicks"}</span></div><p>${esc(s.text)}</p><p class="muted">${esc(s.why)}</p></li>`,
      )
      .join(
        "",
      )}</ol></div><section class="pg0" id="t-ch">${own || it.filter ? `<div class="sh"><h4>${own ? "This page" : "This query"}</h4>${info("The dashed line is the period before")}<span class="sp"></span><div role="group" aria-label="Chart shows"></div></div><div class="in2">${skel(200, "chart")}</div>` : ""}</section></div>
      ${it.queries.length ? `<h4 class="qh">Queries ${info("The Likely column is what the query can reach after the change")}</h4><div id="t-q"></div>` : ""}
      <div class="how0" id="t-how"></div>
      <div class="end0"><button class="go" data-a="done" type="button">${ico("check")}Mark as done</button><button class="pill" data-a="dismissed" type="button">${ico("close")}Skip</button>${givenTo(it) ? link0("users", "Open the task", K.task.href(site, givenTo(it).id)) : G && G.can ? `<button class="pill" data-give type="button">${ico("users")}Give to someone</button>` : ""}${own ? link0("external", "Open page", it.page.key, 1) : ""}${it.query && !own ? link0("external", "See on Google", O.serpOf(it.query), 1) : ""}${it.filter ? link0("analytics", "See in Performance", perf(it.filter)) : ""}</div>`;
    el.querySelectorAll("[data-a]").forEach((b) => (b.onclick = () => mark(it, b.dataset.a, b)));
    if (el.querySelector("[data-give]"))
      el.querySelector("[data-give]").onclick = () =>
        K.task.box({ site, title: K.task.titleOf(it), about: labelOf(it), from: { opportunity: { kind: it.kind, key: it.key } }, then: () => giving().then(redraw) });
    if (it.filter) O.trend("t-ch", it.filter);
    if (it.queries.length) drawQueries(it, it.queries);
    how($("t-how"), it);
  }
  const rate = (a, b) => (b ? a / b : null);
  // one line worked out, checkable
  function how(el, it) {
    const q = it.queries.filter((x) => x.gain > 0).sort((a, b) => b.gain - a.gain)[0],
      kinds = it.steps.map((s) => s.kind);
    let t = "";
    if (q) {
      const full = q.impressions * q.likely - q.clicks,
        why =
          q.kind === "ctr"
            ? `your usual CTR at position ${pos(q.position)} is ${pc(q.likely)}`
            : `position ${pos(q.target)} usually gets a ${pc(q.likely)} CTR`;
      t = `"${q.query}": ${why}. ${num(q.impressions)} impressions x ${pc(q.likely)} is ${num(q.impressions * q.likely)} clicks, ${q.clicks ? `minus the ${num(q.clicks)} now is ${num(full)}` : "and there are none now"}. Half of it is counted: ${num(q.gain)}.`;
    } else t = T.how[kinds[0]];
    el.innerHTML = `<b>How the extra clicks are worked out.</b> ${esc(t)}${kinds.includes("decay") && q ? ` ${esc(`For the lost clicks: ${T.how.decay.toLowerCase()}`)}` : ""}`;
  }
  function drawQueries(it, rows) {
    const box = $("t-q");
    if (!box) return;
    box.innerHTML = `<table class="qt"><thead><tr><th scope="col">Query</th><th scope="col" class="p2" style="width:104px">Impressions</th><th scope="col" class="c2">Position</th><th scope="col" class="p2" style="width:160px">CTR</th><th scope="col" class="c4">Clicks</th></tr></thead><tbody>${rows
      .map(
        (q) =>
          `<tr><td><a class="t" href="${esc(go(`keyword/?${new URLSearchParams({ q: q.query })}`))}" title="${esc(q.query)}">${esc(q.query)}</a>${q.rivals
            .slice(q.kind === "cannibal" ? 0 : 1)
            .map(
              (r) =>
                `<small class="t">${esc(r.label)} <span>${Math.round(100 * r.share)}% of impressions, position ${pos(r.position)}</span></small>`,
            )
            .join("")}</td><td class="p2">${num(q.impressions)}</td><td>${pos(q.position)}${q.target ? `<span class="to">${ico("arrowRight")}<b>${pos(q.target)}</b></span>` : ""}</td><td class="p2">${pc(q.ctr == null ? rate(q.clicks, q.impressions) : q.ctr)}${q.likely ? `<span class="to">${ico("arrowRight")}<b>${pc(q.likely)}</b></span>` : ""}</td><td>${num(q.clicks)}${q.gain >= 0.5 ? `<b class="g1">${plus(Math.round(q.gain))}</b>` : ""}</td></tr>`,
      )
      .join("")}</tbody></table>${it.query_count > rows.length ? `<button class="lk" id="t-all">Show all ${num(it.query_count)} queries</button>` : ""}`;
    if ($("t-all"))
      $("t-all").onclick = async (e) => {
        e.target.disabled = true;
        try {
          const r = await sapi("opportunities/queries/", { kind: it.kind, key: it.key, per: 500 });
          drawQueries(it, r.rows);
        } catch (x) {
          toast(x.message, 1);
          e.target.disabled = false;
        }
      };
  }

  // done, skip, undo
  const undoToast = (text, acts) => {
    document.querySelectorAll(".toast.un").forEach((x) => x.remove());
    const e = document.createElement("div");
    e.className = "toast un";
    e.setAttribute("role", "status");
    e.innerHTML = `<span>${esc(text)}</span>${acts.map(([l], i) => `<button type="button" data-n="${i}">${l}</button>`).join("")}`;
    document.body.append(e);
    e.querySelectorAll("button").forEach(
      (b) =>
        (b.onclick = () => {
          e.remove();
          acts[b.dataset.n][1]();
        }),
    );
    setTimeout(() => e.remove(), 9000);
  };
  async function mark(it, status, b) {
    if (b) b.disabled = true;
    let r;
    try {
      r = await write("", "POST", { kind: it.kind, key: it.key, status });
    } catch (e) {
      if (b) b.disabled = false;
      return toast(e.message, 1);
    }
    await changed(it.key);
    undoToast(status === "done" ? "Marked as done" : "Skipped", [
      ["Undo", () => undo(r.item.id)],
      ["Add note", () => noteBox(Object.assign({}, it, r.item))],
    ]);
  }
  async function undo(id) {
    try {
      await write(`${id}/`, "DELETE");
    } catch (e) {
      return toast(e.message, 1);
    }
    await changed();
    toast("Back in the tasks");
  }
  async function changed(gone) {
    if (gone && P("task") === gone) {
      qs.delete("task");
      put({});
    }
    O.low.r = null;
    S = null;
    const n = run;
    const [a, r] = await Promise.all([tasks(), results()]);
    if (n !== run) return;
    T = a;
    R = r;
    draw(["none"]);
    if (tab().kind === "decay") O.low(mark);
  }
  function noteBox(it) {
    const d = K.dialog(
      "note",
      "sm",
      `<form class="fm"><h3>${it.note ? "Edit note" : "Add note"}</h3><label>${esc(labelOf(it))}<textarea class="in" name="note" rows="4" maxlength="2000">${esc(it.note || "")}</textarea></label><div class="end"><button class="pill" type="button" data-close>Cancel</button><button class="go">${it.note ? "Save" : "Add"}</button></div></form>`,
    );
    d.querySelector("textarea").focus();
    d.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      const b = d.querySelector(".go");
      b.disabled = true;
      try {
        await write(`${it.id}/`, "PATCH", { note: e.target.note.value });
      } catch (x) {
        b.disabled = false;
        return toast(x.message, 1);
      }
      d.close();
      await changed();
      toast("Note saved");
    };
  }

  // finished tasks and what they brought
  const STATE = {
    waiting: (r) => `Results from ${day(r.ready)}`,
    partial: (r) => `${r.days} of 28 days`,
    complete: () => "28 days",
    no_before: () => "No clicks data before it",
  };
  const nameOf = (r) => (r.page ? r.page.label : r.query || r.key);
  function drawDone() {
    const el = $("tasks").dataset.t === "done" && $("tasks").querySelector(".bd") ? $("tasks") : cardOf("Finished tasks", "The same number of days before and after the finish date, up to 28");
    el.dataset.t = "done";
    if (!R) return body(el, skel(6));
    if (R.error) return body(el, empty(esc(R.error)));
    if (!R.items.length) {
      el.querySelector(".cf").hidden = true;
      return body(el, empty("Nothing finished yet", "<span>Mark a task as done. Its clicks before and after show here about a week later.</span>"));
    }
    const from = pager(el, R.items.length, "finished task", "finished tasks"),
      rows = R.items.slice(from, from + PER),
      cols = [
        { w: 48, sr: "Undo", c: "w" },
        { l: "Page", c: "nc" },
        { l: "Finished", w: 100, c: "p2" },
        { l: "Before", w: 84, c: "p2", t: "Clicks in the days before the finish date" },
        { l: "After", w: 84, c: "p2" },
        { l: "Clicks", w: 104, c: "x" },
        { w: 44, sr: "Open", c: "e" },
      ];
    body(
      el,
      `<table class="gr tk0">${th(cols)}<tbody>${rows
        .map((r, i) => {
          const on = P("task") === String(r.id),
            n = nameOf(r);
          return `<tr data-i="${i}" class="${on ? "on" : ""}"><td class="w"><button class="ck on" data-u="${i}" data-tip="Move back to do" aria-label="Move back to do: ${esc(n)}">${ico("check")}</button></td><td class="nc"><button class="nm" aria-expanded="${on}" style="--w:0%;--m:0px" title="${esc(r.key)}">${home(n)}</button><span class="t ds">${esc(KIND[r.kind])}, ${STATE[r.state](r).toLowerCase().replace(/ ([a-z]{3})$/, (m) => ` ${m[1].toUpperCase()}${m.slice(2)}`)}${r.note ? `. ${esc(r.note)}` : ""}</span></td><td class="p2">${day(r.done_on)}</td><td class="p2">${r.before ? num(r.before.clicks) : "-"}</td><td class="p2">${r.after ? num(r.after.clicks) : "-"}</td><td class="x">${r.before && r.after ? delta(r.after.clicks, r.before.clicks, "clicks").replace('class="dl', 'class="solo dl') || "0" : '<span class="z">-</span>'}</td><td class="e">${ico("chevronDown")}</td></tr>${on ? '<tr class="det"><td colspan="7"><div class="dt0" id="det"></div></td></tr>' : ""}`;
        })
        .join("")}</tbody></table>`,
    );
    el.querySelectorAll("tr[data-i]").forEach(
      (x) =>
        (x.onclick = (e) => {
          const r = rows[x.dataset.i];
          if (e.target.closest("[data-u]")) return undo(r.id);
          put({ task: P("task") === String(r.id) ? null : r.id });
        }),
    );
    tools(el, "Finished tasks", () =>
      save(
        `${site}-finished-tasks.csv`,
        [["page or query", "kind", "finished", "days", "clicks before", "clicks after", "position before", "position after", "note"]].concat(
          R.items.map((r) => [r.key, KIND[r.kind], r.done_on, r.days].concat(
            r.before ? [r.before.clicks] : [""],
            r.after ? [r.after.clicks] : [""],
            r.before ? [r.before.position] : [""],
            r.after ? [r.after.position] : [""],
            [r.note],
          )),
        ),
      ),
    );
    const r = R.items.find((x) => String(x.id) === P("task"));
    if (r && $("det")) doneDetail($("det"), r);
  }
  function doneDetail(el, r) {
    const f = { clicks: num, impressions: num, ctr: pc, position: pos },
      l = { clicks: "Clicks", impressions: "Impressions", ctr: "CTR", position: "Position" },
      span = (s) => (s ? `${day(s.start)} to ${day(s.end)}` : "");
    el.innerHTML = `<div class="two0"><div class="todo">${
      r.before || r.after
        ? `<table class="qt ba"><thead><tr><th scope="col"></th><th scope="col">Before<small>${span(r.compare)}</small></th><th scope="col">After<small>${span(r.range)}</small></th><th scope="col">Change</th></tr></thead><tbody>${Object.keys(f)
            .map(
              (k) =>
                `<tr><td>${l[k]}</td><td>${r.before ? f[k](r.before[k]) : "-"}</td><td><b>${r.after ? f[k](r.after[k]) : "-"}</b></td><td>${r.before && r.after ? delta(r.after[k], r.before[k], k) : ""}</td></tr>`,
            )
            .join("")}</tbody></table>`
        : `<p>Results start on ${day(r.ready, 1)}, when there are 7 full days to compare.</p>`
    }</div><section class="pg0"><div class="sh"><h4>Clicks a day</h4><span class="sp"></span>${r.series ? '<span class="lg"><span style="--c:var(--p)"><i></i>After</span><span><i class="d"></i>Before</span></span>' : ""}</div><div class="plot" id="d-ch">${r.series ? "" : empty("The chart comes with the first results")}</div></section></div>
    <form class="fd0"><label>Finished on<input class="in" type="date" name="on" required value="${esc(r.done_on)}"></label><label class="w0">Note<input class="in" name="note" maxlength="2000" value="${esc(r.note || "")}" placeholder="What you changed"></label><button class="go" type="submit" disabled>Save</button></form>
    <div class="end0"><button class="pill" data-u type="button">${ico("refresh")}Move back to do</button>${r.page ? link0("external", "Open page", r.page.key, 1) : ""}${r.filter ? link0("analytics", "See in Performance", perf(r.filter)) : ""}</div>`;
    if (r.series && r.range) {
      const days = (a, n) =>
          [...Array(n)].map((_, i) => {
            const d = new Date(`${a}T12:00`);
            d.setDate(d.getDate() + i);
            const s = d.toLocaleDateString("sv-SE");
            return { start: s, end: s };
          }),
        n = r.series.after.length,
        c = (a) => a.map((x) => (x && typeof x === "object" ? x.clicks : x));
      chart($("d-ch"), {
        buckets: days(r.range.start, n),
        prevBuckets: r.compare && r.series.before.length ? days(r.compare.start, r.series.before.length) : null,
        cur: { clicks: c(r.series.after) },
        prev: r.series.before.length ? { clicks: c(r.series.before) } : null,
        metrics: ["clicks"],
        h: 200,
      });
    }
    el.querySelector("[data-u]").onclick = () => undo(r.id);
    const form = el.querySelector("form"),
      b = form.querySelector(".go");
    form.oninput = () => (b.disabled = form.on.value === r.done_on && form.note.value === (r.note || ""));
    form.onsubmit = async (e) => {
      e.preventDefault();
      b.disabled = true;
      try {
        await write(`${r.id}/`, "PATCH", { done_on: form.on.value, note: form.note.value });
      } catch (x) {
        b.disabled = false;
        return toast(x.message, 1);
      }
      await changed();
      toast("Saved");
    };
  }

  function drawSkipped() {
    const el = $("tasks").dataset.t === "skipped" && $("tasks").querySelector(".bd") ? $("tasks") : cardOf("Skipped tasks", "They stay out of the list until you move them back");
    el.dataset.t = "skipped";
    if (!S) {
      body(el, skel(4));
      const n = run;
      sapi("opps/action/", { tab: "dismissed", per: 500 })
        .then((r) => {
          if (n !== run) return;
          S = r.items || [];
          if (tab().id === "skipped") drawSkipped();
        })
        .catch((e) => n === run && body(el, empty(esc(e.message))));
      return;
    }
    if (!S.length) {
      el.querySelector(".cf").hidden = true;
      return body(el, empty("Nothing skipped"));
    }
    const from = pager(el, S.length, "skipped task", "skipped tasks"),
      rows = S.slice(from, from + PER),
      cols = [
        { l: "Page", c: "nc" },
        { l: "Skipped", w: 100, c: "p2" },
        { sr: "Actions", w: 264, c: "a0" },
      ];
    body(
      el,
      `<table class="gr tk0">${th(cols)}<tbody>${rows
        .map(
          (r, i) =>
            `<tr class="still"><td class="nc"><span class="nm" style="--w:0%;--m:0px" title="${esc(r.key)}">${home(labelOf(r))}</span><span class="t ds">${esc(KIND[r.kind])}${r.note ? `. ${esc(r.note)}` : ""}</span></td><td class="p2">${day(r.updated)}</td><td class="a0"><button class="pill hs" data-n="${i}">${ico("note")}${r.note ? "Edit note" : "Add note"}</button><button class="pill" data-u="${i}">Move back to do</button></td></tr>`,
        )
        .join("")}</tbody></table>`,
    );
    el.querySelectorAll("[data-n]").forEach((b) => (b.onclick = () => noteBox(rows[b.dataset.n])));
    el.querySelectorAll("[data-u]").forEach((b) => (b.onclick = () => undo(rows[b.dataset.u].id)));
  }

  // queries the rules leave out
  function left(pick) {
    let reason = pick || "all",
      word = "",
      page = 1,
      n = 0;
    const L = T.left_out,
      d = K.dialog(
        "left",
        "big",
        `<div class="fw"><div class="fb"><h3>Queries left out</h3><span class="sp"></span><input class="in" type="search" placeholder="Search queries" aria-label="Search queries"><button class="ib" data-close aria-label="Close">${ico("close")}</button></div><div class="lf"></div><p class="lh"></p><div class="fs">${skel(10)}</div><div class="cf"><span class="ct"></span><span class="sp"></span><span class="pg"></span></div></div>`,
      ),
      at = (s) => d.querySelector(s);
    const draw = async () => {
      const me = ++n;
      K.seg(
        at(".lf"),
        [["all", `All <small>${num(L.total)}</small>`]].concat(L.reasons.filter((r) => r.count).map((r) => [r.key, `${r.label} <small>${num(r.count)}</small>`])),
        reason,
        (k) => {
          reason = k;
          page = 1;
          draw();
        },
      );
      const why = L.reasons.find((r) => r.key === reason);
      at(".lh").textContent = why ? why.help : "These queries make no task. They stay in your reports.";
      at(".fs").classList.add("old");
      let r;
      try {
        r = await sapi("opportunities/left-out/", { reason, search: word || null, page, per: 50 });
      } catch (e) {
        if (me === n) at(".fs").innerHTML = empty(esc(e.message));
        return;
      } finally {
        if (me === n) at(".fs").classList.remove("old");
      }
      if (me !== n) return;
      const label = Object.fromEntries(L.reasons.map((x) => [x.key, x.label])),
        p = r.pagination;
      at(".fs").innerHTML = r.rows.length
        ? `<table class="lt"><thead><tr><th scope="col">Query</th><th scope="col" class="hs">Why</th><th scope="col" class="hs">Position</th><th scope="col">Impressions</th><th scope="col">Clicks</th></tr></thead><tbody>${r.rows
            .map(
              (q) =>
                `<tr><td class="n1" title="${esc(q.query)}">${esc(q.query)}</td><td class="hs"><span data-tip="${esc(q.help)}">${esc(label[q.reason])}</span></td><td class="hs">${pos(q.position)}</td><td>${num(q.impressions)}</td><td>${num(q.clicks)}</td></tr>`,
            )
            .join("")}</tbody></table>`
        : empty("No matches");
      at(".fs").scrollTop = 0;
      at(".ct").textContent = `${num(p.total)} ${p.total === 1 ? "query" : "queries"}`;
      at(".pg").innerHTML =
        p.pages > 1
          ? `<button class="pill"${page < 2 ? " disabled" : ""}>Back</button><button class="pill"${page >= p.pages ? " disabled" : ""}>Next</button>`
          : "";
      at(".pg")
        .querySelectorAll("button")
        .forEach(
          (b, i) =>
            (b.onclick = () => {
              page += i ? 1 : -1;
              draw();
            }),
        );
    };
    at("input").oninput = (e) => {
      clearTimeout(left.t);
      left.t = setTimeout(() => {
        word = e.target.value.trim();
        page = 1;
        draw();
      }, 250);
    };
    draw();
  }

  // pages Google has not indexed
  function outside() {
    const old = $("indexing"),
      x = tab().id === "all" && T.indexing;
    if (old) old.remove();
    if (!x || !x.enabled || !x.items.length) return;
    const s = document.createElement("section");
    s.id = "indexing";
    s.className = "card full";
    s.innerHTML = `<div class="ch"><h3>Pages not on Google</h3>${info("A page that is not on Google cannot rank")}</div><div class="ls">${x.items
      .map(
        (p) =>
          `<div class="rw"><a class="t" href="${esc(p.url)}" target="_blank" rel="noopener" title="${esc(p.url)}">${esc(p.label)}</a><span class="t muted">${esc((p.why || p.status_label).replace(/\.$/, ""))}</span>${p.inspect_url ? `<a class="pill" target="_blank" rel="noopener" href="${esc(p.inspect_url)}">${ico("external")}Request indexing</a>` : "<span></span>"}</div>`,
      )
      .join("")}</div>${x.total > x.items.length ? `<div class="cf"><a class="lk" href="${go("indexing/")}">See all ${num(x.total)}</a></div>` : ""}`;
    $("wr").append(s);
  }

  // no task comes from these
  function fyi() {
    const old = $("fyi"),
      R = tab().id === "all" ? T.left_out.reasons.filter((r) => r.key !== "acted") : [];
    if (old) old.remove();
    if (!R.length) return;
    const s = document.createElement("section");
    s.id = "fyi";
    s.className = "card full";
    s.innerHTML = `<div class="ch"><h3>Nothing to do, just letting you know</h3>${info("People find you with these queries, but they make no task. They stay in your reports.")}</div><div class="ls">${R.map(
      (r) =>
        `<button class="rw" data-r="${r.key}"><span class="t">${esc(r.label)}</span><span class="t ex">${(r.examples || []).map(esc).join(", ")}</span><span class="hs">${num(r.count)} ${r.count === 1 ? "query" : "queries"}</span>${ico("chevronRight")}</button>`,
    ).join("")}</div>`;
    s.querySelectorAll("[data-r]").forEach((b) => (b.onclick = () => left(b.dataset.r)));
    $("wr").append(s);
  }

  const tasks = () => sapi("opps/action/", { per: 500 }),
    results = () => sapi("opps/results/", { per: 500 }, { state: false }).catch((e) => ({ error: e.message, items: [], counts: { total: 0, waiting: 0 }, clicks: { tasks: 0 } }));
  const say = () => {
    const w = [...new Set([].concat((T && T.warnings) || []))].join(" ");
    $("wn").textContent = w
      .replace(/Content Decay Map/g, "Losing clicks")
      .replace(/([A-Z][a-z]{2}) (\d+), (\d{4})/g, "$2 $1 $3");
    $("wn").hidden = !w;
  };
  const redraw = () => ($("tasks").hidden = !!tab().alone) || (({ done: drawDone, skipped: drawSkipped })[tab().id] || drawTasks)();
  // keys that changed, all when empty
  function draw(keys) {
    const t = tab();
    $("bar").hidden = !!t.show;
    // only two reports compare dates
    if ($("b-date")) $("b-date").hidden = t.kind === "decay";
    if ($("b-cmp")) $("b-cmp").hidden = !["striking", "cannibal", "ctr", "noclicks", "gems"].includes(t.kind);
    drawTabs();
    numbers();
    $("sub").textContent = t.show || t.kind === "decay" ? "" : O.span(meta.range.start, meta.range.end, 1);
    redraw();
    outside();
    fyi();
    if (t.kind) O.draw(t.kind, keys, mark);
  }
  function show() {
    const t = tab();
    K.boot.path = t.path;
    O.clear();
    $("tasks").dataset.t = "";
    if (T) paint();
    scrollTo(0, 0);
  }
  // instead of tasks
  const stop = (text, act) => {
    $("kp").hidden = true;
    O.clear();
    $("tasks").hidden = false;
    $("tasks").className = "card full";
    $("tasks").dataset.t = "";
    $("tasks").innerHTML = empty(esc(text), act);
  };
  async function all() {
    const n = ++run;
    drawTabs();
    if (T) document.querySelectorAll("#tasks .bd, #kp").forEach((x) => x.classList.add("old"));
    const old = () => document.querySelectorAll("#kp").forEach((x) => x.classList.remove("old"));
    let m, a, r;
    try {
      [m, a, r] = await Promise.all([sapi("meta/"), tasks(), results(), giving()]);
    } catch (e) {
      if (n !== run) return;
      old();
      T = null;
      return stop(e.message, `<button class="pill" id="again" type="button">Try again</button>`), ($("again").onclick = all);
    }
    if (n !== run) return;
    old();
    meta = m;
    T = a;
    R = r;
    S = null;
    K.bar(meta, {});
    paint();
  }
  const paint = () => {
    if (!meta.earliest) {
      drawTabs();
      $("sub").textContent = "";
      stop("");
      $("tasks").innerHTML = K.nodata("google", meta.site.gsc);
      return;
    }
    say();
    if (bad(T)) return stop(bad(T));
    $("tasks").dataset.t = "";
    O.clear();
    draw();
  };
  const bad = (r) => r.unavailable && (r.unavailable.message || "Not available here");

  K.on((ch) => {
    const k = Object.keys(ch);
    if (!k.length) return;
    if (T && k.every((x) => MINE.includes(x))) return redraw();
    if (T && k.every((x) => O.OWN.includes(x))) return O.draw(tab().kind, k, mark);
    qs.delete("tp");
    qs.delete("page");
    all();
  });
  K.resize(() => {
    if (!T || T.unavailable) return;
    redraw();
  });
  drawTabs();
  $("kp").className = "kp four";
  $("kp").innerHTML = skel(4, "kpi");
  K.hold(["tasks"], 10);
  K.fresh();
  all();
})();
