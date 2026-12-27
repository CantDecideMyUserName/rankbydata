(function () {
  const { $, esc, num, day, pc, ico, info, fav, site, qs, api, sapi, all, delta, chart, toast, skel, empty, drawer, seg, M } = K;
  const { box, at } = K.task;
  const FROM = { opportunity: ["idea", "From Opportunities"], link: ["link", "Broken link"], change: ["page", "Page change"] },
    STATE = { todo: "To do", doing: "Doing", done: "Finished" },
    KIND = { striking: "close/", cannibal: "competing/", decay: "losing/", ctr: "ctr/" },
    many = (n, w) => `${num(n)} ${w}${n === 1 ? "" : "s"}`,
    show = () => (["late", "done"].includes(qs.get("show")) ? qs.get("show") : "open"),
    base = site ? at(site) : "tasks/";
  let R = null,
    seq = 0,
    may = [],
    ideas = [];
  const yr = (d) => day(d, d.slice(0, 4) !== String(new Date().getFullYear())),
    put = (o) => {
      Object.entries(o).forEach(([k, v]) => (v ? qs.set(k, v) : qs.delete(k)));
      K.address(location.pathname + (qs.size ? `?${qs}` : ""));
      load();
    },
    can = (t) => (site ? R.can_change : may.includes(t.domain)),
    home = (s) => (s === "/" ? "Home page" : s),
    page = (t) => home(t.page.label),
    word = (t) => (t.page ? page(t) : t.query || ""),
    from = (t) => (t.source ? FROM[t.source] : null);

  $("page").innerHTML = `<div class="ttl"><p id="sub">${site ? esc(K.nm(site)) : "Tasks of all sites"}</p></div><div class="kp four" id="kp"></div><div class="wrap"><section class="card full" id="ls"><div class="ch th0"><div id="tb" role="group" aria-label="Which tasks"></div><span class="sp"></span><select class="in" id="pe" aria-label="Whose tasks"></select><input class="in" type="search" id="q" placeholder="Search tasks" aria-label="Search tasks" autocomplete="off" maxlength="200"></div><div class="bd">${skel(6)}</div><div class="cf" hidden><span class="ct"></span><span class="sp"></span><span class="pg"></span></div></section><section class="card full" id="id" hidden></section></div>`;
  $("q").value = qs.get("q") || "";
  $("q").oninput = () => {
    clearTimeout($("q").t);
    $("q").t = setTimeout(() => put({ q: $("q").value.trim(), page: null }), 300);
  };
  $("pe").onchange = () => put({ person: $("pe").value, page: null });

  const face = (p) =>
    p ? `<span class="pn" title="${esc(p.name)}"><i>${esc(p.name[0])}</i><span class="t">${p.you ? "You" : esc(p.name)}</span></span>` : '<span class="pn no" title="Nobody yet"><i></i><span class="t">Nobody yet</span></span>';
  const when = (t) => {
    if (t.state === "done") {
      const r = t.result;
      return r && r.before && r.after
        ? `<div class="d0">${num(r.before.clicks)} to ${num(r.after.clicks)}<small>clicks ${delta(r.after.clicks, r.before.clicks, "clicks") || "the same"}</small></div>`
        : `<div class="d0">${yr(t.done_on)}<small>${r && r.state === "waiting" ? `Result on ${yr(r.ready)}` : r && r.after ? `${num(r.after.clicks)} clicks since` : "Finished"}</small></div>`;
    }
    return t.due ? `<div class="d0${t.late ? " late" : ""}">${yr(t.due)}${t.late ? "<small>Late</small>" : ""}</div>` : '<div class="d0"></div>';
  };
  const row = (t, i) => {
    const f = from(t),
      done = t.state === "done",
      bits = [site ? "" : `<span class="b0">${fav(t.domain)}<span class="t">${esc(K.nm(t.domain))}</span></span>`, word(t) && !t.title.includes(word(t)) ? `<span class="b0"><span class="t">${esc(word(t))}</span></span>` : "", f ? `<span class="b0">${ico(f[0])}<span>${f[1]}</span></span>` : ""].filter(Boolean);
    return `<div class="tr0" data-t="${i}"><button class="ck${done ? " on" : t.state === "doing" ? " half" : ""}" type="button" data-ck="${i}"${can(t) ? "" : " disabled"} data-tip="${done ? "Move back to do" : "Mark as done"}" aria-label="${done ? "Move back to do" : "Mark as done"}: ${esc(t.title)}">${ico("check")}</button><button class="op" type="button"><b>${esc(t.title)}</b>${bits.length ? `<span>${bits.join("")}</span>` : ""}</button>${face(t.person)}${when(t)}${ico("chevronRight")}</div>`;
  };

  function numbers() {
    const c = R.counts,
      brought = R.items.filter((t) => t.result && t.result.before && t.result.after),
      sum = (k) => brought.reduce((n, t) => n + t.result[k].clicks, 0);
    K.kpis($("kp"), [
      ["To do", num(c.open)],
      ["Late", num(c.late)],
      ["Yours", num(c.mine)],
      show() === "done" && brought.length
        ? ["Clicks on these pages", num(sum("after")), delta(sum("after"), sum("before"), "clicks"), "The same number of days before and after each finish date, up to 28"]
        : ["Finished", num(c.done)],
    ]);
  }
  function draw() {
    const c = R.counts,
      el = $("ls"),
      now = show(),
      on = qs.get("person") || "";
    numbers();
    seg($("tb"), [["open", `To do <span class="n">${num(c.open)}</span>`], ["late", `Late <span class="n">${num(c.late)}</span>`], ["done", `Finished <span class="n">${num(c.done)}</span>`]], now, (k) => put({ show: k === "open" ? null : k, page: null }));
    const names = (R.people || []).filter((p) => !p.you);
    $("pe").innerHTML = [["", "Everyone"], ["me", "Mine"], ["none", "Nobody yet"]]
      .concat(names.map((p) => [String(p.id), p.name]))
      .map(([v, l]) => `<option value="${v}"${v === on ? " selected" : ""}>${esc(l)}</option>`)
      .join("");
    const some = on || qs.get("q");
    el.querySelector(".bd").innerHTML = R.items.length
      ? `<div class="tl0">${R.items.map(row).join("")}</div>`
      : some
        ? empty("<b>No task matches</b>", '<button class="pill" type="button" id="clr">Show all</button>')
        : `<div class="em">${ico("check")}${
            now === "done"
              ? "<b>Nothing finished yet</b><span>Clicks before and after show here about a week after you finish a task.</span>"
              : now === "late"
                ? "<b>Nothing is late</b><span>Tasks past their due date show here.</span>"
                : `<b>No tasks to do</b><span>Write down a change, who makes it and by when.</span>${$("cta") && !$("cta").hidden ? `<button class="pill" type="button" id="add2">${ico("plus")}New task</button>` : ""}`
          }</div>`;
    if ($("clr"))
      $("clr").onclick = () => {
        $("q").value = "";
        put({ person: null, q: null, page: null });
      };
    if ($("add2")) $("add2").onclick = add;
    const p = R.pagination,
      cf = el.querySelector(".cf");
    cf.hidden = !R.items.length;
    cf.querySelector(".ct").textContent = p.pages > 1 ? `Page ${num(p.page)} of ${num(p.pages)}, ${many(p.total, "task")}` : many(p.total, "task");
    cf.querySelector(".pg").innerHTML = p.pages > 1 ? `<button class="pill"${p.page < 2 ? " disabled" : ""}>Back</button> <button class="pill"${p.page >= p.pages ? " disabled" : ""}>Next</button>` : "";
    cf.querySelectorAll("button").forEach((b, i) => (b.onclick = () => put({ page: p.page + (i ? 1 : -1) })));
  }
  async function load() {
    const me = ++seq,
      el = $("ls").querySelector(".bd"),
      ask = { show: show(), person: qs.get("person"), q: qs.get("q"), page: qs.get("page") };
    if (R) el.classList.add("old");
    let r;
    try {
      r = await api(K.url(base, ask, false));
    } catch (e) {
      if (me !== seq) return;
      el.classList.remove("old");
      el.innerHTML = empty(esc(e.message), '<button class="pill" type="button" id="again">Try again</button>');
      $("again").onclick = load;
      return;
    }
    if (me !== seq) return;
    el.classList.remove("old");
    R = r;
    if ($("cta")) $("cta").hidden = site ? !R.can_change : !may.length;
    draw();
    if (site) plans();
  }

  const find = (e) => R.items[e.target.closest("[data-t]").dataset.t];
  $("ls").addEventListener("click", (e) => {
    const ck = e.target.closest("[data-ck]");
    if (ck) return flip(find(e), ck);
    if (e.target.closest("[data-t]")) open(find(e));
  });
  async function flip(t, b) {
    b.disabled = true;
    const done = t.state === "done";
    try {
      if (t.id) await api(at(t.domain, t.id), { method: "PATCH", body: { state: done ? "todo" : "done" } });
      else await api(`s/${encodeURIComponent(t.domain)}/opps/action/items/${t.action}/`, { method: "DELETE" });
    } catch (e) {
      b.disabled = false;
      return toast(e.message, 1);
    }
    toast(done ? (t.id ? "Back in the tasks" : "Back in Opportunities") : "Marked as done");
    if (done || show() !== "done") load();
  }

  // finished: before and after
  function result(t) {
    const r = t.result,
      F = { clicks: num, impressions: num, ctr: pc, position: (v) => (v == null ? "-" : v.toFixed(1)) },
      span = (s) => (s ? [s.start, s.end].map((d) => day(d).replace(" ", "\u00a0")).join(" to ") : "");
    if (!r) return "";
    if (r.state === "waiting") return `<div class="rs0"><h4>Result</h4><p class="muted">The first numbers come on ${day(r.ready, 1)}, when there are 7 full days to compare.</p></div>`;
    return `<div class="rs0"><h4>Result after ${many(r.days, "day")}</h4><table><thead><tr><th scope="col"></th><th scope="col">Before<small>${span(r.compare)}</small></th><th scope="col">After<small>${span(r.range)}</small></th><th scope="col">Change</th></tr></thead><tbody>${Object.keys(F)
      .map((k) => `<tr><td>${M[k].l}</td><td>${r.before ? F[k](r.before[k]) : "-"}</td><td><b>${r.after ? F[k](r.after[k]) : "-"}</b></td><td>${r.before && r.after ? delta(r.after[k], r.before[k], k) : ""}</td></tr>`)
      .join("")}</tbody></table>${r.before ? "" : '<p class="muted">There are no numbers from before the finish date.</p>'}<div class="plot" id="t-ch"></div></div>`;
  }
  function plot(r) {
    if (!r || !r.series || !$("t-ch")) return;
    const days = (a, n) =>
        [...Array(n)].map((_, i) => {
          const d = new Date(`${a}T12:00`);
          d.setDate(d.getDate() + i);
          const s = d.toLocaleDateString("sv-SE");
          return { start: s, end: s };
        }),
      old = r.before ? r.series.before : [];
    chart($("t-ch"), { buckets: days(r.range.start, r.series.after.length), prevBuckets: old.length ? days(r.compare.start, old.length) : null, cur: { clicks: r.series.after }, prev: old.length ? { clicks: old } : null, metrics: ["clicks"], h: 180 });
  }
  function open(t) {
    const f = from(t),
      ok = can(t),
      done = t.state === "done",
      link = (u, l) => `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer nofollow">${esc(l)} ${ico("external")}</a>`,
      safe = (u) => /^https?:/i.test(u),
      opp = t.opportunity,
      facts = [
        ["Site", `<a href="${esc(K.go("tasks/", t.domain))}">${esc(K.nm(t.domain))}</a>`],
        t.page && ["Page", safe(t.page.key) ? link(t.page.key, page(t)) : esc(page(t))],
        t.query && ["Query", `<a href="${esc(K.go(`keyword/?${new URLSearchParams({ q: t.query })}`, t.domain))}">${esc(t.query)}</a>`],
        t.link && [t.source === "link" ? "Links to" : "Changed page", safe(t.link) ? link(t.link, t.link) : esc(t.link)],
        ["Who", esc(t.person ? (t.person.you ? "You" : t.person.name) : "Nobody yet")],
        done ? ["Finished", day(t.done_on, 1)] : ["Due", t.due ? `${day(t.due, 1)}${t.late ? ", late" : ""}` : "No date"],
        f && ["Comes from", opp ? `<a href="${esc(K.go(done ? "opportunities/?show=done" : `opportunities/${KIND[opp.kind] || ""}?task=${encodeURIComponent(opp.key)}`, t.domain))}">Opportunities</a>` : f[1]],
        t.made_by && ["Created by", `${esc(t.made_by)}, ${day(t.created.slice(0, 10), 1)}`],
      ].filter(Boolean),
      d = drawer(done ? "Finished task" : "Task", `<div class="td0"><h2>${esc(t.title)}</h2>${ok && t.id && !done ? '<div id="t-st" role="group" aria-label="Where it stands"></div>' : ""}<dl>${facts.map(([a, b]) => `<dt>${a}</dt><dd>${b}</dd>`).join("")}</dl>${t.note ? `<p class="nt">${esc(t.note)}</p>` : ""}</div>${done ? result(t) : ""}`);
    if (ok)
      d.querySelector(".dw").insertAdjacentHTML(
        "beforeend",
        `<div class="ft"><button class="${done ? "pill" : "go"}" type="button" data-f>${ico(done ? "refresh" : "check")}${done ? "Move back to do" : "Mark as done"}</button>${t.id ? `<button class="pill" type="button" data-e>${ico("edit")}Edit task</button><span class="sp"></span><button class="pill" type="button" data-x>${ico("trash")}Delete</button>` : ""}</div>`,
      );
    plot(t.result);
    const on = (k, fn) => d.querySelector(k) && (d.querySelector(k).onclick = fn);
    if ($("t-st"))
      seg($("t-st"), Object.entries(STATE), t.state, async (k) => {
        try {
          const r = await api(at(t.domain, t.id), { method: "PATCH", body: { state: k } });
          d.close();
          load();
          if (k !== "done") open(r.item);
          else toast("Marked as done");
        } catch (e) {
          toast(e.message, 1);
        }
      });
    on("[data-f]", (e) => {
      d.close();
      flip(t, e.currentTarget);
    });
    on("[data-e]", () => {
      d.close();
      box({ site: t.domain, task: t, then: load });
    });
    on("[data-x]", async (e) => {
      const b = e.currentTarget;
      if (!b.dataset.sure) {
        b.dataset.sure = 1;
        b.lastChild.textContent = "Delete it now";
        b.className = "dk";
        return;
      }
      b.disabled = true;
      try {
        await api(at(t.domain, t.id), { method: "DELETE" });
        d.close();
        toast("Deleted");
        load();
      } catch (x) {
        b.disabled = false;
        toast(x.message, 1);
      }
    });
  }

  // best open ones, not given out yet
  async function plans() {
    const el = $("id");
    if (!R.can_change || show() === "done") return (el.hidden = true);
    if (!ideas.length) {
      try {
        ideas = (await sapi("opps/action/", { per: 500 }, { state: false })).items;
      } catch (e) {
        return;
      }
    }
    const given = new Set(R.given.map((g) => `${g.kind}:${g.key}`)),
      L = ideas.filter((i) => !given.has(`${i.kind}:${i.key}`)),
      top = L.slice(0, 5);
    el.hidden = !top.length;
    if (!top.length) return;
    el.innerHTML = `<div class="ch"><h3>From Opportunities</h3>${info("The changes likely to bring the most clicks. Make a task of one to give it a person and a date")}<span class="sp"></span><a class="lk" href="${esc(K.go("opportunities/"))}">All ${num(L.length)}</a></div>${top
      .map((i, n) => `<div class="sg0"><div><b>${esc(home(K.taskName(i)))}</b><small>${esc(K.doing(i))}</small></div><span class="g0">+${num(Math.round(i.impact))} clicks</span><button class="pill" type="button" data-n="${n}">${ico("plus")}New task</button></div>`)
      .join("")}`;
    el.querySelectorAll("[data-n]").forEach((b) => (b.onclick = () => box({ site, title: K.task.titleOf(top[b.dataset.n]), about: home(K.taskName(top[b.dataset.n])), from: { opportunity: { kind: top[b.dataset.n].kind, key: top[b.dataset.n].key } }, then: load })));
  }

  const add = () => box({ site: site || null, sites: site ? null : may, then: load });
  if ($("cta")) $("cta").onclick = add;
  K.onBack(() => load());
  (async () => {
    if (!site)
      may = await api("sites/").then(
        (r) => r.sites.filter((s) => s.role !== "viewer").map((s) => s.domain),
        () => [],
      );
    await load();
    // from an email or another page
    const id = +qs.get("task");
    if (id && site)
      api(at(site, id)).then(
        (r) => open(r.item),
        () => toast("This task is not there any more", 1),
      );
  })();
})();
